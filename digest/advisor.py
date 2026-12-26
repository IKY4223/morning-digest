import json
import math
import os
import time
from email.utils import parsedate_to_datetime
from collections import Counter
from pathlib import Path

import requests

from .rules import ACTIONS, note_for


def wait_for_limit(response):
    value = response.headers.get('Retry-After', '')
    try:
        seconds = float(value)
    except ValueError:
        try:
            seconds = parsedate_to_datetime(value).timestamp() - time.time()
        except (ValueError, TypeError, OverflowError, OSError):
            return
    if math.isfinite(seconds) and seconds > 0:
        time.sleep(min(seconds, 60))


class AdviceObject(dict):
    """Keep duplicate keys visible until the per-SKU validation step."""

    def __init__(self, pairs):
        super().__init__(pairs)
        self.duplicate_fields = len(self) != len(pairs)


def advise(cards, offline=False, *, single_attempt=False):
    for card in cards:
        default = card['actions'][0]
        card.update(ai=False, action_id=default, note=note_for(card, default))
    if offline or not cards:
        return {'status': 'offline' if offline else 'empty'}

    payload = [dict(sku=c['sku'], name=c['name'], signals=c['signals'],
                    actions={a: ACTIONS[a] for a in c['actions']}) for c in cards]
    body = dict(model=os.getenv('LLM_MODEL'), temperature=0.1, messages=[
        dict(role='system', content=Path('prompts/system.md').read_text(encoding='utf8')),
        dict(role='user', content=json.dumps(payload, ensure_ascii=False))])
    url = os.getenv('LLM_BASE_URL', '').rstrip('/') + '/chat/completions'
    headers = {'Authorization': 'Bearer ' + os.getenv('LLM_API_KEY', '')}
    for attempt in range(2):
        try:
            response = requests.post(url, headers=headers, json=body, timeout=30, allow_redirects=False)
            if response.status_code == 429:
                wait_for_limit(response)
                return {'status': 'rate_limited'}
            response.raise_for_status()
            break
        except requests.RequestException as exc:
            if single_attempt or attempt or (exc.response is not None and 400 <= exc.response.status_code < 500):
                return {'status': 'request_failed'}
    audit = {'status': 'invalid', 'rejected': {}}
    try:
        data = response.json()
        raw = data['choices'][0]['message']['content']
        audit.update(raw=raw, usage=data.get('usage'), model=data.get('model'))
        items = json.loads(raw, object_pairs_hook=AdviceObject)
        if not isinstance(items, list):
            return audit
    except (ValueError, KeyError, TypeError, IndexError, RecursionError):
        return audit

    valid = [i for i in items if isinstance(i, dict) and isinstance(i.get('sku'), str)]
    counts = Counter(i['sku'] for i in valid)
    by_sku = {i['sku']: i for i in valid}
    audit['unknown'] = sorted(by_sku.keys() - {c['sku'] for c in cards})
    audit['malformed'] = len(items) - len(valid)
    for card in cards:
        sku = card['sku']
        item = by_sku.get(sku, {})
        if counts[sku] != 1:
            reason = 'duplicate' if counts[sku] else 'missing'
        elif item.duplicate_fields:
            reason = 'duplicate_fields'
        elif set(item) != {'sku', 'action_id'}:
            reason = 'fields'
        elif item['action_id'] not in card['actions']:
            reason = 'action'
        else:
            action = item['action_id']
            card.update(ai=True, action_id=action, note=note_for(card, action))
            continue
        audit['rejected'][sku] = reason
    audit['status'] = 'partial' if audit['rejected'] or audit['unknown'] or audit['malformed'] else 'ok'
    return audit
