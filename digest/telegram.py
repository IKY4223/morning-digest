import hashlib
import json
import re
from pathlib import Path
from uuid import uuid4

import requests


def send(messages, token, chat_id, *, confirmed=0, on_confirm=None):
    url = f'https://api.telegram.org/bot{token}/sendMessage'
    for index, text in enumerate(messages[confirmed:], confirmed + 1):
        try:
            response = requests.post(url, timeout=20, allow_redirects=False, json={
                'chat_id': chat_id, 'text': text, 'parse_mode': 'HTML'})
            response.raise_for_status()
            ok = response.json().get('ok') is True
        except (requests.RequestException, ValueError, AttributeError):
            ok = False
        if not ok:
            raise RuntimeError(f'Telegram не подтвердил отправку части {index} из {len(messages)}')
        if on_confirm:
            on_confirm(index)


def checksum(state):
    data = json.dumps(state, sort_keys=True).encode()
    return hashlib.sha256(data).hexdigest()


def deliver(parts, token, chat_id, *, delivery_id=None):
    directory = Path('out')
    directory.mkdir(exist_ok=True)
    if delivery_id is None:
        delivery_id = uuid4().hex
        state = dict(chat_id=chat_id, parts=parts, confirmed=0)
    else:
        if not delivery_id:
            ids = sorted(p.stem[9:] for p in directory.glob('delivery_*.json'))
            if not ids:
                raise ValueError('В out/ нет отправок для продолжения')
            if len(ids) > 1:
                raise ValueError('Укажите --resume ID. Доступны ' + ', '.join(ids))
            delivery_id = ids[0]
        if not re.fullmatch('[0-9a-f]{32}', delivery_id):
            raise ValueError('Неверный ID отправки')
        state = read_delivery(directory / f'delivery_{delivery_id}.json', chat_id)

    path = directory / f'delivery_{delivery_id}.json'

    def save(count):
        state['confirmed'] = count
        temp = path.with_suffix('.tmp')
        data = dict(state, checksum=checksum(state))
        temp.write_text(json.dumps(data, ensure_ascii=False), encoding='utf8')
        temp.replace(path)

    save(state['confirmed'])
    try:
        send(state['parts'], token, chat_id, confirmed=state['confirmed'], on_confirm=save)
    except (RuntimeError, OSError) as exc:
        raise RuntimeError(f'{exc}. Проверьте чат перед повтором, возможен дубль. '
                           f'Для продолжения: python -m digest --resume {delivery_id}') from None
    path.unlink()


def read_delivery(path, chat_id):
    try:
        state = json.loads(path.read_text(encoding='utf8'))
        if not isinstance(state, dict) or state.pop('checksum') != checksum(state):
            raise ValueError
        parts = state['parts']
        count = state['confirmed']
        if (not isinstance(parts, list) or not parts or not all(isinstance(p, str) and p for p in parts)
                or type(count) is not int or not 0 <= count <= len(parts)):
            raise ValueError
        recipient = state['chat_id']
    except (KeyError, ValueError, RecursionError):
        raise ValueError(f'{path}: повреждены данные отправки') from None
    if recipient != chat_id:
        raise ValueError('Другой получатель Telegram. Проверьте TELEGRAM_CHAT_ID')
    return state
