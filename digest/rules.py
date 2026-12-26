import tomllib
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path

ACTIONS = {
    'order': 'Закажите поставку',
    'check': 'Проверьте поставку и наличие',
    'pause': 'Притормозите рекламу',
    'stop': 'Отключите рекламу',
    'bid': 'Снизьте ставку',
    'inspect': 'Проверьте карточку, цену и отзывы',
}


def note_for(card, action):
    if action == 'order':
        return 'Сначала уточните, есть ли партия в пути, чтобы не заказать лишнее.'
    if action == 'check':
        return ('Узнайте ближайшую дату приёмки, чтобы оценить простой.' if card['empty']
                else 'Сравните дату приёмки с датой исчерпания запаса, чтобы решить, нужна ли срочная доставка.')
    if action == 'inspect':
        return 'Сравните цену до и после спада, чтобы проверить, совпал ли он с подорожанием.'
    if action == 'stop' and card['empty'] and card['no_revenue']:
        return 'Проверьте, продолжаются ли показы без товара, и сверьте даты списаний и заказов.'
    if action == 'stop' and card['no_revenue']:
        return 'Сверьте даты списаний и заказов, чтобы исключить задержку отчёта.'
    if action == 'stop' and card['empty']:
        return 'Уточните, продолжаются ли показы после исчерпания запаса.'
    return 'Сопоставьте затраты и маржу по кампаниям, чтобы найти убыточные.'


def number(value, places=1):
    if isinstance(value, Fraction):
        value = Decimal(value.numerator) / value.denominator
    return f'{value:,.{places}f}'.replace(',', ' ').removesuffix('.0').replace('.', ',')


def money(value):
    if 0 < value < Decimal('0.01'):
        return 'менее 0,01'
    return number(value, 2).removesuffix(',00')


def config_decimal(raw):
    try:
        return Decimal(raw)
    except InvalidOperation:
        # Defer the error so validation can name the offending key.
        return Decimal('NaN')


def read_config():
    path = Path('config.toml')
    try:
        cfg = tomllib.loads(path.read_text(encoding='utf8'), parse_float=config_decimal)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f'{path}: {exc}') from None
    for key in ('stock_days', 'ad_pct', 'min_orders', 'drop_pct', 'urgent_drop_pct'):
        value = cfg.get(key)
        if type(value) not in (int, Decimal) or not Decimal(value).is_finite() or value < 0:
            raise ValueError(f'{path}: {key} должен быть неотрицательным числом')
        if key.endswith('_pct') and value > 100:
            raise ValueError(f'{path}: {key} превышает 100%')
    if cfg['urgent_drop_pct'] < cfg['drop_pct']:
        raise ValueError(f'{path}: urgent_drop_pct меньше drop_pct')
    return cfg


def analyze(report):
    cfg = read_config()
    cards = []
    for item in report['items']:
        days, lead, ratio = item['days'], item['lead'], item['ratio']
        signals, checks, urgent_actions = [], [], []
        risk = None
        if days is not None and (not item['stock'] or days < max(lead, cfg['stock_days'])):
            shortage = not item['stock'] or days < lead
            signals.append(f'Запаса на {number(days)} дн., поставка занимает {lead} дн.' if item['stock']
                           else 'Остаток нулевой')
            if shortage:
                urgent_actions.extend(['order', 'check'] if item['stock'] else ['check', 'order'])
                risk = int(round(item['daily'] * (lead - days), -2))
            else:
                checks.extend(['check', 'order'])
        if ratio is None and item['ads']:
            signals.append(f"Реклама {money(item['ads'])} ₽ без выручки")
            urgent_actions.append('stop')
        elif ratio is not None and ratio > min(item['margin'], cfg['ad_pct']):
            reason = f'Реклама {number(ratio)}% выручки'
            if ratio > item['margin']:
                loss = item['ads'] - item['revenue'] * item['margin'] / 100
                margin = number(item['margin'])
                if number(ratio) == margin:
                    reason += f" (ДРР выше маржи {margin}%)"
                else:
                    reason += f" при марже {margin}%"
                reason += f", минус {money(loss)} ₽ за день"
                urgent_actions.extend(['stop', 'bid'])
            else:
                checks.extend(['bid', 'pause'])
            signals.append(reason)
        if item['stock'] and item['base'] >= cfg['min_orders'] and item['drop'] is not None and item['drop'] >= cfg['drop_pct']:
            signals.append(f"Заказы упали на {number(item['drop'])}%")
            actions = urgent_actions if item['drop'] >= cfg['urgent_drop_pct'] else checks
            actions.append('inspect')
        if signals:
            if not item['stock'] and item['ads']:
                if item['revenue']:
                    signals.append(f"Расход на рекламу за день {money(item['ads'])} ₽")
                urgent_actions = ['stop', 'check', 'order']
            cards.append(dict(sku=item['sku'], name=item['name'], signals=signals,
                              empty=not item["stock"], no_revenue=not item["revenue"],
                              urgent=bool(urgent_actions), actions=urgent_actions or checks,
                              risk=risk, daily=item['daily']))
    return sorted(cards, key=lambda c: (not c['urgent'], -c['daily'], c['sku']))
