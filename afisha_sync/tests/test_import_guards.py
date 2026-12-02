"""Регрессии на примерах сверки 2 декабря."""
from io import StringIO
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from test_reconciliation import (
    DAY, TODAY, VENUE, SRC, afisha_sync, card, compare, reconcile, session, updates,
)


class ImportGuardTests(unittest.TestCase):
    def test_same_production_url_and_session_prefer_official_price(self):
        official = session('17.00', '550–1000 руб.')
        official.update(title='Супруги', url='https://chuvdram.ru/repertoire/suprugi/')
        fallback = dict(date=DAY, title='"Мӑшӑр тени" / "Супруги"', times='17:00',
                        place='Чувашский драматический театр', genre='Спектакль',
                        price='600-1000 руб.', url=official['url'])
        result = reconcile([], [official], dict(ann=[], theatre=[fallback]))
        item, = result['new']
        self.assertEqual(item['row']['IP_PROP19'], '550–1000 руб.')
        self.assertFalse(item['flags'])

    def test_shared_schedule_url_is_not_proof_of_identity(self):
        sessions = [session('14.00', '500 руб.', session_place='Зал (ул. Мира, 2)')]
        sessions[0]['url'] = 'https://example.org/afisha/'
        source = dict(official=True, events=sessions, code='', name='Театр', url=sessions[0]['url'],
                      place='', kind='Спектакль')
        other = dict(date=DAY, title='"Другой спектакль"', times='14:00', price='800 руб.',
                     genre='Спектакль', place='Зал (ул. Мира, 2)', url=source['url'])
        result = compare.run([], dict(ann=[], theatre=[other]), [source], [], {}, {}, TODAY)
        self.assertEqual(len(result['new']), 2)
        self.assertTrue(any('сверить события' in f for f in result['new'][1]['flags']))
        self.assertFalse(result['new'][0]['flags'])

    def test_sold_out_show_is_removed_from_mixed_announcement(self):
        cfg = afisha_sync.load_config(SRC / 'config.xml')
        source = dict(name='Чувашский драмтеатр', type='chuvdram', official=True, code='3xeDhHPJ',
                      place=VENUE, kind='Комедия', events=[session('14.00', '', sold_out=True)])
        for label in ('5 и 6 декабря', 'С 5 по 6 декабря'):
            with self.subTest(label=label):
                ann = dict(id='17', title=label + ' в Чувашском драмтеатре комедия «Тёща»',
                           intro='Показы в 14:00 и 18:00. 700 руб.', tags='театр')
                result = compare.run([], dict(ann=[ann], theatre=[]), [source], cfg['venues'],
                                     cfg['theatres'], cfg['vname'], TODAY)
                self.assertEqual(result['sold_out_rows'], [('2026-12-05', '14.00', VENUE, 'Тёща')])
                times = [n['row']['IP_PROP28'] for n in result['new']]
                self.assertIn('5 декабря 18.00', times)
                self.assertFalse(any(t.startswith('5 декабря 14.00') for t in times))
                self.assertTrue(any('6 декабря' in t and '14.00 и 18.00' in t for t in times))

    def test_price_ranges_and_conditional_free_entry(self):
        for dash in '-–—‑−':
            self.assertEqual(compare.price_of('Вход: 500' + dash + '800 ₽'), '500–800 руб.')
        self.assertEqual(compare.price_of('Вход свободный.'), 'Вход свободный')
        self.assertEqual(compare.price_of('До 7 лет бесплатно, взрослым 500 руб.'), '')
        self.assertEqual(compare.price_of('Вход от 1 200 руб.'), 'от 1 200 руб.')
        sessions = [session('14.00', '500 руб.'), session('18.00', '900 руб.'),
                    session('20.00', '1500 руб.', sold_out=True)]
        item, = reconcile([], sessions)['new']
        self.assertEqual(item['row']['IP_PROP19'], '500–900 руб.')
        sessions[1]['price'] = ''
        self.assertTrue(reconcile([], sessions)['new'][0]['flags'])

    def test_same_title_same_time_at_three_venues_has_stable_distinct_keys(self):
        sources = [dict(name=code, code=code, place=code, kind='Комедия', official=True,
                        events=[session('14.00', '500 руб.')]) for code in ('A', 'B', 'C')]
        def keys(items):
            result = compare.run([], None, items, [], {}, {}, TODAY)
            return {i['row']['IP_PROP17']: (i['row']['IE_CODE'], i['row']['IE_XML_ID']) for i in result['new']}
        result = keys(sources)
        self.assertEqual(result, keys(sources[::-1]))
        self.assertEqual(len({code for code, _ in result.values()}), 3)
        self.assertEqual(len({xml for _, xml in result.values()}), 3)

    def test_missing_export_fields_are_reported_together(self):
        header = [k for k in card() if k not in ('IE_XML_ID', 'IP_PROP19')]
        with self.assertRaisesRegex(ValueError, 'IE_XML_ID.*IP_PROP19'):
            afisha_sync.read_export(StringIO(';'.join(header) + '\n'))

    def test_weekend_refresh_preserves_manual_memberships_and_is_repeatable(self):
        row = dict(card(), IC_GROUP0='Культура', _flat_sections=['Культура', 'Must Visit'])
        notes, changed = updates(reconcile([row], [session('14.00', '500 руб.')]), [row])
        self.assertEqual(changed[0]['_import_sections'], ['Культура', 'Must Visit', 'Ближайшие выходные'])
        row['_flat_sections'] = changed[0]['_import_sections']
        self.assertFalse(updates(reconcile([row], [session('14.00', '500 руб.')]), [row])[1])

    def test_partial_run_leaves_previous_report_and_csv_together(self):
        with TemporaryDirectory() as temp:
            base = Path(temp)
            (base / 'input.csv').write_text(';'.join(card()) + '\n', encoding='utf-8')
            cfg = base / 'config.xml'
            cfg.write_text('<config><export>input.csv</export><output>.</output><sources>'
                           '<source type="afisha21" url="https://afisha21.ru/" name="Afisha21" months="1"/>'
                           '</sources></config>', encoding='utf-8')
            previous = base / ('sverka_' + afisha_sync.dt.date.today().isoformat())
            previous.mkdir()
            for name in ('afisha_sverka.xlsx', 'import_new_events.csv'):
                (previous / name).write_bytes(b'previous')
            with patch.object(afisha_sync.parsers, 'fetch', side_effect=OSError('offline')), \
                 patch.object(afisha_sync.sys, 'argv', ['afisha_sync.py', str(cfg)]), patch.object(afisha_sync, 'log'):
                afisha_sync.main()
            for name in ('afisha_sverka.xlsx', 'import_new_events.csv'):
                self.assertEqual((previous / name).read_bytes(), b'previous')
            partial, = base.glob('*_partial_*')
            self.assertTrue((partial / 'afisha_sverka.xlsx').is_file())
