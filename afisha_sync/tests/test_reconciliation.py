"""Проверки сверки и файлов импорта на фиксированных данных, без сети."""
import csv
import datetime as dt
from io import StringIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from openpyxl import load_workbook

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
import afisha_sync
import compare
import parsers
import report
from sections import event_sections


DAY = dt.date(2026, 12, 5)
TODAY = DAY - dt.timedelta(days=5)
VENUE = 'Чувашский драмтеатр (Красная пл., 7)'
OTHER = 'Другая сцена (ул. Театральная, 8)'
TITLE = 'Тёща'
URL = 'https://chuvdram.ru/repertoire/tyosha-hunyama/'


def card(eid='101', place=VENUE, time='14.00'):
    return dict(IE_ID=eid, IE_XML_ID='event-' + eid, IE_CODE='show-' + eid, IE_NAME='Комедия «Тёща»',
                IE_ACTIVE='Y', IP_PROP20='Нет', IE_ACTIVE_FROM='05.12.2026 ' + time.replace('.', ':') + ':00',
                IE_ACTIVE_TO='', IP_PROP17='', IP_PROP43='[HTML]' + place,
                IP_PROP28='5 декабря ' + time, IP_PROP19='500 руб.')


def session(time, price, **extra):
    return dict(title=TITLE, d=DAY, times=[time], price=price, kind='Комедия',
                url=URL, raw=TITLE, place='', **extra)


def reconcile(rows, sessions=(), secondary=None, holds=None):
    sources = [dict(name='Чувашский драмтеатр', type='chuvdram', official=True, code='',
                    place=VENUE, kind='Комедия', events=sessions)] if sessions else []
    return compare.run(rows, secondary, sources, [], {'Чувашский драматический театр': ('', VENUE)},
                       {}, TODAY, holds)


def updates(result, rows, force=None):
    return report.build_updates(result, {row['IE_ID']: row for row in rows}, {}, force or {})


class ReconciliationTests(unittest.TestCase):
    def test_bitrix_section_memberships(self):
        candidate = dict(sitename='Концерт «Воскресенье»', tags='для детей, Must Visit',
                         d1=DAY, d2=DAY, dates=[DAY])
        self.assertEqual(event_sections(candidate, 'Московская набережная', TODAY),
                         ['Концерты', 'Детям', 'Московская набережная', 'Must Visit', 'Ближайшие выходные'])
        friday, monday = DAY - dt.timedelta(days=1), DAY + dt.timedelta(days=2)
        candidate.update(sitename='Мастер-класс «Концерт»', tags='', dates=[friday, monday], d1=friday, d2=monday)
        self.assertEqual(event_sections(candidate, '', TODAY), ['Мастер-классы'])
        candidate.update(dates=[], hours='с 10.00 до 18.00 (кроме выходных)')
        self.assertEqual(event_sections(candidate, '', TODAY), ['Мастер-классы'])
        candidate['hours'] = ''
        self.assertIn('Ближайшие выходные', event_sections(candidate, '', DAY + dt.timedelta(days=1)))

    def test_sections_written_on_new_and_explicitly_unassigned_cards(self):
        result = reconcile([], [session('14.00', '500 руб.')])
        with TemporaryDirectory() as temp:
            report.write(result, [], list(card()), {}, {}, temp, [])
            with (Path(temp) / 'import_new_events.csv').open(encoding='utf-8') as stream:
                header, row = csv.reader(stream, delimiter=';')
            self.assertEqual([v for k, v in zip(header, row) if k == 'IC_GROUP0'], ['Культура', 'Ближайшие выходные'])
        for exported in ({}, {'IC_GROUP0': 'Must Visit'}, {'IC_GROUP0': ''}):
            row = dict(card(), **exported)
            result = reconcile([row], [session('14.00', '500 руб.')])
            _, changed = updates(result, [row])
            if exported.get('IC_GROUP0') == '':
                self.assertEqual(changed[0]['_import_sections'], ['Культура', 'Ближайшие выходные'])
            else:
                self.assertEqual(changed, [])

    def test_export_with_multiple_memberships(self):
        data = StringIO()
        writer = csv.writer(data, delimiter=';')
        writer.writerow([*card(), 'IC_GROUP0', 'IC_GROUP0'])
        for eid, groups in [('1', ['Культура', '']), ('1', ['', 'Детям']), ('2', ['', ''])]:
            writer.writerow([*card(eid).values(), *groups])
        data.seek(0)
        rows, _ = afisha_sync.read_export(data)
        self.assertEqual(len(rows), 2)
        self.assertTrue(rows[0]['IC_GROUP0'])
        self.assertEqual(rows[1]['IC_GROUP0'], '')

    def test_artist_titles_in_new_events(self):
        forms = {'Никита Осин': 'Никиты Осина', 'Стас Пьеха': 'Стаса Пьехи',
                 'Павел Дедищев': 'Павла Дедищева', 'Слава': 'Славы',
                 'Алина Савельева': 'Алины Савельевой', 'Анна Волконская': 'Анны Волконской',
                 'Андрей Лефевр': None, 'Willy William': None}
        cfg = afisha_sync.load_config(SRC / 'config.xml')
        for artist, form in forms.items():
            with self.subTest(artist=artist):
                ann = dict(id='123', title='5 декабря в ДК Ухсая ' + artist,
                           intro='Начало в 18:00. Вход: 800 руб.', tags='Концерт')
                result = compare.run([], dict(ann=[ann], theatre=[]), [], cfg['venues'], {}, cfg['vname'], TODAY)
                item, = result['new']
                self.assertEqual(item['row']['IE_XML_ID'], 'a21-123')
                if form:
                    self.assertEqual(item['row']['IE_NAME'], 'Выступление ' + form)
                    self.assertEqual(item['flags'], [])
                else:
                    self.assertIn(artist, item['row']['IE_NAME'])
                    self.assertTrue(item['flags'])
        for title in ('«Soprano Турецкого»', 'Концерт «Карандаш. Большой концерт с оркестром»'):
            self.assertEqual(compare.person_title(title, 'Концерт'), (title, None))

    def test_bitrix_venue_directory_matches_preview_and_import(self):
        import json
        import re
        cfg = afisha_sync.load_config(SRC / 'config.xml')
        preview = (SRC.parent / 'visitvolga-preview.html').read_text(encoding='utf-8')
        labels = json.loads(re.search(r'const venueNames = (\{.*?\});', preview, re.S)[1])
        self.assertEqual(cfg['vname'], labels)
        self.assertEqual(len(labels), 53)
        ann = [dict(id=str(i), title='5 декабря в ' + label + ' концерт «Пример»',
                    intro='18:00', tags='') for i, label in enumerate(labels.values())]
        res = compare.run([], dict(ann=ann, theatre=[]), [], cfg['venues'], cfg['theatres'], labels, TODAY)
        self.assertEqual([(n['row']['IP_PROP17'], n['row']['IP_PROP43'], n['row']['IE_NAME']) for n in res['new']],
                         [(code, '', 'Концерт «Пример»') for code in labels])
        for place, expected in [('гастробаре «Невинные шалости»', '6QHZTdDu'),
                                ('ДК Хузангая', 'Omd91lrjb'), ('ДК тракторостроителей', 'Omd91ljkl')]:
            ann = [dict(id='1', title='5 декабря в ' + place + ' концерт', intro='18:00', tags='')]
            res = compare.run([], dict(ann=ann, theatre=[]), [], cfg['venues'], {}, labels, TODAY)
            self.assertEqual(res['new'][0]['row']['IP_PROP17'], expected)

    def test_afisha21_venue_in_exhibition_and_film_titles(self):
        cfg = afisha_sync.load_config(SRC / 'config.xml')
        exhibition = 'Выставка «Красота чувашского узора»'
        film = 'Благотворительный кинопоказ фильма «Здесь был Юра»'
        museum = 'Музей краеведения и истории (ул. Винокурова, 42а)'
        cinema = 'Кинотеатр «Мир Луксор» (пр-т Ленина, 23)'
        for heading, title, venue in [
            ('С 26 ноября по 30 декабря в Музее краеведения и истории Новочебоксрска ' + exhibition, exhibition, museum),
            ('1 декабря в музее краеведения и истории Новочебоксарска ' + exhibition, exhibition, museum),
            ('1 декабря в Музее краеведения Новочебоксарска ' + exhibition, exhibition, museum),
            ("1 декабря " + film + " в кинозале 'Мир Луксор'", film, cinema),
            ('1 декабря в кинотеатре «Мир-Луксор» ' + film, film, cinema),
            ('1 декабря в Мир-Луксор ' + film, film, cinema),
            ('1 декабря показ фильма «Мир Луксор»', 'Показ фильма «Мир Луксор»', ''),
            ('1 декабря выставка в музее краеведения и истории другого города',
             'Выставка в музее краеведения и истории другого города', ''),
        ]:
            with self.subTest(heading=heading):
                ann = dict(id='17', title=heading, intro='', tags='')
                result = compare.run([], dict(theatre=[], ann=[ann]), [], cfg['venues'], cfg['theatres'],
                                     cfg['vname'], TODAY)
                item, = result['new']
                self.assertEqual(item['row']['IE_NAME'], title)
                self.assertEqual(item['row']['IP_PROP43'], '[HTML]' + venue if venue else '')
                self.assertEqual(item['venue'], venue)
                self.assertEqual(any('площадка не распознана' in note for note in item['flags']), not venue)

    def test_failed_ticket_feed_preserves_800_rubles_on_repeat_import(self):
        from ticket_prices import add_ticketland_prices
        row = dict(card(), IP_PROP19='800 руб.')
        show = session('14.00', '', ticketland=True, original_title=TITLE, session_priced=True)
        with patch('ticket_prices.urlopen', side_effect=OSError('offline')) as fetch:
            add_ticketland_prices([show], lambda message: None)
        self.assertEqual(fetch.call_count, 2)
        result = reconcile([row], [show])
        self.assertFalse(result['new'])
        self.assertFalse(updates(result, [row])[1])
        self.assertEqual(row['IP_PROP19'], '800 руб.')

    def test_source_ranges_exclusions_and_known_xml(self):
        cfg = afisha_sync.load_config(SRC / 'config.xml')
        def run(intro, rows=()):
            ann = dict(id='42', title='В ТРЦ «Каскад» выставка «Кошки»', intro=intro, tags='')
            return compare.run(rows, dict(theatre=[], ann=[ann]), [], cfg['venues'], {}, {}, TODAY)
        item, = run('С 24 по 30 декабря, 3 и 4 января.')['new']
        self.assertEqual(item['row']['IE_ACTIVE_TO'], '04.01.2027')
        self.assertIn('3 и 4 января', item['row']['IP_PROP28'])
        item, = run('С 1 по 13 декабря. С 11:00 до 20:00 (кроме вторника).')['new']
        self.assertIn('кроме вторника', item['row']['IP_PROP28'])
        self.assertEqual(item['row']['IE_ACTIVE_TO'], '13.12.2026 20:00:00')
        old = dict(card(), IE_XML_ID='a21-42', IE_ACTIVE_FROM='01.01.2020')
        self.assertFalse(run('С 1 по 13 декабря.', [old])['new'])

    def test_generic_adjective_does_not_match_museum_to_standup(self):
        self.assertLess(compare.sim('Стендап на чувашском', 'Музей чувашской вышивки. 3D-тур'), 0.9)

    def test_text_venues_only_update_the_matching_card(self):
        rows = [card('100', OTHER), card('101', '<b>Чувашский драмтеатр</b> (Красная пл.,&nbsp;7)')]
        source = [session('16.00', '800 руб.')]
        _, exported = updates(reconcile(rows, source), rows)
        self.assertEqual([(r['IE_ID'], r['IP_PROP19'], r['IP_PROP28']) for r in exported],
                         [('101', '800 руб.', '5 декабря 16.00')])
        notes, exported = updates(reconcile(rows[:1], source), rows[:1])
        self.assertFalse(exported)
        self.assertEqual(notes[0][3:6], ['Площадка', OTHER, VENUE])

    def test_ambiguous_match_does_not_write_to_either_card(self):
        rows = [card('101'), card('102')]
        notes, exported = updates(reconcile(rows, [session('16.00', '800 руб.')]), rows)
        self.assertFalse(exported)
        self.assertEqual({(r[0], r[3]) for r in notes}, {(101, 'Сопоставление'), (102, 'Сопоставление')})

    def test_matched_session_extra_session_and_sold_out_session(self):
        sessions = [session('14.00', '600 руб.', session_priced=True),
                    session('18.00', '900 руб.', session_priced=True),
                    session('20.00', '', session_priced=True, sold_out=True)]
        rows = [card()]
        result = reconcile(rows, sessions)
        _, changed = updates(result, rows)
        self.assertEqual([(r['IE_ID'], r['IP_PROP19']) for r in changed], [('101', '600 руб.')])
        self.assertEqual(result['sold_out'], 1)
        self.assertEqual(len(result['new']), 1)
        item = result['new'][0]['row']
        self.assertEqual((item['IP_PROP28'], item['IP_PROP19']), ('5 декабря 18.00', '900 руб.'))
        self.assertNotEqual(item['IE_XML_ID'], rows[0]['IE_XML_ID'])
        imported = [*changed, dict(item, IE_ID='102')]
        again = reconcile(imported, sessions)
        self.assertFalse(again['new'])
        self.assertFalse(updates(again, imported)[1])
        self.assertFalse(again['missing'])

    def test_partial_card_keeps_unverified_price_and_does_not_duplicate_session(self):
        mixed = dict(card(), IP_PROP28='5 декабря 14.00 и 16.00')
        result = reconcile([mixed], [session('14.00', '600 руб.', session_priced=True),
                                     session('18.00', '900 руб.', session_priced=True)])
        notes, exported = updates(result, [mixed])
        self.assertFalse(exported)
        self.assertEqual(notes[0][3], 'Проверка цены')
        self.assertEqual([n['row']['IP_PROP28'] for n in result['new']], ['5 декабря 18.00'])

    def test_hold_applies_to_secondary_source_without_hiding_other_sessions(self):
        holds = afisha_sync.load_config(SRC / 'config.xml')['ticket_holds']
        def listing(time, place='Чувашский драматический театр', day=DAY):
            return dict(date=day, title='«Тёща»', times=time, place=place, genre='Комедия',
                        price='700 руб.', url='https://afisha21.ru/show')
        secondary = dict(ann=[], theatre=[listing('14:00'), listing('18:00'), listing('14:00', OTHER),
                                          listing('14:00', day=DAY + dt.timedelta(days=1))])
        result = reconcile([], secondary=secondary, holds=holds)
        self.assertEqual(result['ticket_holds'], 1)
        self.assertEqual({(n['venue'], n['row']['IP_PROP28']) for n in result['new']}, {
            (VENUE, '5 декабря 18.00'), (OTHER, '5 декабря 14.00'), (VENUE, '6 декабря 14.00')})
        confirmed = session('14.00', '800 руб.', price_url='https://example.org/seat', session_priced=True)
        released = reconcile([], [confirmed], holds=holds)
        self.assertEqual(released['ticket_holds'], 0)
        self.assertEqual(released['new'][0]['row']['IP_PROP19'], '800 руб.')

    def test_hold_only_removes_its_time_and_day_from_an_announcement(self):
        cfg = afisha_sync.load_config(SRC / 'config.xml')
        for dates, remaining in [('5 и 6 декабря', '6 декабря 14.00 и 18.00'),
                                 ('С 5 по 7 декабря', 'с 6 декабря по 7 декабря 14.00 и 18.00')]:
            with self.subTest(dates=dates):
                ann = dict(id='17', title=dates + ' в Чувашском драмтеатре комедия «Тёща»',
                           intro='Показы в 14:00 и 18:00. 700 руб.', tags='театр')
                result = compare.run([], dict(theatre=[], ann=[ann]), [], cfg['venues'], cfg['theatres'],
                                     cfg['vname'], TODAY, cfg['ticket_holds'])
                self.assertEqual(result['ticket_holds'], 1)
                self.assertEqual({n['row']['IP_PROP28'] for n in result['new']}, {'5 декабря 18.00', remaining})
                self.assertEqual(len({n['row']['IE_XML_ID'] for n in result['new']}), 2)

    def test_manual_override_stops_after_import(self):
        row = card()
        force = {'101': ({'IP_PROP19': '600 руб.', 'IE_NAME': row['IE_NAME']}, 'проверено')}
        notes, changed = updates({'changes': []}, [row], force)
        self.assertEqual([note[3] for note in notes], ['Цена'])
        self.assertEqual([r['IP_PROP19'] for r in changed], ['600 руб.'])
        self.assertEqual(updates({'changes': []}, changed, force), ([], []))
        result = reconcile(changed, [session('14.00', '750 руб.')])
        self.assertFalse(updates(result, changed, force)[1])

    def test_only_new_events_without_review_reasons_are_exported(self):
        result = reconcile([])
        result['new'] = [
            dict(row=card(eid), flags=flags, sections=['Культура'], tags='театр', venue=VENUE, src='', url='', raw='')
            for eid, flags in [('101', []), ('102', ['проверить склонение']), ('103', [])]
        ]
        with TemporaryDirectory() as temp:
            summary = report.write(result, [], list(card()), {}, {}, temp, [])
            self.assertEqual((summary['new'], summary['new_for_review']), (2, 1))
            book = load_workbook(summary['xlsx'])
            try:
                rows = list(book['Новые'].iter_rows(min_row=2))
                self.assertEqual([r[10].value for r in rows], ['event-101', 'event-102', 'event-103'])
                self.assertEqual([bool(r[0].fill.patternType) for r in rows], [False, True, False])
                self.assertEqual(rows[1][8].value, 'проверить склонение')
            finally:
                book.close()
            with (Path(temp) / 'import_new_events.csv').open(encoding='utf-8', newline='') as data:
                self.assertEqual([r['IE_XML_ID'] for r in csv.DictReader(data, delimiter=';')],
                                 ['event-101', 'event-103'])

    def test_afisha21_outage_in_xlsx_and_csv(self):
        # Две страницы анонсов и одна театральная страница при months=1.
        announcement = ("<div class='newsoneline' data-tags='театр'><a class='titlehref' href='/go/9'>"
                        "5 декабря в ДК концерт Оркестр</a><div class='intros'>18:00</div></div>")
        for pages, status, count in [
            ([OSError('offline')] * 3, 'источник недоступен', 0),
            ([announcement, OSError('offline'), ''], 'загружен частично', 1),
        ]:
            with self.subTest(status=status), TemporaryDirectory() as temp:
                base = Path(temp)
                (base / 'input.csv').write_text(';'.join(card()) + '\n', encoding='utf-8')
                cfg = base / 'config.xml'
                cfg.write_text('<config><export>input.csv</export><output>.</output><sources>'
                               '<source type="afisha21" url="https://afisha21.ru/" name="Afisha21" months="1"/>'
                               '</sources></config>', encoding='utf-8')
                class RunDate(dt.date):
                    @classmethod
                    def today(cls):
                        return TODAY
                with patch('announcement_details.fetch', side_effect=OSError('offline')), \
                     patch.object(parsers, 'fetch', side_effect=pages), patch.object(dt, 'date', RunDate), \
                     patch.object(sys, 'argv', ['afisha_sync.py', str(cfg)]), patch.object(afisha_sync, 'log'):
                    afisha_sync.main()
                folder = base / ('sverka_' + TODAY.isoformat() + '_partial_01')
                book = load_workbook(folder / 'afisha_sverka.xlsx', read_only=True)
                try:
                    summary = dict(book['Сводка'].values)['Afisha21']
                    self.assertIn(status, summary)
                    self.assertIn(f'{sum(isinstance(p, OSError) for p in pages)} из 3', summary)
                    self.assertIn('https://afisha21.ru/go/', summary)
                    self.assertEqual(len(list(book['Новые'].values)) - 1, count)
                finally:
                    book.close()
                with (folder / 'import_new_events.csv').open(encoding='utf-8', newline='') as data:
                    reader = csv.DictReader(data, delimiter=';')
                    self.assertEqual(reader.fieldnames, list(card()) + ['IC_GROUP0'])
                    self.assertEqual(list(reader), [])


if __name__ == '__main__':
    unittest.main()
