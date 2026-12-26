import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import requests

from digest.loader import load
from digest.metrics import compute
from digest.rules import analyze
from digest.render import render
from digest.advisor import advise
from digest.telegram import send


class DigestTest(unittest.TestCase):
    def setUp(self):
        self.report = compute(load())
        self.cards = analyze(self.report)
        self.report['cards'] = self.cards

    @patch('time.sleep')
    @patch('requests.post')
    def test_rate_limit(self, post, sleep):
        response = requests.Response()
        response.status_code = 429
        response.headers['Retry-After'] = '37'
        post.return_value = response
        self.assertEqual(advise(self.cards)['status'], 'rate_limited')
        post.assert_called_once()
        sleep.assert_called_once_with(37)
        self.assertFalse(any(c['ai'] for c in self.cards))

    def test_reference(self):
        r = self.report
        self.assertEqual((r['revenue'], r['ads']), (101170, 13450))
        self.assertAlmostEqual(float(r['change']), -25.3, places=1)
        self.assertAlmostEqual(float(r['ratio']), 13.3, places=1)
        self.assertEqual([c['sku'] for c in self.cards],
                         'LAMP-01 PLAID-07 PAN-02 MUG-12 RUG-11 VASE-04 SHELF-06 TRAY-08'.split())
        self.assertEqual(sum(c['urgent'] for c in self.cards), 6)
        self.assertEqual([c['risk'] for c in self.cards if c['risk']], [82500, 17000, 31700])
        advise(self.cards, offline=True)
        text = render(r)[0]
        for token in ['7,4', '61,5%', '600 ₽', '23,7%', '2,2', '800 ₽', '100%', '31%', '6 дн']:
            self.assertIn(token, text)
        self.assertEqual(len(self.cards[4]['signals']), 1)

    def test_single_empty_day(self):
        products = load()
        for product in products:
            day, row = product['history'].popitem()
            row.update(orders=0, revenue=0, ad_spend=0, stock=1)
            product['history'] = {day: row}
        report = compute(products)
        report['cards'] = analyze(report)
        self.assertIsNone(report['ratio'])
        self.assertEqual(report['cards'], [])
        self.assertIn('Один день', render(report)[0])

    @patch('requests.post')
    def test_partial(self, post):
        raw = '[{"sku":"LAMP-01","action_id":"order"}]'
        post.return_value.json.return_value = {'choices': [{'message': {'content': raw}}]}
        audit = advise(self.cards)
        self.assertEqual(len(audit['rejected']), 7)
        self.assertEqual(sum(c['ai'] for c in self.cards), 1)

    def test_invalid(self):
        raw = Path('data/sales.csv').read_text()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'sales.csv'
            for wrong in [raw.replace('stock', 'x'), raw + raw.splitlines()[1],
                          raw.replace('310', '-1'), raw.replace('310', 'bad'),
                          raw.replace('LAMP', 'UNKNOWN'), raw.replace(raw.splitlines()[3], '')]:
                path.write_text(wrong)
                with self.assertRaisesRegex(ValueError, 'sales.csv'):
                    load(path)
            path.write_text(raw.replace('31500', '31 500'), encoding='utf8')
            self.assertEqual(compute(load(path))['revenue'], 101170)

    @patch('requests.post')
    def test_financial_claim(self, post):
        pan, vase = self.cards[2], self.cards[5]
        items = [dict(sku='PAN-02', action_id='stop', note='Расходы без выручки'),
                 dict(sku='VASE-04', action_id='stop')]
        post.return_value.json.return_value = {'choices': [{'message': {'content': json.dumps(items)}}]}
        audit = advise([pan, vase])
        self.assertEqual(audit['rejected'], {'PAN-02': 'fields'})
        self.assertFalse(pan['ai'])
        self.assertTrue(vase['ai'])
        self.assertNotIn('без выручки', pan['note'])
        self.assertNotEqual(pan['note'], vase['note'])
        self.assertNotIn('Расходы без выручки', render(dict(self.report, cards=[pan, vase]))[0])

    def test_format(self):
        advise(self.cards, offline=True)
        self.cards[0]['name'] = '<&'
        self.report['items'] = [dict(item, sku=f"{item['sku']}-{i:02}")
                                for i in range(10) for item in self.report['items']]
        self.report['cards'] = [dict(card, sku=f"{card['sku']}-{i:02}")
                                for card in self.cards for i in range(10)]
        parts = render(self.report)
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(len(s) <= 4096 for s in parts))
        self.assertIn('&lt;&amp;', parts[0])
        text = '\n'.join(parts)
        self.assertIn('В норме — 40', text)
        for card in self.report['cards']:
            self.assertEqual(text.count(card['sku']), 1)
        self.report['cards'] = []
        self.assertIn('в порядке', render(self.report)[0])

    @patch('requests.post')
    def test_model(self, post):
        card = self.cards[0]
        good = dict(sku=card['sku'], action_id='order')
        for items in [[good], [good, good], [dict(good, sku='X')], [dict(good, note='12')],
                      [dict(good, action_id='buy')], [dict(good, note='x'*161)], None]:
            answer = json.dumps(items) if items else 'oops'
            post.return_value.json.return_value = {'choices': [{'message': {'content': answer}}]}
            advise([card])
            self.assertEqual(card['ai'], items == [good])
        post.reset_mock()
        post.side_effect = requests.Timeout()
        advise([card])
        self.assertEqual(post.call_count, 2)
        self.assertFalse(card['ai'])

    @patch('requests.post', side_effect=requests.ConnectionError('botSECRET'))
    def test_secret(self, post):
        with self.assertRaises(RuntimeError) as err:
            send(['text'], 'SECRET', 'test')
        self.assertNotIn('SECRET', str(err.exception))
