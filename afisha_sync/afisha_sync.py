"""Сверка афиши сайта с сайтами-источниками.

Запуск:  python afisha_sync.py [config.xml]
Все настройки (ссылки на сайты с афишей, путь к выгрузке, площадки, ручные решения) — в config.xml.
"""
import csv, os, re, sys, datetime as dt
import xml.etree.ElementTree as ET
import argparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import parsers, compare, report, venue_review, announcement_details
from theatre_sources import THEATRE_PARSERS

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')


def log(msg):
    print(msg, flush=True)


def load_config(path):
    root = ET.parse(path).getroot()
    base = os.path.dirname(os.path.abspath(path))
    rel = lambda p: os.path.normpath(os.path.join(base, p.strip()))
    cfg = dict(export=rel(root.findtext('export')), output=rel(root.findtext('output') or 'sverka'),
               sources=[], venues=[], theatres={}, vname={}, venue_aliases={}, reject={}, force={}, ticket_holds={})
    cfg['same_events'] = {e.attrib['secondary']: e.attrib['primary'] for e in root.findall('./decisions/same_event')}
    ticket_venue = ''
    for s in root.iter('source'):
        url = (s.get('url') or '').strip()
        source_type = s.get('type') or parsers.detect_type(url)
        if source_type == 'chuvdram':
            ticket_venue = s.get('place') or s.get('venue', '')
        if not url or s.get('enabled', 'true').lower() == 'false': continue
        cfg['sources'].append(dict(url=url, type=source_type, months=int(s.get('months', 4)),
                                   name=s.get('name') or url, code=s.get('venue', ''), place=s.get('place', ''),
                                   official=s.get('official', 'false').lower() == 'true', kind=s.get('kind', 'Спектакль')))
    for v in root.iter('venue'):
        code, place, name = v.get('code', ''), v.get('place', ''), v.get('name', '')
        if code and name:
            if code in cfg['vname']:
                raise ValueError(f'Повтор внешнего кода площадки: {code}')
            label = v.get('label', name)
            cfg['vname'][code] = label
            for alias in dict.fromkeys((label, label.partition(' (')[0], name, place)):
                if not alias:
                    continue
                cfg['venue_aliases'][compare.norm(alias)] = code
                cfg['theatres'][alias] = (code, '')
                cfg['venues'].append((re.escape(alias) + r'(?![\w-])', code, ''))
        elif name and place:
            cfg['venues'].append((re.escape(name) + r'(?![\w-])', '', place))
        for p in v.findall('pattern'):
            cfg['venues'].append((p.text.strip(), code, '' if code else place))
        for t in v.findall('theatre'):
            cfg['theatres'][t.text.strip()] = (code, '' if code else place)
    cfg['confirmed_venues'], _ = venue_review.alias_rules(root)
    for r in root.iter('reject'):
        cfg['reject'][(r.get('id'), r.get('field'))] = (r.text or '').strip()
    for f in root.iter('force'):
        cfg['force'][f.get('id')] = ({x.get('name'): (x.text or '').strip() for x in f.findall('field')}, f.get('reason', ''))
    for hold in root.findall('./decisions/hold_ticket_session'):
        start = dt.datetime.fromisoformat(hold.attrib['start'])
        key = (hold.attrib['url'].rstrip('/'), start.date(), f'{start.hour}.{start.minute:02d}')
        cfg['ticket_holds'][key] = (ticket_venue, hold.get('title', ''))
    return cfg


REQUIRED_FIELDS = ('IE_ID', 'IE_XML_ID', 'IE_NAME', 'IE_CODE', 'IE_ACTIVE', 'IE_ACTIVE_FROM',
                   'IE_ACTIVE_TO', 'IP_PROP17', 'IP_PROP19', 'IP_PROP28', 'IP_PROP43', 'IP_PROP20')


def read_export(stream):
    reader = csv.reader(stream, delimiter=';')
    header = next(reader, [])
    missing = [key for key in REQUIRED_FIELDS if key not in header]
    if missing:
        raise ValueError('В экспорте Битрикса отсутствуют обязательные колонки: ' + ', '.join(missing))
    groups = [i for i, key in enumerate(header) if key == 'IC_GROUP0']
    other = [i for i, key in enumerate(header) if key.startswith('IC_') and key != 'IC_GROUP0']
    rows = {}
    for record in reader:
        if not record:
            continue
        if len(record) != len(header):
            raise ValueError(f'Строка {reader.line_num}: число значений не совпадает с заголовком')
        row = dict(zip(header, record))
        eid = row['IE_ID']
        if not eid.isdecimal():
            raise ValueError(f'Строка {reader.line_num}: пустой или неверный IE_ID')
        first = rows.setdefault(eid, row)
        if groups:
            sections = first.setdefault('_flat_sections', [])
            for i in groups:
                name = record[i].strip()
                if name and name not in sections:
                    sections.append(name)
            if any(record[i].strip() for i in other):
                first['_incomplete_sections'] = True
    for row in rows.values():
        if groups:
            sections = row['_flat_sections']
            row['IC_GROUP0'] = next(iter(sections), '')
            if row.pop('_incomplete_sections', False):
                row.pop('_flat_sections')
                row['IC_GROUP0'] = row['IC_GROUP0'] or '(привязка по другим полям)'
    return list(rows.values()), header


def main():
    cli = argparse.ArgumentParser(description='Сверка афиши VisitVolga')
    cli.add_argument('config', nargs='?', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'config.xml'))
    cli.add_argument('--venues', metavar='ОТЧЁТ.xlsx', help='сохранить подтверждённые площадки в конфиг')
    args = cli.parse_args()
    cfg_path = args.config
    if args.venues:
        try:
            count = venue_review.apply_review(args.venues, cfg_path)
        except (ValueError, OSError) as exc:
            cli.error(str(exc))
        log(f'Добавлено вариантов написания: {count}. Конфиг: {cfg_path}')
        return
    cfg = load_config(cfg_path)
    today = dt.date.today()
    log(f'Конфиг: {cfg_path}\nВыгрузка сайта: {cfg["export"]}')
    with open(cfg['export'], encoding='utf-8-sig', newline='') as f:
        rows, header = read_export(f)

    a21, generic, sources_log = None, [], []
    incomplete = False
    for s in cfg['sources']:
        log(f'\n[{s["type"]}] {s["url"]}')
        try:
            if s['type'] == 'afisha21':
                a21 = parsers.parse_afisha21(s['url'], s['months'], today, log)
                info = f"анонсов {len(a21['ann'])}, театральных показов {len(a21['theatre'])}"
                if not a21['ann'] and not a21['theatre']:
                    incomplete = True
                failures = a21.get('failed_pages', [])
                if failures:
                    incomplete = True
                    total = a21['page_count']
                    status = 'источник недоступен' if len(failures) == total else 'загружен частично'
                    info = f"{status}. Ошибок загрузки {len(failures)} из {total}. {info}. " + ' | '.join(failures)
            else:
                fn = (parsers.parse_rusdram if s['type'] == 'rusdram21'
                      else THEATRE_PARSERS.get(s['type'], parsers.parse_jsonld))
                failed_months = []
                if s['type'] == 'chuvdram':
                    ev = fn(s['url'], today, log, failed_months=failed_months)
                else:
                    ev = fn(s['url'], today, log)
                if not ev:
                    incomplete = True
                    info = ('событий не найдено — вероятно, афиша подгружается скриптом/виджетом (например, Radario) '
                            'или для этого сайта нужен отдельный парсер')
                    log('  ! ' + info)
                else:
                    generic.append(dict(s, events=ev))
                    last = max(e['d'] for e in ev)
                    info = f"событий {len(ev)}, до {last.strftime('%d.%m.%Y')}" + (' (официальный — приоритет для совпавших показов)' if s['official'] else '')
                    priced_sessions = [e for e in ev if e.get('session_priced') and not e.get('sold_out')]
                    if priced_sessions:
                        if any('фид Ticketland недоступен' in e.get('price_issue', '') for e in priced_sessions):
                            incomplete = True
                            info += '; фид Ticketland недоступен после повторной загрузки'
                        confirmed = sum(bool(e['price']) for e in priced_sessions)
                        info += f'; цены получены для {confirmed} из {len(priced_sessions)} сеансов'
                if failed_months:
                    incomplete = True
                    info += '. Не загружены месяцы: ' + ' | '.join(failed_months)
        except Exception as e:
            incomplete = True
            info = f'ошибка: {e}'
            log('  ! ' + info)
        sources_log.append((s['name'], info))

    log('\nСверка...')
    res = compare.run(rows, a21, generic, cfg['venues'], cfg['theatres'], cfg['vname'], today, cfg['ticket_holds'], cfg['same_events'], cfg['venue_aliases'], cfg['confirmed_venues'],
                      lambda ann, days, times: announcement_details.supplement(ann, days, times, log))
    out_dir, summary = report.publish(res, rows, header, cfg['reject'], cfg['force'], cfg['output'], today, sources_log, incomplete)
    if incomplete:
        log('Часть источников недоступна. Подробности на листе «Сводка».')
    log(f"\nГотово: {out_dir}\n"
        f"  совпадают без изменений: {summary['same']}\n"
        f"  обновить сейчас:         {summary['updates_now']}  (import_updates_now.csv)\n"
        f"  обновить после fix:      {summary['updates_fix']}  (import_updates_after_fix.csv)\n"
        f"  новые к импорту:           {summary['new']}  (import_new_events.csv)\n"
        f"  новые на проверке:       {summary['new_for_review']}  (лист «Новые» в XLSX)\n"
        f"  сеансов без билетов:     {summary['sold_out']}\n"
        f"  отложено до продажи:     {summary['ticket_holds']}\n"
        f"  нет в источниках:        {summary['missing']}\n"
        f"  отчёт:                   {summary['xlsx']}")


if __name__ == '__main__':
    main()
