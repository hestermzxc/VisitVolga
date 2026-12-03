"""Группировка исходных написаний и сохранение подтверждённых площадок."""
import os
import re
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from openpyxl import load_workbook

SHEET = 'Площадки на проверку'
COLUMNS = ['Как в источнике', 'Событий', 'Пример анонса', 'Ссылка', 'Код площадки', 'Площадка с адресом']
WARNING = 'площадка не распознана'
# Эти фразы служат подсказками редактору. Адрес или код подтверждает человек.
QUOTED = r'(?:«[^»]+»|"[^"]+")'
VENUE_HINT = re.compile(
    r'(?<=в )«[Тт]еатре [^»]+»'
    r'|\b[Бб]иблиотеке имени (?:[А-ЯЁ]\.\s*)*[А-ЯЁ][а-яё-]+'
    r'|\b[Сс]портшколе №\s*\d+(?:\s+[А-ЯЁ][а-яё-]+)?'
    r'|\b[Кк]онцертном зале Института культуры'
    r'|\b[Ее]льниковской роще(?: \(НЧК\))?')
# Названия учреждений в начале предложения также пишутся с прописной буквы.
QUOTED_VENUE = re.compile(r'\b(?:ресторан[ае]?|гастробар[ае]?|бар[ае]?|фок|спортшкол[ае]|'
                          r'фитнес-центр[еа]?|данс-клуб[еа]?|театр[еа]?)\s+' + QUOTED, re.I)


def group_venues(events):
    groups = {}
    for event in events:
        if not any(flag.startswith(WARNING) for flag in event['flags']):
            continue
        raw = event['raw']
        match = QUOTED_VENUE.search(raw) or VENUE_HINT.search(raw)
        spelling = match[0] if match else ''
        key = ('venue', spelling.casefold()) if spelling else ('event', event['url'], raw)
        row = groups.setdefault(key, [spelling, 0, raw, event['url'], '', ''])
        row[1] += 1
    return sorted(groups.values(), key=lambda row: (-row[1], row[0].casefold(), row[2]))


def alias_rules(root):
    rules = {}
    codes = {v.get('code') for v in root.findall('./venues/venue') if v.get('code')}
    for node in root.findall('./venues/alias'):
        add_rule(rules, node.get('text', ''), node.get('code', ''), node.get('place', ''), codes)
    return rules, codes


def add_rule(rules, text, code, place, codes):
    if not text or bool(code) == bool(place):
        raise ValueError('Укажите исходное написание и заполните одно поле назначения (код или адрес).')
    if code and code not in codes:
        raise ValueError(f'В справочнике нет кода {code} для «{text}».')
    previous = rules.setdefault(text.casefold(), (code, place))
    if previous != (code, place):
        raise ValueError(f'Разные площадки для одного написания «{text}».')


def apply_review(workbook, config):
    path = Path(config)
    original = path.read_bytes()
    root = ET.fromstring(original)
    rules, codes = alias_rules(root)
    existing = []
    for v in root.findall('./venues/venue'):
        dest = (v.get('code', ''), '' if v.get('code') else v.get('place', ''))
        names = {v.get('name', ''), v.get('label', ''), v.get('place', '')} - {''}
        existing.extend((re.compile(re.escape(name), re.I), dest) for name in names)
        existing.extend((re.compile(p.text.strip(), re.I), dest) for p in v.findall('pattern'))
    additions = []
    book = load_workbook(workbook, read_only=True)
    try:
        if SHEET not in book:
            raise ValueError(f'В отчёте отсутствует лист «{SHEET}».')
        rows = book[SHEET].values
        if list(next(rows, ()))[:len(COLUMNS)] != COLUMNS:
            raise ValueError(f'Проверьте заголовок листа «{SHEET}».')
        for index, row in enumerate(rows, 2):
            text, _, raw, _, code, place = (str(v).strip() if v is not None else '' for v in row[:6])
            if not (code or place):
                continue
            if len(text) < 3 or text.casefold() not in raw.casefold():
                raise ValueError(f'Строка {index}. Скопируйте название площадки из примера анонса.')
            if any(pattern.fullmatch(text) and dest != (code, place) for pattern, dest in existing):
                raise ValueError(f'Строка {index}. Написание «{text}» уже связано с другой площадкой.')
            new = text.casefold() not in rules
            add_rule(rules, text, code, place, codes)
            if new:
                dest = {'code': code} if code else {'place': place}
                additions.append(ET.Element('alias', text=text, **dest))
    finally:
        book.close()
    if not additions:
        return 0
    marker = b'</venues>'
    if original.count(marker) != 1:
        raise ValueError('Ожидался один раздел <venues>…</venues> в config.xml.')
    newline = b'\r\n' if b'\r\n' in original else b'\n'
    inserted = newline.join(b'  ' + ET.tostring(node, encoding='utf-8') for node in additions)
    data = original.replace(marker, inserted + newline + b'  ' + marker)
    alias_rules(ET.fromstring(data))
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    name = tmp.name
    try:
        with tmp:
            tmp.write(data)
        os.chmod(name, path.stat().st_mode)
        if path.read_bytes() != original:
            raise ValueError('Конфиг изменился во время проверки. Повторите команду.')
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)
    return len(additions)
