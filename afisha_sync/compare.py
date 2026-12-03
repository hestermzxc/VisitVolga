"""Сопоставление афиши сайта (выгрузка CSV из Битрикса) с событиями из источников."""
import re, random, datetime as dt, collections
import hashlib
from urllib.parse import urlsplit
from html import unescape
from decimal import Decimal
from difflib import SequenceMatcher
from functools import lru_cache
from parsers import year_for
from sections import event_sections

TODAY = dt.date.today()
MON = {'январ': 1, 'феврал': 2, 'март': 3, 'апрел': 4, 'ма': 5, 'июн': 6, 'июл': 7, 'август': 8, 'сентябр': 9, 'октябр': 10, 'ноябр': 11, 'нобр': 11, 'декабр': 12}
MON_RE = r'(январ[ья]|феврал[ья]|марта?|апрел[ья]|ма[яй]|июн[ья]|июл[ья]|августа?|сентябр[ья]|октябр[ья]|ноябр[ья]|нобря|декабр[ья])'
MON_GEN = ['', 'января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря']
GENRE_OK = {'комедия', 'драма', 'мелодрама', 'сказка', 'опера', 'балет', 'трагедия', 'мюзикл', 'трагикомедия', 'оперетта', 'концерт'}
MATCH = 0.72


def mon(w):
    for k, v in sorted(MON.items(), key=lambda x: -len(x[0])):
        if w.startswith(k): return v


def mkdate(d, m):
    return year_for(d, m, TODAY)


def parse_dates(s):
    s = s.replace('–', '-').replace('—', '-')
    r = re.search(r'[Сс]\s+(\d{1,2})\s*' + MON_RE + r'?\s+по\s+(\d{1,2})\s+' + MON_RE, s)
    if r:
        m2 = mon(r.group(4)); m1 = mon(r.group(2)) if r.group(2) else m2
        a, b = mkdate(r.group(1), m1), mkdate(r.group(3), m2)
        if a and b and a > b: a = a.replace(year=a.year - 1)  # «с 30 сентября по 14 декабря»
        tail = re.match(r'\s*,\s*((?:\d{1,2}\s*(?:и|,)\s*)*\d{1,2}\s+' + MON_RE + ')', s[r.end():])
        if tail and a and b:
            extra, _, _ = parse_dates(tail[1])
            return sorted(set(extra) | {a + dt.timedelta(days=i) for i in range((b - a).days + 1)}), None, None
        return [], a, b
    r = re.search(r'(\d{1,2})\s*-\s*(\d{1,2})\s+' + MON_RE, s)
    if r:
        m = mon(r.group(3)); return [], mkdate(r.group(1), m), mkdate(r.group(2), m)
    dates = []
    for g in re.finditer(r'((?:\d{1,2}\s*(?:,|и)\s*)*\d{1,2})\s+' + MON_RE, s):
        m = mon(g.group(2))
        for d in re.findall(r'\d{1,2}', g.group(1)):
            x = mkdate(d, m)
            if x: dates.append(x)
    return sorted(set(dates)), None, None


def times_of(s):
    return [f'{int(h)}.{m}' for h, m in re.findall(r'\b(\d{1,2})[:.](\d{2})\b', s)]


FREE = re.compile(r'\b(?:вход\s+(?:свободн\w*|бесплат\w*)|бесплатно)\b', re.I)
_AMOUNT = r'\d+(?:[ \xa0\u202f]\d{3})*(?:[,.]\d{1,2})?'
TARIFF = re.compile(rf'(?<![\d:.])((?:от\s+)?{_AMOUNT}(?:\s*[-–—‑−]\s*{_AMOUNT})?)\s*(?:руб|₽)', re.I)


def price_of(s):
    tariffs = [re.sub(r'\s*[-–—‑−]\s*', '–', m[1].casefold()).replace('\xa0', ' ').replace('\u202f', ' ') + ' руб.'
               for m in TARIFF.finditer(s)]
    if FREE.search(s):
        if tariffs or re.search(r'детям|для детей|до \d+ лет|льгот\w*|пенсионер\w*|по удостоверению', s, re.I):
            return ''
        return 'Вход свободный'
    if len(set(tariffs)) == 1:
        return tariffs[0]
    return combined_session_price(tariffs)


def nums(p):
    return [Decimal(x.replace(' ', '').replace(',', '.'))
            for x in re.findall(r'\d[\d ]*(?:[,.]\d{1,2}(?!\d))?', p or '')]


def format_price(minimum, maximum):
    def rubles(value):
        number = Decimal(value)
        precision = '.0f' if number == number.to_integral_value() else '.2f'
        return format(number, precision).replace('.', ',')

    if maximum is None:
        return f'от {rubles(minimum)} руб.'
    if minimum == maximum:
        return f'{rubles(minimum)} руб.'
    return f'{rubles(minimum)}–{rubles(maximum)} руб.'


def fix_price(p):
    """«4000–1200 руб.» (опечатка в источнике) -> «1200–4000 руб.»"""
    n = nums(p)
    if len(n) == 2 and n[0] > n[1] and not p.startswith('от'):
        return format_price(n[1], n[0]), True
    return p, False


def combined_session_price(prices):
    if prices and all(price == prices[0] for price in prices):
        return prices[0]
    if 'Вход свободный' in prices:
        return ''
    bounds = [nums(price) for price in prices]
    if not bounds or any(not value for value in bounds):
        return ''
    minimum = min(min(value) for value in bounds)
    maximum = None if any(price.startswith('от ') for price in prices) else max(max(value) for value in bounds)
    return format_price(minimum, maximum)


CHUV = str.maketrans({'ӑ': 'а', 'ă': 'а', 'ӗ': 'е', 'ĕ': 'е', 'ҫ': 'с', 'ç': 'с', 'ӳ': 'у', 'ÿ': 'у', 'Ӑ': 'А', 'Ă': 'А',
                      'Ӗ': 'Е', 'Ĕ': 'Е', 'Ҫ': 'С', 'Ç': 'С', 'Ӳ': 'У', 'Ÿ': 'У', '‑': '-'})


def norm(s):
    s = s.translate(CHUV).lower().replace('ё', 'е')
    s = re.sub(r'\(\d+\+\)|\d+\+', ' ', s)
    s = re.sub(r'[«»"“”„\'`.,:;!?()\-–—/]', ' ', s)
    return re.sub(r'\s+', ' ', s).strip()


def core(s):
    q = re.findall(r'[«"“]([^»"”]+)[»"”]?', s)
    return norm(' '.join(q)) if q else norm(s)


STOP = {'выступление', 'стендап', 'сольный', 'концерт', 'спектакль', 'премьера', 'спектакля', 'сказка', 'комедия', 'драма',
        'шоу', 'вечер', 'группа', 'группы', 'программа', 'в', 'и', 'на', 'с', 'для', 'по'}


def sim(a, b):
    ca, cb = core(a), core(b)
    if not ca or not cb: return 0
    if len(ca) >= 5 and len(cb) >= 5 and (ca in norm(b) or cb in norm(a)): return 1.0
    if min(len(ca), len(cb)) >= 3 and (norm(a).endswith(' ' + cb) or norm(b).endswith(' ' + ca)): return 0.95
    r = SequenceMatcher(None, ca, cb).ratio()
    ta = [w for w in norm(a).split() if w not in STOP and len(w) > 2]
    tb = [w for w in norm(b).split() if w not in STOP and len(w) > 2]
    if ta and tb:
        small, big = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
        hit = sum(1 for w in small if any(w == x or (min(len(w), len(x)) >= 4 and SequenceMatcher(None, w, x).ratio() >= 0.75) for x in big))
        if hit == len(small) and (len(small) >= 2 or (len(small[0]) >= 6 and small[0] in big)): r = max(r, 0.9)
    return r


TR = dict(zip('абвгдеёжзийклмнопрстуфхцчшщъыьэюя', ['a', 'b', 'v', 'g', 'd', 'e', 'e', 'zh', 'z', 'i', 'y', 'k', 'l', 'm', 'n', 'o', 'p',
                                                      'r', 's', 't', 'u', 'f', 'kh', 'ts', 'ch', 'sh', 'shch', '', 'y', '', 'e', 'yu', 'ya']))


def slug(s):
    s = ''.join(TR.get(ch, ch) for ch in s.translate(CHUV).lower())
    return re.sub(r'-+', '-', re.sub(r'[^a-z0-9]+', '-', s)).strip('-')[:100]


# ---------------------------------------------------------------- названия
# Род нужен для фамилии: Никита Осин → Никиты Осина, Анна Осина → Анны Осиной.
MALE_NAMES = {
    'Александр': 'Александра', 'Алексей': 'Алексея', 'Андрей': 'Андрея',
    'Антон': 'Антона', 'Артём': 'Артёма', 'Борис': 'Бориса', 'Вадим': 'Вадима',
    'Виктор': 'Виктора', 'Владимир': 'Владимира', 'Григорий': 'Григория',
    'Даниил': 'Даниила', 'Денис': 'Дениса', 'Дмитрий': 'Дмитрия', 'Евгений': 'Евгения',
    'Иван': 'Ивана', 'Игорь': 'Игоря', 'Илья': 'Ильи', 'Кирилл': 'Кирилла',
    'Лев': 'Льва', 'Леонид': 'Леонида', 'Максим': 'Максима', 'Михаил': 'Михаила',
    'Никита': 'Никиты', 'Николай': 'Николая', 'Олег': 'Олега', 'Павел': 'Павла',
    'Пётр': 'Петра', 'Петр': 'Петра', 'Сергей': 'Сергея', 'Станислав': 'Станислава',
    'Стас': 'Стаса', 'Юрий': 'Юрия',
}
FEMALE_NAMES = {
    'Алина': 'Алины', 'Алла': 'Аллы', 'Анна': 'Анны', 'Вера': 'Веры',
    'Екатерина': 'Екатерины', 'Елена': 'Елены', 'Ирина': 'Ирины',
    'Любовь': 'Любови', 'Марина': 'Марины', 'Мария': 'Марии',
    'Наталья': 'Натальи', 'Ольга': 'Ольги', 'Полина': 'Полины',
    'Светлана': 'Светланы', 'Татьяна': 'Татьяны', 'Юлия': 'Юлии',
}
ARTIST_FORMS = {'Стас Пьеха': 'Стаса Пьехи', 'Эдита Пьеха': 'Эдиты Пьехи'}


def surname_genitive(name, female):
    if name.endswith(('енко', 'швили', 'дзе', 'ых', 'их', 'ко')):
        return name
    if female:
        if name.endswith(('ова', 'ева', 'ёва', 'ина', 'ына')):
            return name[:-1] + 'ой'
        if name.endswith(('ская', 'цкая')):
            return name[:-2] + 'ой'
        if re.search(r'[бвгджзйклмнпрстфхцчшщь]$', name):
            return name
    else:
        if name.endswith(('ов', 'ев', 'ёв', 'ин', 'ын')):
            return name + 'а'
        if name.endswith(('ский', 'цкий')):
            return name[:-2] + 'ого'
    return None


def person_title(what, tags=''):
    """Склоняем распознанные имена; при неоднозначности сохраняем исходное написание."""
    if what == 'Слава' and 'концерт' in tags.casefold():
        return 'Выступление Славы', None
    if what in ARTIST_FORMS:
        return 'Выступление ' + ARTIST_FORMS[what], None
    match = re.fullmatch(r'([А-ЯЁ][а-яё]+) ([А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)*)', what)
    if match:
        first, last = match.groups()
        given = MALE_NAMES.get(first) or FEMALE_NAMES.get(first)
        if given:
            parts = [surname_genitive(part, first in FEMALE_NAMES) for part in last.split('-')]
            if all(parts):
                return f'Выступление {given} ' + '-'.join(parts), None
            return 'Выступление: ' + what, 'название собрано из имени артиста — проверить склонение'
        return what, 'проверить название: не удалось уверенно определить имя артиста'
    if re.search(r'(?i)halloween|party', what): return what, None
    if (re.match(r"^[A-Za-z][A-Za-z`' ]*$", what) or re.match(r'^[А-ЯЁ][а-яё]+$', what)
            or re.match(r'^[А-ЯЁ][а-яё]+ [А-ЯЁ][а-яё]+ (?:и )?[А-ЯЁ][а-яё]+(?: [А-ЯЁ][а-яё]+)?$', what)):
        return f'Выступление: {what.rstrip("`")}', 'название собрано из имени артиста — проверить'
    return what, None


def site_name(what):
    what = what.strip(' .,-–')
    what = re.sub(r'^группа («[^»]+»)', r'Концерт группы \1', what)
    return what[:1].upper() + what[1:]


def official_name(title, kind):
    """Название события с официального сайта -> в стиле сайта («Премьера спектакля «X»», «Спектакль «X» (гастроли)»)."""
    prem = re.search(r'\(премьера\)', title, re.I)
    tour = re.search(r'\(гастроли\)', title, re.I)
    t = re.sub(r'\s*\((премьера|гастроли)\)', '', title, flags=re.I).strip().strip('«»"')
    if re.search(r'(?i)закулисье|экскурси', t): return f'Экскурсия «{t}»'
    if prem: return f'Премьера спектакля «{t}»'
    return f'{kind} «{t}»' + (' (гастроли)' if tour else '')


# ---------------------------------------------------------------- основной расчёт
def performance_url(c):
    link = (c['srcid'] or '').rstrip('/')
    path = urlsplit(link).path.strip('/')
    if not path or path in ('afisha', 'events', 'repertoire', 'go', 'teatr') or link == c.get('listing_url', '').rstrip('/'):
        return ''
    return link


def performance_titles(title):
    variants = set()
    for part in title.split('/'):
        part = re.sub(r'\s*\((?:гастроли|премьера)\)', '', part, flags=re.I)
        variants.add(core(part))
        # У площадки и агрегатора могут отличаться перевод и подпись автора.
        author = r'(?:[А-ЯЁ]\.\s*){1,2}[А-ЯЁ][а-яё-]+'
        credit = re.match(rf'^\s*(?:{author}(?:\s+по (?:{author}|[^.]+))?|по [^.]+)\.\s+(.+)$', part, re.I)
        if credit:
            variants.add(core(credit[1]))
    return variants - {''}


def same_performance(c, peer, clock, equivalents):
    link = c['show_url']
    if link and (link == peer['show_url'] or link in peer.get('session_links', {}).get(clock, ())):
        return True
    return (bool(peer['srcid']) and equivalents.get(c['srcid']) == peer['srcid']) or bool(c['show_titles'] & peer['show_titles'])


def reconcile_source_slots(candidates, equivalents, holds, hold_times, held_sessions):
    """Сверяем каждый сеанс, сохраняя у запасного источника остальные даты и часы."""
    slots = collections.defaultdict(list)
    known_days = collections.defaultdict(set)
    for c in candidates:
        venue = c['code'] or c['p43']
        c['source_rank'] = 2 if c.get('official') else int(not c['src'].endswith('анонсы'))
        c['show_url'] = performance_url(c)
        c['show_titles'] = performance_titles(c['title'])
        for day in c['dates'] if venue and not c.get('hours') else ():
            for clock in c['times']:
                slots[venue, day, clock].append(c)
                known_days[venue].add(day)

    # Сохраняем ручные решения и для расписаний с часами работы или интервалом дат.
    def schedule_key(c):
        return c['code'] or c['p43'], c['d1'], c['d2'], tuple(c['dates']), tuple(c['times'])

    confirmed = collections.defaultdict(list)
    for c in candidates:
        if c['srcid'] in equivalents.values() and c['times']:
            confirmed[c['srcid'], schedule_key(c)].append(c)

    result = []
    hold_days = {day for _, day, _ in holds}
    for c in candidates:
        primary = confirmed.get((equivalents.get(c['srcid']), schedule_key(c)), [])
        if len(primary) == 1 and primary[0] is not c:
            primary[0].setdefault('aliases', []).append(c)
            continue
        venue = c['code'] or c['p43']
        blocked = {}
        warnings = set()
        owners = {}
        for day in sorted(known_days[venue] | hold_days):
            if not c['d1'] <= day <= c['d2'] or (c['dates'] and day not in c['dates']):
                continue
            removed = set()
            if c['src'].startswith('afisha21:') and day in hold_days:
                removed = hold_times(c['srcid'], venue, c['title'], day).intersection(c['times'])
                held_sessions.update((venue, day, norm(c['title']), t) for t in removed)
            for clock in c['times']:
                if clock in removed or c.get('hours'):
                    continue
                peers = slots[venue, day, clock]
                stronger = [p for p in peers if p is not c and (
                    p['source_rank'] > c['source_rank'] or equivalents.get(c['srcid']) == p['srcid'])]
                matched = [p for p in stronger if same_performance(c, p, clock, equivalents)]
                if matched:
                    top = max(p['source_rank'] for p in matched)
                    matched = [p for p in matched if p['source_rank'] == top]
                if len(matched) == 1:
                    removed.add(clock)
                    owners[id(matched[0])] = matched[0]
                    continue
                for peer in peers:
                    if (peer is not c and peer['source_rank'] >= c['source_rank']
                            and equivalents.get(peer['srcid']) != c['srcid']):
                        warnings.add(f"{day:%d.%m} {clock} — {peer['sitename']}")
            if removed:
                blocked[day] = removed

        if warnings:
            message = 'сверить события на одной площадке в одно время: ' + ', '.join(sorted(warnings))
            c = dict(c, slot_warning=message, flags=[*c['flags'], message])
        if not blocked:
            result.append(c)
            continue

        parts = []
        if c['dates']:
            groups = collections.defaultdict(list)
            for day in c['dates']:
                clocks = tuple(t for t in c['times'] if t not in blocked.get(day, ()))
                if clocks:
                    groups[clocks].append(day)
            for clocks, days in groups.items():
                parts.append(dict(c, dates=days, d1=days[0], d2=days[-1], times=list(clocks)))
        else:
            first = c['d1']
            for day, removed in sorted(blocked.items()):
                if first < day:
                    parts.append(dict(c, d1=first, d2=day - dt.timedelta(days=1)))
                clocks = [t for t in c['times'] if t not in removed]
                if clocks:
                    parts.append(dict(c, dates=[day], d1=day, d2=day, times=clocks))
                first = day + dt.timedelta(days=1)
            if first <= c['d2']:
                parts.append(dict(c, d1=first))
        if not parts and len(owners) == 1:
            next(iter(owners.values())).setdefault('aliases', []).append(c)
        result.extend(parts)
    return result


def unique_code(base, digest, reserved):
    code = f'{base}-{digest}'
    index = 1
    while code in reserved:
        index += 1
        code = f'{base}-{digest}-{index}'
    return code


def run(rows, a21, generic, venues, theatres, vname, today, ticket_holds=None, same_events=None, venue_aliases=None, confirmed_venues=None, announcement_detail=None):
    """
    rows     — строки выгрузки сайта (csv.DictReader)
    a21      — dict(ann, theatre) от afisha21 или None
    generic  — [dict(name, url, code, place, official, kind, events=[...])]
    venues   — [(regex, code, place)] для анонсов afisha21
    theatres — {название в театральной таблице afisha21: (code, place)}
    vname    — {код площадки: название}
    """
    global TODAY
    TODAY = today
    venue_aliases = venue_aliases or {}
    title_similarity = lru_cache(maxsize=16384)(sim)
    confirmed = [(re.compile(r'(?<![\w-])' + re.escape(alias) + r'(?![\w-])', re.I), dest)
                 for alias, dest in (confirmed_venues or {}).items()]
    codes_used = {r['IE_CODE'] for r in rows}

    def pdt(s):
        for f in ('%d.%m.%Y %H:%M:%S', '%d.%m.%Y %H:%M', '%d.%m.%Y'):
            try: return dt.datetime.strptime(s.strip(), f)
            except ValueError: pass

    site = []
    for r in rows:
        a, b = pdt(r['IE_ACTIVE_FROM']), pdt(r['IE_ACTIVE_TO'])
        if not a: continue
        last = (b or a).date()
        if last < TODAY: continue
        rec = bool(re.search(r'постоянная|виртуальная|каждую|каждое', r['IP_PROP28']))
        site.append(dict(r=r, d=TODAY if rec else a.date(), d2=dt.date(2099, 1, 1) if rec else last, name=r['IE_NAME'], rec=rec))

    cand, skipped = [], []
    sold_out_sessions, held_sessions = set(), set()

    # Только подтверждение продажи в билетной системе снимает правило при этой сверке.
    active_holds = dict(ticket_holds or {})
    for source in generic:
        if source.get('type') == 'chuvdram':
            for event in source['events']:
                if event.get('price') and event.get('price_url') and not event.get('sold_out'):
                    for time in event['times']:
                        active_holds.pop((event['url'].rstrip('/'), event['d'], time), None)

    def hold_times(url, venue, title, day):
        if not active_holds:
            return set()
        aliases = {core(alias) for alias in title.split('/')} | {core(title)}
        aliases.update(name.split(' ', 1)[1] for name in tuple(aliases)
                       if ' ' in name and name.split(' ', 1)[0] in GENRE_OK | {'спектакль'})
        return {time for (page, date, time), (place, name) in active_holds.items()
                if date == day and (url.rstrip('/') == page or
                                    (place and name and norm(place) == norm(vname.get(venue, venue)) and core(name) in aliases))}

    # официальные сайты и прочие «структурные» источники
    for g in generic:
        by_day = collections.OrderedDict()
        for e in g['events']:
            if e['d'] < TODAY or not e['title']: continue
            group = by_day.setdefault((e['d'], e['title'], e.get('session_place', '')), [])
            held = hold_times(e['url'], g['code'] or g['place'] or e['place'], e['title'], e['d'])
            if not held.intersection(e['times']) or e.get('sold_out'):
                group.append(e)
                continue
            group.append(dict(e, times=[t for t in e['times'] if t in held], ticket_hold=True))
            other_times = [t for t in e['times'] if t not in held]
            if other_times:
                group.append(dict(e, times=other_times))
        for (d, title, session_place), sessions in by_day.items():
            remaining = [item for item in sessions if not (item.get('sold_out') or item.get('ticket_hold'))]
            e = (remaining or sessions)[0]
            times = sorted({time for item in sessions for time in item['times']}, key=lambda value: tuple(map(int, value.split('.'))))
            available_times = {time for item in remaining for time in item['times']}
            listed_times = [time for time in times if time in available_times]
            excluded_times = set(times) - available_times
            tariffs = [fix_price(item['price']) for item in remaining]
            price = combined_session_price([value for value, _ in tariffs])
            swapped = any(reversed_price for _, reversed_price in tariffs)
            flags = ['цена в источнике была перевёрнута — исправлено'] if swapped else []
            session_priced = any(item.get('session_priced') for item in sessions)
            session_prices, session_issues = {}, {}
            for time in listed_times:
                priced = [item for item in remaining if time in item['times']]
                session_issues[time] = {item['price_issue'] for item in priced if item.get('price_issue')}
                values = {fix_price(item['price'])[0] for item in priced}
                value = next(iter(values)) if len(values) == 1 else ''
                sources = {item.get('price_url') or item['url'] for item in priced if item['price']}
                session_prices[time] = (value, next(iter(sources)) if len(sources) == 1 else '')
            if session_priced and remaining:
                price = combined_session_price([value for value, _ in session_prices.values()])
                if not price:
                    reasons = sorted({item['price_issue'] for item in remaining if item.get('price_issue')})
                    flags.extend(reasons or ['цена не подтверждена для всех сеансов'])
            code = '' if session_place else g['code']
            place = session_place or g['place'] or e['place']
            if session_place:
                for pattern, mapped_code, mapped_place in venues:
                    if re.fullmatch(pattern, session_place, re.I):
                        code, place = mapped_code, mapped_place or session_place
                        break
            venue = code or place
            for time in excluded_times or ([''] if not remaining and not times else []):
                slot = [item for item in sessions if not time or time in item['times']]
                counter = sold_out_sessions if all(item.get('sold_out') for item in slot) else held_sessions
                counter.add((venue, d, title if counter is sold_out_sessions else norm(title), time))
            kind = e['kind'] if e['kind'].lower() in GENRE_OK | {'моноспектакль', 'мастер-класс'} else g['kind']
            session_links = collections.defaultdict(set)
            for item in sessions:
                for t in item['times']:
                    if item.get('ticket_url'):
                        session_links[t].add(item['ticket_url'].rstrip('/'))
            updates = ' | '.join(f'{time}: {value} ({link})' if link else f'{time}: {value}'
                                 for time, (value, link) in session_prices.items() if value)
            cand.append(dict(src=g['name'], srcid=e['url'], dates=[d], d1=d, d2=d, times=times,
                             title=re.sub(r'\s*\((премьера|гастроли)\)', '', title, flags=re.I), sitename=official_name(title, kind),
                             place=place, code=code, p43='' if code else place,
                             price=price, official=g['official'], listing_url=g.get('url', ''), tags='театр', section_genre=e['kind'], flags=flags, session_priced=session_priced,
                             session_prices=session_prices, session_links=session_links, session_issues=session_issues, excluded_times=excluded_times, excluded=not remaining,
                             raw=' | '.join(filter(None, [f"{d.strftime('%d.%m.%Y')} {', '.join(listed_times)}", e['raw'], updates]))))

    if a21:
        seen_th = set()
        for t in a21['theatre']:
            d = t['date']
            code, p43 = theatres.get(t['place'], ('', t['place']))
            times = times_of(t['times'])
            key = (d, t['title'], t['place'], tuple(times))
            if d < TODAY or key in seen_th: continue
            seen_th.add(key)
            name = re.sub(r'\s*\(\d+\+\)', '', t['title']).strip()
            parts = re.findall(r'"([^"]+)"', name)
            name = ' / '.join(parts) if parts else name.strip('"')
            g = t['genre'].lower().split(' #')[0].strip()
            kind = g.capitalize() if g in GENRE_OK else 'Спектакль'
            if norm(name).split()[:1] == [kind.lower()]: kind = 'Спектакль'
            price, swapped = fix_price(t['price'].replace('-', '–'))
            cand.append(dict(src='afisha21: театры', srcid=t['url'], dates=[d], d1=d, d2=d,
                             times=times,
                             title=name, sitename=f'{kind} «{name}»', place=t['place'], code=code, p43=p43, price=price,
                             tags='театр', section_genre=t['genre'], flags=['цена в источнике была перевёрнута — исправлено'] if swapped else [],
                             raw=f"{d.strftime('%d.%m.%Y')} {t['times']} | {t['title']} | {t['genre']} | {t['place']} | {t['price']}"))

        date_prefix = r'^(?:(?:[Сс]\s+|по\s+|,\s*|и\s+|-\s*|–\s*)*\d{1,2}(?:\s*(?:,|и|-|–)\s*\d{1,2})*\s*(?:' + MON_RE + r')?\s*)+(?:[-–]\s*)?'

        def find_venue(text):
            best = None
            for pat, code, p43 in venues:
                m = re.match(pat, text, re.I)
                if m and (best is None or m.end() > len(best[0])):
                    best = m.group(0), code, p43, text[m.end():].strip()
            return best

        for a in a21['ann']:
            full = a['title'] + ' ' + a['intro']
            if re.match(r'^(Расписание|Каждое|Каждую)', a['title']):
                skipped.append((full, 'расписание/регулярное событие без конкретной даты')); continue
            dates, r1, r2 = parse_dates(a['title'])
            if not dates and not r1:
                dates, r1, r2 = parse_dates(a['intro'])
                if dates and re.search(r'[Оо]ткрыти[ея]', a['intro']):
                    skipped.append((full, 'выставка: в анонсе только дата открытия, нет срока работы')); continue
            d1 = r1 or (dates[0] if dates else None); d2 = r2 or (dates[-1] if dates else None)
            if not d1 or not d2:
                skipped.append((full, 'нет даты')); continue
            if d2 < TODAY: continue
            title = re.sub(r'\s*\(\d+\+\)|\s+\d+\+$', '', a['title']).strip()
            rest = re.sub(date_prefix, '', title).strip()
            flags, v = [], None
            m = re.match(r'^(?:[Вв]о?|[Нн]а|[Вв]озле)\s+(.*)$', rest)
            if m:
                v = find_venue(m.group(1)); what = v[3] if v else m.group(1)
            elif find_venue(rest):
                v = find_venue(rest); what = v[3]
            else:
                what = rest
                for mm in re.finditer(r'\s(?:в|во|на)\s+', rest):
                    v2 = find_venue(rest[mm.end():])
                    if v2:
                        v = v2; what = (rest[:mm.start()] + ' ' + v2[3]).strip(); break
            if not v and confirmed:
                matches = [(match, dest) for pattern, dest in confirmed
                           if (match := pattern.search(title))]
                if not matches:
                    for loc in re.finditer(r'\b(?:в|во|на|возле)\s+', a['intro'], re.I):
                        matches.extend((match, dest) for pattern, dest in confirmed
                                       if (match := pattern.match(a['intro'], loc.end())))
                if len({dest for _, dest in matches}) == 1:
                    match, (code, place) = max(matches, key=lambda pair: len(pair[0][0]))
                    v = (match[0], code, place, '')
                    # Ведущая площадка отделяется от названия, упоминание внутри фразы сохраняется.
                    if what.casefold().startswith(match[0].casefold()):
                        what = what[len(match[0]):].strip() or what
            if v and v[1] == 'qjlO9uTs' and what.startswith('«'): what = 'Концерт ' + what
            if not v: flags.append('площадка не распознана — добавьте её в config.xml')
            what, name_flag = person_title(what.strip(), a['tags'])
            if name_flag: flags.append(name_flag)
            elif what.startswith('«'): flags.append('проверить название: в источнике нет типа события (концерт, акция…)')
            times = times_of(a['intro'])
            rng = re.search(r'[Сс]\s*(\d{1,2})[:.](\d{2})\s*до', a['intro'])
            hours = re.search(r'\bс\s*(\d{1,2}[:.]\d{2})\s+до\s+(\d{1,2}[:.]\d{2})(?:\s*\((кроме [^()]+)\))?', a['intro'], re.I)
            closing = schedule = ''
            if hours:
                times = times_of(hours[1])
                closing = times_of(hours[2])[0]
                schedule = f'с {hours[1]} до {hours[2]}' + (f' ({hours[3]})' if hours[3] else '')
            elif rng:
                times = [f'{int(rng.group(1))}.{rng.group(2)}']
            price, swapped = fix_price(price_of(a['intro']))
            if announcement_detail and (not price or not times):
                days = set(dates) or {d1 + dt.timedelta(days=i) for i in range((d2-d1).days + 1)}
                detail_price, detail_clock = announcement_detail(a, days, times)
                if not price and not FREE.search(a['intro']) and not TARIFF.search(a['intro']):
                    price, swapped = fix_price(detail_price)
                    if price:
                        full += f' | Полная карточка: {price}'
                if not times and detail_clock:
                    times = [detail_clock]
                    full += f' | Начало по полной карточке: {detail_clock}'
            if not price and FREE.search(a['intro']):
                flags.append('уточнить условия бесплатного входа и платных тарифов')
            if swapped: flags.append('цена в источнике была перевёрнута — исправлено')
            cand.append(dict(src='afisha21: анонсы', srcid='https://afisha21.ru/go/' + a['id'], dates=dates, d1=d1, d2=d2,
                             times=times, closing=closing, hours=schedule, title=what, sitename=site_name(what), place=v[0] if v else '',
                             code=v[1] if v else '', p43=v[2] if v else '', price=price, tags=a['tags'], flags=flags, raw=full))

    cand = [c for c in reconcile_source_slots(cand, same_events or {}, active_holds, hold_times, held_sessions)
            if c['d2'] >= today]

    def external_id(c):
        if '/go/' in c['srcid']:
            return 'a21-' + c['srcid'].rsplit('/', 1)[-1]
        return 'src-' + c['d1'].strftime('%d%m%Y') + '-' + slug(c['sitename'])[:40]

    # ---- сопоставление
    def overlaps(c, s):
        if c['dates']: return any(s['d'] <= d <= s['d2'] for d in c['dates'])
        return c['d1'] <= s['d2'] and s['d'] <= c['d2']

    def site_place(s):
        return unescape(re.sub(r'<[^>]+>', ' ', s['r']['IP_PROP43'].removeprefix('[HTML]'))).strip()

    def same_venue(c, s):
        code = s['r']['IP_PROP17']
        if c['code'] and code:
            return c['code'] == code
        left = c['p43'] or vname.get(c['code'], '')
        right = site_place(s) or vname.get(code, '')
        if c['code'] and venue_aliases.get(norm(right)) == c['code']:
            return True
        if code and venue_aliases.get(norm(left)) == code:
            return True
        return bool(left and right) and norm(left) == norm(right)

    def best_matches(c, venue_strict=True, excluded_ids=()):
        best, score = [], MATCH
        for s in site:
            if s['r']['IE_ID'] in excluded_ids or not overlaps(c, s): continue
            if venue_strict and not same_venue(c, s): continue
            value = title_similarity(c['sitename'], s['name'])
            if value > score:
                best, score = [s], value
            elif value == score:
                best.append(s)
        return best, score

    def assign_match(c, excluded_ids=()):
        candidates, _ = best_matches(c, excluded_ids=excluded_ids)
        c['match'] = candidates[0] if len(candidates) == 1 else None
        c['ambiguous'] = candidates if len(candidates) > 1 else []
        c['venue_conflict'] = None
        if not candidates:
            other, score = best_matches(c, venue_strict=False, excluded_ids=excluded_ids)
            if other and score >= 0.9:
                if len(other) == 1:
                    c['venue_conflict'] = other[0]
                else:
                    c['ambiguous'] = other

    xml_counts = collections.Counter(r['IE_XML_ID'] for r in rows)
    active_xml = {s['r']['IE_XML_ID']: s for s in site}
    for c in cand:
        assign_match(c)
        previous = []
        for source in [c, *c.get('aliases', [])]:
            external = external_id(source)
            target = active_xml.get(external)
            if (target and xml_counts[external] == 1 and overlaps(c, target) and same_venue(c, target)
                    and (external.startswith('a21-') or core(source['sitename']) == core(target['name']))
                    and target not in previous):
                previous.append(target)
        if previous:
            c.update(match=previous[0] if len(previous) == 1 else None,
                     ambiguous=previous if len(previous) > 1 else [], venue_conflict=None)

    structured = [c for c in cand if not c['src'].endswith('анонсы')]

    # до какой даты источник покрывает площадку
    coverage = collections.defaultdict(lambda: dt.date(1900, 1, 1))
    for c in structured:
        if c['code']: coverage[c['code']] = max(coverage[c['code']], c['d1'])

    def prop28(c):
        t = c.get('hours') or ' и '.join(c['times'])
        if c['dates']:
            by_m = collections.OrderedDict()
            for d in c['dates']: by_m.setdefault((d.year, d.month), []).append(str(d.day))
            ds = ' и '.join((' и '.join(v) if len(v) <= 2 else ', '.join(v[:-1]) + ' и ' + v[-1]) + ' ' + MON_GEN[m] for (_, m), v in by_m.items())
        else:
            ds = f"с {c['d1'].day} {MON_GEN[c['d1'].month]} по {c['d2'].day} {MON_GEN[c['d2'].month]}"
        return (ds + (' ' + t if t else '')).strip()

    def fmt(d, t):
        if not t: return d.strftime('%d.%m.%Y')
        h, mi = t.split('.')
        return f"{d.strftime('%d.%m.%Y')} {int(h):02d}:{mi}:00"

    def site_times(s): return sorted(set(times_of(s['r']['IP_PROP28'])))

    def ticket_card_times(s):
        _, sep, start = s['r']['IE_ACTIVE_FROM'].strip().partition(' ')
        initial = set(times_of(start)) if sep else set()
        listed = set(site_times(s))
        if listed and not initial.issubset(listed):
            return set()
        return listed or initial

    def matching_ticket_cards(c, allow_partial=False):
        matches = []
        for s in site:
            if s['rec'] or s['d'] != c['d1'] or s['d2'] != c['d1']:
                continue
            if not same_venue(c, s) or title_similarity(c['sitename'], s['name']) < 0.9:
                continue
            times = ticket_card_times(s)
            if times and (times.issubset(c['times']) or (allow_partial and times.intersection(c['times']))):
                matches.append((s, times))
        return matches

    def price_signature(price):
        values = sorted(nums(price))
        if not values and re.search(r'бесплатно|вход свободный', price, re.I):
            values = [Decimal(0)]
        return price.strip().lower().startswith('от '), values

    def same_ticket_price(current, checked):
        old = price_signature(current)
        new = price_signature(checked)
        # Минимальная цена сама по себе не отменяет уже известный максимум.
        return old == new or (new[0] and old[1][:1] == new[1])

    def sections_for(c):
        return event_sections(c, vname.get(c['code']) or c['p43'] or c['place'], today)

    def section_notes(c, target):
        row = target['r']
        if row.get('IC_GROUP0') == '':
            sections = sections_for(c)
            if sections:
                return [('Разделы', '', ' | '.join(sections))]
        current = row.get('_flat_sections')
        if current:
            if target['d'] != target['d2'] and (target['d'], target['d2']) != (c['d1'], c['d2']):
                return []
            weekend = 'Ближайшие выходные'
            sections = sections_for(c)
            desired = list(current)
            if weekend in sections and weekend not in current:
                desired.append(weekend)
            elif weekend not in sections and weekend in current:
                desired.remove(weekend)
                if not desired:
                    desired = sections
            if desired and desired != current:
                return [('Разделы', ' | '.join(current), ' | '.join(desired))]
        return []

    changes, new, same, seen = [], [], 0, set()
    ticket_matches = set()
    for c in cand:
        excluded_times = c.get('excluded_times', set())
        if c.get('slot_warning') and not c.get('excluded'):
            targets = c['ambiguous'] or [target for target in (c['match'], c['venue_conflict']) if target]
            if targets:
                for target in targets:
                    ticket_matches.add(target['r']['IE_ID'])
                    changes.append((c, [('Сопоставление', target['name'], c['slot_warning'])], target))
            else:
                new.append(dict(c, times=[time for time in c['times'] if time not in excluded_times]))
            continue
        if c.get('excluded'):
            ticket_matches.update(s['r']['IE_ID'] for s, _ in matching_ticket_cards(c))
            c['venue_conflict'] = None
            continue
        targets = matching_ticket_cards(c, allow_partial=c.get('session_priced')) if c.get('session_priced') or excluded_times else []
        if excluded_times:
            excluded = {s['r']['IE_ID'] for s, times in targets if times <= excluded_times}
            ticket_matches.update(excluded)
            if c['match'] and c['match']['r']['IE_ID'] in excluded:
                assign_match(c, excluded_ids=excluded)
            targets = [(s, times - excluded_times) for s, times in targets if times - excluded_times]
        if c.get('session_priced'):
            if targets:
                c['match'] = c['venue_conflict'] = None
                used_times = collections.Counter(time for _, times in targets for time in times)
                for target, times in targets:
                    ticket_matches.add(target['r']['IE_ID'])
                    old_price = target['r']['IP_PROP19']
                    price = combined_session_price([c['session_prices'].get(time, ('', ''))[0] for time in times])
                    if not times.issubset(c['session_prices']):
                        notes = [('Проверка цены', old_price, 'не все сеансы карточки найдены в источнике')]
                    elif any(used_times[time] > 1 for time in times):
                        notes = [('Проверка цены', old_price, 'несколько карточек Битрикса для одного сеанса')]
                    elif not price:
                        notes = [('Проверка цены', old_price, '; '.join(c['flags']) or 'цена сеанса не подтверждена')]
                    elif not same_ticket_price(old_price, price):
                        notes = [('Цена', old_price, price)]
                    else:
                        notes = []
                    if all(used_times[time] == 1 for time in times):
                        notes.extend(section_notes(c, target))
                    if not notes:
                        same += 1
                        continue
                    source_urls = {link for time, (_, link) in c['session_prices'].items() if time in times and link}
                    source = dict(c, srcid=next(iter(source_urls))) if len(source_urls) == 1 else c
                    changes.append((source, notes, target))
                remaining = [t for t in c['times'] if t not in used_times and t not in excluded_times]
                if remaining:
                    price = combined_session_price([c['session_prices'][t][0] for t in remaining])
                    issues = sorted(set().union(*(c['session_issues'][t] for t in remaining)))
                    flags = [] if price else issues or ['цена сеанса не подтверждена']
                    details = [f"{t}: {c['session_prices'][t][0]}" for t in remaining]
                    new.append(dict(c, times=remaining, price=price, flags=flags, extra_sessions=True,
                                    raw=' | '.join([c['title'], *details])))
                continue
        if c['ambiguous']:
            for target in c['ambiguous']:
                ticket_matches.add(target['r']['IE_ID'])
                changes.append((c, [('Сопоставление', target['name'], c['sitename'])], target))
            continue
        s = c['match']
        if c['venue_conflict']:
            s = c['venue_conflict']
            if (s['r']['IE_ID'], 'venue') not in seen:
                seen.add((s['r']['IE_ID'], 'venue'))
                sc = s['r']['IP_PROP17']
                changes.append((c, [('Площадка', (vname.get(sc, sc) + f' (код {sc})' if sc else site_place(s)), c['place'] + (f" (код {c['code']})" if c['code'] else ''))], s))
            continue
        if not s:
            new.append(dict(c, times=[time for time in c['times'] if time not in excluded_times]))
            continue
        if s['rec']: same += 1; continue
        notes = section_notes(c, s)
        st, ct = site_times(s), sorted(set(c['times']))
        if (s['r']['IE_XML_ID'] == external_id(c) and c['src'].endswith('анонсы')
                and (c.get('hours') or len(c['dates']) > 1)):
            end = fmt(c['d2'], c.get('closing') or (c['times'][-1] if c['times'] else ''))
            for field, label, value in [('IP_PROP28', 'Расписание', prop28(c)), ('IE_ACTIVE_TO', 'Конец расписания', end)]:
                if s['r'][field] != value:
                    notes.append((label, s['r'][field], value))
        elif not c.get('hours') and not excluded_times and ct and st and ct != st: notes.append(('Время', ', '.join(st), ', '.join(ct)))
        sp_, cp = nums(s['r']['IP_PROP19']), nums(c['price'])
        if c.get('session_priced'):
            if not c['price'] or not same_ticket_price(s['r']['IP_PROP19'], c['price']):
                reason = '; '.join(c['flags']) or 'не совпали дата, время или площадка сеанса'
                notes.append(('Проверка цены', s['r']['IP_PROP19'], reason))
        elif cp and (not sp_ or sorted(sp_) != sorted(cp)):
            notes.append(('Цена', s['r']['IP_PROP19'], c['price']))
        if not notes: same += 1; continue
        key = (s['r']['IE_ID'], tuple(notes))
        if key in seen: continue
        seen.add(key)
        changes.append((c, notes, s))

    matched = {c['match']['r']['IE_ID'] for c in cand if c['match']} | {c['venue_conflict']['r']['IE_ID'] for c in cand if c['venue_conflict']} | ticket_matches
    missing = []
    for s in site:
        if s['r']['IE_ID'] in matched or s['rec']: continue
        sc = s['r']['IP_PROP17']
        other = sorted((c for c in cand if (not sc or not c['code'] or c['code'] == sc) and title_similarity(c['sitename'], s['name']) >= 0.85),
                       key=lambda c: abs((c['d1'] - s['d']).days))
        late = sc and sc in coverage and s['d'] > coverage[sc]
        if other:
            o = other[0]
            ds = ', '.join(x.strftime('%d.%m') for x in (o['dates'] or [o['d1']]))
            reason = f"В источнике на эту дату нет; ближайший показ — {ds}: {o['raw'][:110]}"
            if late: reason += f" (источник публикует афишу этой площадки только до {coverage[sc].strftime('%d.%m')})"
        elif late:
            reason = f"Источник публикует афишу этой площадки только до {coverage[sc].strftime('%d.%m')} — перепроверить позже"
        else:
            reason = 'Не найдено в источниках — проверить вручную (возможно, отменено или источник его не публикует)'
        missing.append((s, reason))

    # ---- строки импорта для новых событий
    imp = []
    identity_counts = collections.Counter(external_id(c) for c in new)
    for c in new:
        t0 = c['times'][0] if c['times'] else ''
        t1 = c.get('closing') or (c['times'][-1] if c['times'] else '')
        afrom = fmt(c['d1'], t0)
        ato = fmt(c['d2'], t1) if c['d2'] != c['d1'] else (fmt(c['d1'], t1) if len(c['times']) > 1 or c.get('closing') else '')
        code = slug(c['sitename']) or 'event'
        identity = (c['code'] or c['p43'], c['srcid'], c['sitename'], afrom, prop28(c))
        digest = hashlib.sha256(repr(identity).encode()).hexdigest()[:12]
        if identity_counts[external_id(c)] > 1:
            code = unique_code(code, digest, codes_used)
        if code in codes_used: code = code + str(random.Random(code + afrom).randint(1000, 9999))
        if code in codes_used:
            code = unique_code(code, digest, codes_used)
        codes_used.add(code)
        flags = list(c['flags'])
        sections = sections_for(c)
        if not sections:
            flags.append('раздел афиши не определён')
        if c['p43'] and '(' not in c['p43'] and not c['code']: flags.append('добавить адрес площадки')
        if not c['price'] and not c.get('session_priced') and not any('тариф' in f for f in flags): flags.append('цена не указана в источнике')
        if not c['times']: flags.append('время не указано в источнике')
        xml = 'a21-' + c['srcid'].rsplit('/', 1)[-1] if '/go/' in c['srcid'] else 'src-' + afrom[:10].replace('.', '') + '-' + code[:40]
        if identity_counts[external_id(c)] > 1:
            xml = external_id(c) + '-' + digest
        if c.get('extra_sessions'):
            xml += '-' + c['times'][0].replace('.', '')
        imp.append(dict(c=c, flags=flags, digest=digest, sections=sections, row={
            'IE_XML_ID': xml, 'IE_NAME': c['sitename'], 'IE_ID': '', 'IE_ACTIVE': 'Y',
            'IE_ACTIVE_FROM': afrom, 'IE_ACTIVE_TO': ato, 'IE_CODE': code, 'IP_PROP20': 'Нет',
            'IP_PROP28': prop28(c), 'IP_PROP27': '', 'IP_PROP18': '', 'IP_PROP17': c['code'],
            'IP_PROP43': ('[HTML]' + c['p43']) if (c['p43'] and not c['code']) else '', 'IP_PROP53': '', 'IP_PROP19': c['price'],
            'IP_PROP44': '', 'IP_PROP47': '', 'IP_PROP46': ''}))
    reserved = {i['row']['IE_XML_ID'] for i in imp} | set(xml_counts)
    repeated = collections.Counter(i['row']['IE_XML_ID'] for i in imp)
    for item in imp:
        row = item['row']
        if repeated[row['IE_XML_ID']] > 1:
            row['IE_XML_ID'] = unique_code(row['IE_XML_ID'], item['digest'], reserved)
            reserved.add(row['IE_XML_ID'])

    safe = []
    for item in imp:
        xml = item['row']['IE_XML_ID']
        if xml_counts[xml]:
            skipped.append((item['row']['IE_NAME'], f'Внешний код {xml} уже есть в выгрузке — проверить сопоставление'))
        else:
            safe.append(item)
    imp = safe

    return dict(
        same=same, skipped=skipped, sold_out=len(sold_out_sessions),
        sold_out_rows=[(day.isoformat(), clock, vname.get(venue, venue), title)
                       for venue, day, title, clock in sorted(sold_out_sessions)], ticket_holds=len(held_sessions),
        site_count=len(site), cand_count=len(cand),
        changes=[dict(id=s['r']['IE_ID'], name=s['r']['IE_NAME'], date=s['d'].strftime('%d.%m.%Y'), notes=n, src=c['srcid'], raw=c['raw'])
                 for c, n, s in changes],
        new=[dict(row=i['row'], src=i['c']['src'], url=i['c']['srcid'], raw=i['c']['raw'], tags=i['c']['tags'],
                  sections=i['sections'], venue=vname.get(i['c']['code']) or i['c']['p43'] or i['c']['place'], flags=i['flags']) for i in imp],
        missing=[dict(id=s['r']['IE_ID'], name=s['name'], date=s['d'].strftime('%d.%m.%Y'), when=s['r']['IP_PROP28'],
                      venue=vname.get(s['r']['IP_PROP17']) or s['r']['IP_PROP43'].replace('[HTML]', ''), reason=r) for s, r in missing],
    )
