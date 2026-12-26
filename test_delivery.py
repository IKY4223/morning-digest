import json
import os
from pathlib import Path
import shutil
from unittest.mock import patch

import pytest
import requests

from digest.__main__ import main


@pytest.fixture
def shop(tmp_path, monkeypatch):
    for directory in ('data', 'prompts'):
        shutil.copytree(directory, tmp_path / directory)
    shutil.copy('config.toml', tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', 'bot-SECRET')
    monkeypatch.setenv('TELEGRAM_CHAT_ID', '101')
    monkeypatch.setenv('LLM_API_KEY', 'model-SECRET')
    monkeypatch.setenv('LLM_BASE_URL', 'https://example.invalid')
    monkeypatch.setenv('LLM_MODEL', 'test')
    with patch('requests.post') as post:
        yield post


def run(*args):
    with patch('sys.argv', ['digest', *args]):
        main()


def ok(data=None):
    response = requests.Response()
    response.status_code = 200
    response._content = json.dumps(data or {'ok': True}).encode()
    return response


def interrupt(shop):
    path = Path('data/products.csv')
    name = '<&' * 1000
    path.write_text(path.read_text(encoding='utf8').replace('Настольная лампа', name), encoding='utf8')
    shop.side_effect = [ok(), requests.Timeout('bot-SECRET')]
    with pytest.raises(RuntimeError, match='части 2') as err:
        run('--no-llm')
    assert '--resume' in str(err.value)
    assert 'SECRET' not in str(err.value)
    for file in Path('out').glob('*'):
        assert 'SECRET' not in file.read_text(encoding='utf8')
    report = json.loads(next(Path('out').glob('report_*.json')).read_text(encoding='utf8'))
    assert report['cards'][0]['name'] == name
    return shop.call_args.kwargs['json']['text']


def test_resume(shop):
    second = interrupt(shop)
    first = shop.call_args_list[0].kwargs['json']['text']
    Path('data/sales.csv').write_text('broken')
    shop.reset_mock()
    shop.side_effect = None
    shop.return_value = ok()
    run('--resume')
    messages = [c.kwargs['json']['text'] for c in shop.call_args_list]
    assert messages[0] == second and first not in messages
    assert all(len(m) <= 4096 for m in messages)
    assert 'В норме — 4' in messages[-1]
    with pytest.raises(ValueError, match='нет отправок'):
        run('--resume')


def test_wrong_recipient(shop, monkeypatch):
    interrupt(shop)
    monkeypatch.setenv('TELEGRAM_CHAT_ID', '202')
    shop.reset_mock()
    with pytest.raises(ValueError, match='получател'):
        run('--resume')
    shop.assert_not_called()


def test_corrupt_delivery(shop):
    interrupt(shop)
    state = next(Path('out').glob('delivery_*.json'))
    data = json.loads(state.read_text(encoding='utf8'))
    data['parts'][0] = 'changed'
    state.write_text(json.dumps(data), encoding='utf8')
    shop.reset_mock()
    with pytest.raises(ValueError, match='поврежд'):
        run('--resume')
    shop.assert_not_called()


def test_no_dry_resume(shop):
    with pytest.raises(SystemExit):
        run('--resume', '--dry-run')
    shop.assert_not_called()


@pytest.mark.parametrize('mode,status', [('timeout', 'request_failed'), ('valid', 'partial')])
def test_cli_online_mock(shop, mode, status):
    raw = '[{"sku":"LAMP-01","action_id":"check"}]'
    answer = ok({'choices': [{'message': {'content': raw}}]})
    shop.side_effect = [requests.Timeout(), requests.Timeout(), ok()] if mode == 'timeout' else [answer, ok()]
    run()
    report = json.loads(next(Path('out').glob('report_*.json')).read_text(encoding='utf8'))
    assert report['advisor']['status'] == status
    assert report['cards'][0]['ai'] is (mode == 'valid')
    assert shop.call_args.kwargs['json']['chat_id'] == os.environ['TELEGRAM_CHAT_ID']
    assert not list(Path('out').glob('delivery_*.json'))
    assert all('SECRET' not in p.read_text(encoding='utf8') for p in Path('out').glob('*'))


def test_oversize_sku_keeps_json(shop):
    sku = 'BIG-' + '1' * 4100
    for path in Path('data').glob('*.csv'):
        path.write_text(path.read_text(encoding='utf8').replace('LAMP-01', sku), encoding='utf8')
    with pytest.raises(ValueError, match='products.csv:2.*BIG-'):
        run('--dry-run', '--no-llm')
    report = json.loads(next(Path('out').glob('report_*.json')).read_text(encoding='utf8'))
    assert report['cards'][0]['sku'] == sku
    shop.assert_not_called()


def test_multiple_deliveries_require_id(shop):
    shop.side_effect = requests.Timeout()
    for _ in range(2):
        with pytest.raises(RuntimeError, match='--resume'):
            run('--no-llm')
    files = sorted(Path('out').glob('delivery_*.json'))
    assert len(files) == 2
    shop.reset_mock()
    with pytest.raises(ValueError, match='--resume ID'):
        run('--resume')
    shop.assert_not_called()
    shop.side_effect = None
    shop.return_value = ok()
    run('--resume', files[0].stem.removeprefix('delivery_'))
    assert not files[0].exists() and files[1].exists()
    shop.assert_called_once()
