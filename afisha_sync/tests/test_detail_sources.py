"""Подробная карточка, виджет и частично загруженное расписание."""
import json
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from openpyxl import load_workbook
from test_reconciliation import afisha_sync, card, compare, TODAY, DAY, session, VENUE
from announcement_details import read_detail
import theatre_sources
import ticket_prices

TITLE = '5 декабря в ДК концерт «Оркестр»'
WIDGET = 'https://csy.ticketland.ru/iframe-direct-sale/abc_DEF-123/'
START = datetime(2026, 12, 5, 14)


def page(body):
    return '<main><article><h1>' + TITLE + '</h1>' + body + '</article></main>'


class DetailSourceTests(unittest.TestCase):
    def test_fill_only_missing_fields_after_confirming_date_and_title(self):
        full = page('<p>Начало в <b>14:00</b>.</p><p>Стоимость билета: <b>500 руб.</b></p>'
                    '<aside>Билеты: 2000 руб.</aside>')
        self.assertEqual(read_detail(full, TITLE, {DAY}, []), ('500 руб.', '14.00'))
        self.assertEqual(read_detail(full, TITLE + ' 2', {DAY}, []), ('', ''))
        self.assertEqual(read_detail(full, TITLE, {TODAY}, []), ('', ''))
        self.assertEqual(read_detail(full, TITLE, {DAY}, ['15.00']), ('', ''))
        ann = dict(id='123', title=TITLE, intro='Вход: 700 руб.', tags='концерт')
        with patch('announcement_details.fetch', return_value=full) as fetch:
            result = compare.run([], dict(ann=[ann], theatre=[]), [], [('ДК', 'code', '')], {},
                                 {'code': VENUE}, TODAY, announcement_detail=lambda a, d, t:
                                 afisha_sync.announcement_details.supplement(a, d, t, lambda _: None))
        self.assertEqual(fetch.call_count, 1)
        item, = result['new']
        self.assertEqual(item['row']['IP_PROP19'], '700 руб.')
        self.assertIn('14.00', item['row']['IP_PROP28'])

    def test_other_session_or_conditional_free_admission(self):
        self.assertEqual(read_detail(page('<p>6 декабря. Начало в 16:00.</p>'), TITLE, {DAY}, []), ('', ''))
        self.assertEqual(read_detail(page('<p>Детям бесплатно. Вход: 500 руб.</p>'), TITLE, {DAY}, []), ('', ''))
        self.assertEqual(read_detail(page('<p>Начало в 14:00 и 18:00. Вход: 500 руб.</p>'),
                                     TITLE, {DAY}, []), ('', ''))

    def test_ticket_widget_identity_availability_and_cache(self):
        event = {'@type': 'TheaterEvent', 'name': 'Тёща', 'url': WIDGET, 'startDate': '2026-12-05T14:00:00+03:00',
                 'offers': [{'@type': 'Offer', 'priceCurrency': 'RUB', 'availability': 'https://schema.org/InStock',
                             'price': value} for value in (500, 800)]}
        def document():
            return '<script type="application/ld+json">' + json.dumps(event) + '</script>'
        def direct():
            return ticket_prices.ticketland_widget(document(), WIDGET, (), START, {'теща'})
        self.assertEqual(direct().text, '500–800 руб.')
        record = session('14.00', '', ticketland=True, widget_url=WIDGET, original_title='Тёща')
        with patch.object(ticket_prices, 'urlopen', side_effect=OSError('offline')), \
             patch.object(ticket_prices, 'fetch', return_value=document()) as get:
            records = [record, record.copy()]
            ticket_prices.add_ticketland_prices(records, lambda _: None)
            self.assertEqual(get.call_count, 1)
            self.assertTrue(all(r['price'] == '500–800 руб.' for r in records))
        for offer in event['offers']:
            offer['availability'] = 'https://schema.org/SoldOut'
        self.assertTrue(direct().sold_out)
        event['startDate'] = '2026-12-05T15:00:00'
        self.assertIsNone(direct())
        self.assertEqual(ticket_prices.widget_url("show({url: '" + WIDGET + "'})"), WIDGET)
        self.assertFalse(ticket_prices.widget_url(WIDGET + '?redirect=1'))

    def test_month_failure_reaches_workbook_and_preserves_good_month(self):
        endpoint = 'https://chuvdram.ru'
        index = '<main><a href="/dec">декабрь</a><a href="/jan">январь</a></main>'
        dec = ('<main><div class="e-parent"><span class="elementor-heading-title">декабрь</span>'
               '<b class="elementor-heading-title">5</b><i class="elementor-heading-title">14:00</i></div>'
               '<div class="e-parent"><h2 class="elementor-heading-title">Комедия</h2>Купить билет</div></main>')
        def fetch(url, **kwargs):
            if url.endswith('/jan'):
                raise OSError('offline')
            return dec if url.endswith('/dec') else index
        with TemporaryDirectory() as temp:
            path = Path(temp)
            (path/'site.csv').write_text(';'.join(card()) + '\n', encoding='utf-8')
            cfg = path/'config.xml'
            cfg.write_text(f'<config><export>site.csv</export><output>.</output><sources>'
                           f'<source type="chuvdram" url="{endpoint}" name="Театр" place="Театр"/>'
                           '</sources></config>', encoding='utf-8')
            with patch.object(theatre_sources, 'fetch', fetch), patch.object(afisha_sync.sys, 'argv', ['sync', str(cfg)]), \
                 patch.object(afisha_sync, 'log'), patch.object(afisha_sync.dt, 'date', wraps_date()):
                afisha_sync.main()
            folder, = path.glob('*_partial_01')
            book = load_workbook(folder/'afisha_sverka.xlsx', read_only=True)
            try:
                status = dict(book['Сводка'].values)['Театр']
                self.assertIn('событий 1', status)
                self.assertIn('январь (https://chuvdram.ru/jan)', status)
            finally:
                book.close()


def wraps_date():
    class FixedDate(type(DAY)):
        @classmethod
        def today(cls):
            return TODAY
    return FixedDate
