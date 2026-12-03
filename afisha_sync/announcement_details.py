"""Дополнение короткого анонса по полной карточке того же события Afisha21."""
import datetime as dt
import re
from bs4 import BeautifulSoup
from compare import FREE, TARIFF, norm, parse_dates, price_of, times_of
from parsers import fetch, sp

CLOCK = r'(?:[01]?\d|2[0-3])[:.][0-5]\d'
START = re.compile(r'\b(?:начало(?:\s+(?:мероприятия|концерта|спектакля|матча))?|время начала)'
                   r'\s*[:–—-]?\s*(?:в\s+)?(' + CLOCK + r')(?!\d)', re.I)
PRICE = re.compile(r'^(?:вход\b|стоимость(?:\s+(?:входа|билет[а-я]*|участия))?\b|'
                   r'цен[аы]\s+билет[а-я]*\b|билет[а-я]*\s*[:–—-]|бесплатно\b)', re.I)


def read_detail(page, title, days, listed_times):
    soup = BeautifulSoup(page, 'html.parser')
    heading = soup.select_one('main h1, article h1') or soup.find('h1')
    if not heading or norm(heading.get_text(' ', strip=True)) != norm(title):
        return '', ''
    root = heading.find_parent('article') or soup.select_one('[itemprop="articleBody"], .newsfull, .newstext, .newsbody') or heading.find_parent('main')
    if not root:
        return '', ''
    for unrelated in root.select('nav, aside, footer, form, script, style, .related, .newsoneline, .comments'):
        unrelated.decompose()
    for tag in root.select('br'):
        tag.replace_with('\n')
    for tag in root.select('p, div, li, h1, h2'):
        tag.insert_before('\n')
        tag.insert_after('\n')
    lines = [sp(x) for x in root.get_text(' ').splitlines() if x.strip()]
    seen_days = set()
    # Не переносим расписание с другого дня или с другого показа.
    for line in lines:
        ds, first, last = parse_dates(line)
        if len(days) > 1 and (ds or first or last) and norm(line) != norm(title):
            # Частный тариф или время только одного дня многодневной программы.
            return '', ''
        seen_days.update(ds)
        if first and last:
            seen_days.update(first + dt.timedelta(days=i) for i in range((last-first).days + 1))
        if seen_days - days:
            return '', ''
    title_days, first, last = parse_dates(title)
    if first and last:
        title_days = [first + dt.timedelta(days=i) for i in range((last-first).days + 1)]
    if not days or (seen_days | set(title_days)) != days:
        return '', ''
    body = ' '.join(lines)
    clocks = {t for t in times_of(body) if re.fullmatch(CLOCK, t)}
    starts = set(times_of(' '.join(START.findall(body))))
    if len(clocks | set(listed_times)) > 1:
        return '', ''
    price_lines = [line for line in lines if PRICE.search(line)]
    if price_lines and FREE.search(body) and not price_of(body):
        price_lines = []
    tariffs = {price_of(line) for line in price_lines}
    # Льготные и дополнительные тарифы рядом с основной ценой требуют проверки.
    other_prices = any((FREE.search(line) or TARIFF.search(line)) and line not in price_lines for line in lines)
    price = tariffs.pop() if len(tariffs) == 1 and not other_prices else ''
    return price, next(iter(starts)) if len(starts) == 1 else ''


def supplement(ann, days, times, log):
    if not ann['id'].isdecimal():
        return '', ''
    url = 'https://afisha21.ru/go/' + ann['id']
    try:
        page = fetch(url, timeout=6, retries=0)
    except (OSError, ValueError) as error:
        log(f'  ! Карточка Afisha21 {url}: {error}')
        return '', ''
    return read_detail(page, ann['title'], days, times)
