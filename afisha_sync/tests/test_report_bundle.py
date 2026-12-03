"""Проверки готового комплекта, плана внешних кодов и решений редактора."""
import csv
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from openpyxl import load_workbook
from test_reconciliation import TODAY, afisha_sync, card, compare, reconcile, report
import venue_review
import xml_plan


class ReportBundleTests(unittest.TestCase):
    def test_plan_and_after_fix_share_keys(self):
        rows = [dict(card(eid), IE_XML_ID=xml) for eid, xml in [
            ('7', '7'), ('8', '7'), ('12', '8'), ('15', 'pair'), ('10', 'pair'), ('20', '')]]
        groups = xml_plan.build(rows, ['vv-8'])
        expected = {'7': '7', '8': 'vv-8-2', '10': 'pair', '15': '15', '20': '20'}
        self.assertEqual({m['id']: m['target'] for g in groups for m in g['members']}, expected)
        self.assertEqual(groups, xml_plan.build(reversed(rows), ['vv-8']))
        with TemporaryDirectory() as temp:
            force = {r['IE_ID']: ({'IP_PROP19': '800 руб.'}, 'решение') for r in rows}
            report.write(reconcile(rows), rows, list(card()), {}, force, temp, [])
            def keys(name):
                with (Path(temp) / name).open(encoding='utf-8') as stream:
                    return {r['IE_ID']: r['IE_XML_ID'] for r in csv.DictReader(stream, delimiter=';')}
            self.assertEqual(keys('import_updates_after_fix.csv'), dict(expected, **{'8': 'vv-8'}))
            self.assertEqual(keys('import_updates_now.csv'), {'12': '8'})
            self.assertTrue((Path(temp) / 'fix_xml_id.php').is_file())

    def test_complete_repeats_and_interrupted_write(self):
        with TemporaryDirectory() as temp:
            args = (reconcile([]), [], list(card()), {}, {}, temp, TODAY, [], False)
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda _: report.publish(*args), range(2)))
            self.assertEqual({d.name for d, _ in results},
                             {f'sverka_{TODAY}', f'sverka_{TODAY}_02'})
            root = Path(temp)
            before = {p: p.read_bytes() for p in root.glob('*/*')}
            write_csv = report.write_import_csv
            def fail_last(path, *args, **kwargs):
                if Path(path).name == 'import_new_events.csv':
                    raise OSError('закончилось место')
                return write_csv(path, *args, **kwargs)
            with patch.object(report, 'write_import_csv', fail_last), self.assertRaises(OSError):
                report.publish(*args)
            self.assertEqual({p: p.read_bytes() for p in root.glob('*/*')}, before)
            self.assertEqual(set(root.iterdir()), {d for d, _ in results})

    def test_confirm_venue_once_then_rerun_parser(self):
        ann = [dict(title=f'{day} декабря в ресторане «Московский» танцевальный вечер',
                    intro='Начало в 18:00. Вход: 900 руб.', id=str(day), tags='концерт') for day in (2, 10, 16)]
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            config = folder / 'config.xml'
            config.write_text('<config><!-- сохранить --><export>site.csv</export><venues>'
                              '<venue code="restaurant" name="Ресторан Московский"/>'
                              '</venues></config>', encoding='utf-8')
            def run():
                cfg = afisha_sync.load_config(config)
                return compare.run([], dict(ann=ann, theatre=[]), [], cfg['venues'], {}, cfg['vname'],
                                   TODAY, confirmed_venues=cfg['confirmed_venues'])
            result = run()
            report.write(result, [], list(card()), {}, {}, folder, [])
            path = folder / 'afisha_sverka.xlsx'
            book = load_workbook(path)
            ws = book[venue_review.SHEET]
            self.assertEqual((ws['A2'].value, ws['B2'].value, ws.max_row), ('ресторане «Московский»', 3, 2))
            ws['E2'] = 'restaurant'
            ws.append([ws['A2'].value, 1, ws['C2'].value, '', 'not-in-catalog', ''])
            book.save(path)
            before = config.read_bytes()
            with self.assertRaises(ValueError):
                venue_review.apply_review(path, config)
            self.assertEqual(config.read_bytes(), before)
            ws.delete_rows(3)
            book.save(path)
            book.close()
            self.assertEqual(venue_review.apply_review(path, config), 1)
            saved = config.read_bytes()
            self.assertEqual(venue_review.apply_review(path, config), 0)
            self.assertEqual(config.read_bytes(), saved)
            self.assertIn(b'<!--', saved)
            items = run()['new']
            self.assertEqual(len(items), 3)
            self.assertTrue(all(n['row']['IP_PROP17'] == 'restaurant' for n in items))
            self.assertFalse(venue_review.group_venues(items))
