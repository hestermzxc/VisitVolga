"""Разбор расписаний театров и виджета Radario."""
import datetime as dt
import html
import json
import re
from http.cookiejar import CookieJar
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import HTTPCookieProcessor, build_opener

from parsers import MONTHS_GEN, MONTHS_NOM, fetch, offers_sold_out, sold_out_notice, sp, year_for
from compare import price_of
from ticket_prices import add_quicktickets_price, add_ticketland_prices, quicktickets_url, title_keys, widget_url

TIME = re.compile(r'\b([01]?\d|2[0-3])[:.]([0-5]\d)\b')
PUPPET_TICKETS_URL = 'https://quicktickets.ru/cheboksary-teatr-kukol'


def document(html):
    from bs4 import BeautifulSoup
    return BeautifulSoup(html, 'html.parser')


def text(node):
    return sp(node.get_text(' ', strip=True)) if node else ''


def event(day, title, clock, price_text, url, kind=''):
    price = price_of(price_text)
    times = [f'{int(h)}.{m}' for h, m in TIME.findall(clock)]
    return dict(d=day, title=title.strip(), times=times, price=price,
                url=url, place='', kind=kind, raw=' | '.join(x for x in (title, clock, price) if x))


def parse_teatr21(url, today, log):
    soup = document(fetch(url))
    events = []
    for card in soup.select('article.event'):
        heading = card.find_previous('h2', class_='section-title')
        month = text(card.select_one('.event__month')).lower()
        day = text(card.select_one('.event__day'))
        link = card.select_one('.event__title a[href]')
        year = re.search(r'\b20\d{2}\b', text(heading))
        if month not in MONTHS_GEN or not day.isdigit() or not link or not year:
            continue
        date = dt.date(int(year[0]), MONTHS_GEN.index(month) + 1, int(day))
        if date >= today:
            meta = text(card.select_one('.event__meta'))
            kind = meta.partition('·')[0].strip() if '·' in meta else ''
            record = event(date, text(link), text(card.select_one('.event__time')),
                           text(card.select_one('.event__price')), urljoin(url, link['href']), kind)
            record['sold_out'] = sold_out_notice(card.stripped_strings)
            events.append(record)
    return events


def puppet_sold_out_sessions(log):
    try:
        schedule = document(fetch(PUPPET_TICKETS_URL, timeout=12, retries=0))
    except OSError as error:
        log(f'  ! не удалось прочитать наличие мест в Quick Tickets: {error}')
        return set()
    return {target for link in schedule.select('.quick-tickets-session-option--sold a.sessions__date-link[href]')
            if (target := quicktickets_url(urljoin(PUPPET_TICKETS_URL, link['href'])))}


def parse_puppet21(url, today, log):
    soup = document(fetch(url))
    ticket_links = {}
    for card in soup.select('article.mec-event-article'):
        link = card.select_one('.mec-event-title a[href]')
        group = re.search(r'\bmec-toggle-(\d{4})(\d{2})-', ' '.join(card.get('class', [])))
        day = text(card.select_one('.event-d'))
        clock = TIME.fullmatch(text(card.select_one('.mec-event-loc-place')).partition('/')[0].strip())
        if not link or not group or not day.isdigit() or not clock:
            continue
        target = quicktickets_url(link['href'])
        if not target:
            continue
        try:
            date = dt.date(int(group[1]), int(group[2]), int(day))
        except ValueError:
            continue
        for name in title_keys(text(link)):
            ticket_links.setdefault((date, name, f'{int(clock[1])}.{clock[2]}'), set()).add(target)

    sold_out_links = puppet_sold_out_sessions(log) if ticket_links else set()
    events = []
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.get_text())
            if data.get('@type') != 'Event' or data.get('eventStatus', '').endswith('EventCancelled'):
                continue
            day = dt.date.fromisoformat(data['startDate'][:10])
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        title = sp(html.unescape(data.get('name') or ''))
        title = re.sub(r'^(?:Премьера!\s*)?Спектакль\s+', '', title, flags=re.I)
        if day < today or not title:
            continue
        title = re.sub(r'\s+(?:0|3|6|12|16|18)\+(?=\s|$)', '', title)
        kind, value = ('Мастер-класс', title[len('Мастер-класс '):]) if title.startswith('Мастер-класс ') else ('', title)
        details = (data.get('location') or {}).get('name', '')
        clock, _, price = details.partition('/')
        parsed = event(day, value, clock, price, data.get('url') or url, kind)
        parsed.update(session_priced=True, sold_out=offers_sold_out(data.get('offers')) or sold_out_notice([price]))
        if not parsed['sold_out'] and len(parsed['times']) == 1:
            targets = set().union(*(ticket_links.get((day, key, parsed['times'][0]), set()) for key in title_keys(title)))
            if len(targets) == 1:
                target = next(iter(targets))
                parsed['ticket_url'] = target
                if target in sold_out_links:
                    parsed['sold_out'] = True
                elif not parsed['price']:
                    add_quicktickets_price(parsed, target, document, log)
        events.append(parsed)
    return events


def may_performances(url, today):
    page = text(document(fetch(url)))
    cost = re.search(r'СТОИМОСТЬ\s+(.*?)\s+МЕСТО', page, re.I)
    dates = {}
    pattern = r'(\d{1,2})\s+(' + '|'.join(MONTHS_GEN) + r')\s*/\s*[а-я]{2}\s+(\d{1,2}:\d{2})\s+Купить'
    for day, month, clock in re.findall(pattern, page, re.I):
        date = year_for(day, MONTHS_GEN.index(month.lower()) + 1, today)
        dates.setdefault(date, []).append(clock)
    return dates, cost[1].lower() if cost else ''


def parse_maiteatr(url, today, log):
    details = {}
    events = []
    dates = []
    local = False
    months = '|'.join(MONTHS_GEN)
    for record in document(fetch(url)).select('[data-record-type="106"], [data-record-type="772"]'):
        if record['data-record-type'] == '106':
            label = text(record).lower()
            if 'репертуар на' in label or label == 'гастроли':
                local = 'репертуар на' in label
            match = re.fullmatch(rf'([\d /,]+)\s+({months})', label)
            dates = ([year_for(day, MONTHS_GEN.index(match[2]) + 1, today)
                      for day in re.findall(r'\d+', match[1])] if match and local else [])
            continue
        if not dates:
            continue
        for card in record.select('.t-card__col'):
            title = text(card.select_one('.t-card__title'))
            link = card.select_one('a.t-card__link[href]')
            if not title:
                continue
            description = text(card.select_one('.t-card__descr'))
            kind = next((name for name in ('Комедия', 'Сказка', 'Концерт', 'Моноспектакль')
                         if description.lower().startswith(name.lower())), '')
            clock = text(card.select_one('.t-card__uptitle'))
            # Общий список нескольких часов для нескольких дат не задаёт соответствия.
            if len(dates) > 1 and len(TIME.findall(clock)) > 1:
                clock = ''
            target = urljoin(url, link['href']) if link else url
            if target != url and target not in details and any(d and d >= today for d in dates):
                try:
                    details[target] = may_performances(target, today)
                except (OSError, ValueError) as error:
                    log(f'  ! {target}: {error}')
                    details[target] = ({}, '')
            shows, cost = details.get(target, ({}, ''))
            for day in dates:
                if day and day >= today:
                    listed = sorted(set(shows.get(day, ())), key=lambda t: tuple(map(int, t.split(':'))))
                    record = event(day, title, ', '.join(listed) or clock, cost if listed else '', target, kind)
                    if shows and not listed:
                        record.update(session_priced=True, price_issue='дата есть в афише, уточните показ на странице спектакля')
                    record['sold_out'] = len(dates) == 1 and sold_out_notice(card.stripped_strings)
                    events.append(record)
    return events


def parse_chuvdram(url, today, log, failed_months=None):
    opener = build_opener(HTTPCookieProcessor(CookieJar()))
    index = document(fetch(url, opener=opener))
    pages = {}
    for link in index.select('main a[href]'):
        month = text(link).rsplit('/', 1)[-1].strip().lower()
        page_url = urljoin(url, link['href'])
        if month in MONTHS_NOM and urlsplit(page_url).hostname == urlsplit(url).hostname:
            pages.setdefault(month, page_url)
    events = []
    for month, page_url in pages.items():
        try:
            page = document(fetch(page_url, opener=opener))
            if not page.select_one('main .e-parent'):
                raise ValueError('нет разметки расписания')
        except Exception as exc:
            if failed_months is not None:
                failed_months.append(f'{month} ({page_url}): {exc}')
            log(f'  ! не загрузилось {page_url}: {exc}')
            continue
        current = None
        for row in page.select('main .e-parent'):
            headings = [text(h) for h in row.select('.elementor-heading-title')]
            if month in (h.lower() for h in headings):
                day = next((h for h in headings if re.fullmatch(r'\d{1,2}', h)), '')
                clock = next((h for h in headings if TIME.fullmatch(h)), '')
                current = (year_for(day, MONTHS_NOM.index(month) + 1, today), clock,
                           sold_out_notice(row.stripped_strings)) if day else None
                continue
            details = row.select('h2.elementor-heading-title')
            if not current or not details:
                continue
            day, clock, sold_out = current
            sold_out = sold_out or sold_out_notice(row.stripped_strings)
            if not sold_out and 'Купить билет' not in text(row):
                continue
            current = None
            if not day or day < today:
                continue
            title_node, *subtitles = details
            title = original_title = text(title_node)
            labels = [text(node) for node in subtitles]
            subtitle = next((label for label in labels if re.search(r'[«"]([^»"]+)[»"]', label)), labels[0] if labels else '')
            russian = re.search(r'[«"]([^»"]+)[»"]', subtitle)
            link = title_node.select_one('a[href]') or row.select_one('.elementor-widget-image a[href]')
            kind = subtitle.split(maxsplit=1)[0].capitalize() if subtitle else ''
            if russian:
                title = russian[1]
            record = event(day, title, clock, '', urljoin(page_url, link['href']) if link else page_url, kind)
            targets = {link for button in row.select('button[onclick], a[href]')
                       if (link := widget_url(button.get('onclick', '') or button.get('href', '')))}
            record['widget_url'] = next(iter(targets)) if len(targets) == 1 else ''
            record.update(session_priced=True, ticketland=bool(targets), original_title=original_title, sold_out=sold_out)
            events.append(record)
    add_ticketland_prices(events, log)
    return events


def parse_radario(url, today, log):
    html = fetch(url)
    keys = dict.fromkeys(re.findall(r'radario\.Widgets\.Afisha\(\{[^\n]*?"key"\s*:\s*"([0-9a-f]+)"', html))
    if not keys:
        raise ValueError('на странице не найден виджет афиши Radario')
    events = {}
    for key in keys:
        page = 0
        while True:
            query = urlencode(dict(key=key, page=page))
            data = json.loads(fetch(f'https://radario.ru/json/widgets/afisha/events?{query}'))
            if data['page'] != page:
                raise ValueError('Radario вернул неожиданную страницу афиши')
            for item in data['events']:
                # Виджет публикует местное время показа в полях даты с суффиксом +00:00.
                start = dt.datetime.fromisoformat(item['beginDate'].replace('Z', '+00:00'))
                if item['ended'] or start.date() < today:
                    continue
                lo, hi = item.get('minPrice'), item.get('maxPrice')
                price = f'{lo:g}–{hi:g} руб.' if lo and hi and hi != lo else f'{lo:g} руб.' if lo else ''
                count = item.get('ticketCount')
                if type(count) is int and count > 0 and lo == hi == 0:
                    price = '0 руб.'
                link = f"https://radario.ru/customer/event/{item['id']}/info"
                record = event(start.date(), item['title'], start.strftime('%H:%M'), price, link)
                record['sold_out'] = (type(count) is int and count == 0
                                      and not (item.get('redirect') or item.get('redirectUri')))
                events[item['id']] = record
            if data['lastPage']:
                break
            page += 1
    return list(events.values())


THEATRE_PARSERS = {
    'teatr21': parse_teatr21,
    'chuvdram': parse_chuvdram,
    'puppet21': parse_puppet21,
    'maiteatr': parse_maiteatr,
    'radario': parse_radario,
}
