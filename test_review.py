import json
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest
import requests

from digest.advisor import advise
from digest.loader import load
from digest.metrics import compute
from digest.render import render
from digest.rules import analyze


def report_for(orders, stock=300, lead=5, revenue=1000, ads=0):
    history = {}
    for i, count in enumerate(orders):
        amount = revenue[i] if isinstance(revenue, list) else revenue
        history[f'2026-12-{i + 1:02}'] = dict(orders=count, stock=stock,
                                              revenue=Decimal(amount), ad_spend=Decimal(ads))
    report = compute([dict(sku='A', name='Товар', history=history,
                           margin_pct=Decimal(35), lead_time_days=lead)])
    report['cards'] = analyze(report)
    advise(report['cards'], offline=True)
    return report


@pytest.mark.parametrize('single', [True, False])
def test_gap(tmp_path, single):
    for name in ('sales.csv', 'products.csv'):
        header, *rows = Path('data', name).read_text(encoding='utf8').splitlines()
        keep = [r for r in rows if not r.startswith('2026-12-24,')
                and (not single or 'LAMP-01' in r)]
        (tmp_path / name).write_text('\n'.join([header, *keep]), encoding='utf8')
    with pytest.raises(ValueError, match='2026-12-24'):
        load(tmp_path / 'sales.csv', tmp_path / 'products.csv')


@pytest.mark.parametrize('stock', [14, 15, 16])
def test_stock_boundary(stock):
    cards = report_for([1, 2, 2], stock, 9)['cards']
    assert [c['urgent'] for c in cards] == ([True] if stock == 14 else [])


@pytest.mark.parametrize('last,expected', [(12, []), (11, [False]), (10, [False])])
def test_exact_drop(last, expected):
    cards = report_for([16] * 6 + [14, last])['cards']
    assert [c['urgent'] for c in cards] == expected


@pytest.mark.parametrize('last,urgent', [(6, False), (5, True), (4, True)])
def test_urgent_drop(last, urgent):
    assert report_for([10, last])['cards'][0]['urgent'] is urgent


def test_risk_round_once():
    card = report_for([1, 1, 2], 3, 9, [550, 550, 1100])['cards'][0]
    assert card['risk'] == 5000


@pytest.mark.parametrize('bad,key', [
    ('stock_day = 7', 'stock_days'), ('stock_days = "7"', 'stock_days'),
    ('stock_days = -1', 'stock_days'), ('stock_days = true', 'stock_days'),
    ('stock_days = nan', 'stock_days'), ('drop_pct = 60', 'urgent_drop_pct'),
    ('ad_pct = 101', 'ad_pct'), ('ad_pct = 1e9999999999999999999', 'ad_pct'),
])
def test_invalid_config(bad, key, tmp_path, monkeypatch):
    lines = Path('config.toml').read_text().splitlines()
    lines[3 if 'drop' in bad else 1 if 'ad_pct' in bad else 0] = bad
    monkeypatch.chdir(tmp_path)
    Path('config.toml').write_text('\n'.join(lines))
    with pytest.raises(ValueError, match=f'config.toml.*{key}'):
        report_for([10, 5])


def test_decimal_config(tmp_path, monkeypatch):
    cfg = Path('config.toml').read_text().replace('ad_pct = 15', 'ad_pct = 15.2')
    monkeypatch.chdir(tmp_path)
    Path('config.toml').write_text(cfg)
    assert not report_for([10], ads=152)['cards']
    assert report_for([10], ads='152.01')['cards']


@pytest.mark.parametrize('mode', ['offline', 'timeout', 'model'])
def test_urgent_first(mode):
    cards = report_for([10], 60, 4, 0, 800)['cards']
    with patch('requests.post') as post:
        if mode == 'timeout':
            post.side_effect = requests.Timeout()
        else:
            raw = '[{"sku":"A","action_id":"check"}]'
            post.return_value.json.return_value = {'choices': [{'message': {'content': raw}}]}
        advise(cards, offline=mode == 'offline')
    assert cards[0]['action_id'] == 'stop'
    assert not cards[0]['ai']


def test_urgent_stock_first():
    card = report_for([10], 20, 5, 1000, 200)['cards'][0]
    assert card['actions'] == ['order', 'check']
    assert len(card['signals']) == 2


def test_equal_priority():
    card = report_for([10, 5], 10, 5, 1000, 400)['cards'][0]
    assert card['actions'] == ['order', 'check', 'stop', 'bid', 'inspect']


def test_empty_stock_with_ads():
    card = report_for([10], 0, 5, 1000, 1)['cards'][0]
    assert card['action_id'] == 'stop'
    assert '1 ₽' in ' '.join(card['signals'])
    assert 'показ' in card['note']
    assert report_for([0], 0, 5, 0, 0)['cards'][0]['action_id'] == 'check'
    note = report_for([0], 0, 5, 0, 1)['cards'][0]['note']
    assert 'списаний' in note and 'показ' in note


@pytest.mark.parametrize('ads,urgent', [('349.99', False), ('350', False), ('350.01', True)])
def test_kopecks(ads, urgent):
    report = report_for([10], ads=ads)
    assert report['cards'][0]['urgent'] is urgent
    text = render(report)[0]
    assert f'{ads.replace(".", ",")} ₽' in text
    if urgent:
        assert 'минус 0,01 ₽' in text
        assert 'выше маржи' in text


@pytest.mark.parametrize('header,delay', [
    ('86400', 60), ('1e100', 60), ('inf', None), ('nan', None), ('', None),
    ('-30', None), ('Thu, 01 Jan 1970 00:00:45 GMT', 45),
])
def test_retry_after(header, delay):
    cards = report_for([10], stock=1)['cards']
    response = requests.Response()
    response.status_code = 429
    response.headers['Retry-After'] = header
    with patch('requests.post', return_value=response) as post, patch('time.sleep') as sleep, \
            patch('time.time', return_value=0):
        assert advise(cards)['status'] == 'rate_limited'
        assert not cards[0]['ai']
        post.assert_called_once()
        if delay is None:
            sleep.assert_not_called()
        else:
            sleep.assert_called_once_with(delay)


@pytest.mark.parametrize('bad', [
    '{"sku":"A","action_id":"order","action_id":"check"}',
    '{"sku":"A","sku":"A","action_id":"check"}',
])
def test_repeated_keys(bad):
    card = report_for([10], stock=1)['cards'][0]
    other = dict(card, sku='B')
    raw = '[' + bad + ',{"sku":"B","action_id":"check"}]'
    with patch('requests.post') as post:
        post.return_value.json.return_value = {'choices': [{'message': {'content': raw}}]}
        audit = advise([card, other])
    assert audit['rejected'] == {'A': 'duplicate_fields'}
    assert card['action_id'] == 'order' and not card['ai']
    assert other['ai'] and other['action_id'] == 'check'


def test_long_name():
    report = report_for([10], stock=1)
    card = report['cards'][0]
    card['name'] = '<&' * 1000
    card['sku'] = 'SKU&1'
    parts = render(report)
    assert all(len(part) <= 4096 for part in parts)
    text = '\n'.join(parts)
    assert '…</b> SKU&amp;1' in text and 'Закажите поставку' in text
    assert '&lt;&amp;' in text
    assert card['name'] == '<&' * 1000


def test_impossible_sku():
    report = report_for([10], stock=1)
    report['cards'][0]['sku'] = 'BIG-' + '1' * 4100
    with pytest.raises(ValueError, match='BIG-'):
        render(report)
