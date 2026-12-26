from html import escape

from .rules import ACTIONS, money, number


LIMIT = 4096


def short_name(name, budget):
    escaped = escape(name)
    if len(escaped) <= budget:
        return escaped
    pieces = []
    for char in name:
        piece = escape(char)
        if len(piece) >= budget:
            break
        pieces.append(piece)
        budget -= len(piece)
    return ''.join(pieces) + '…'


def format_card(card, limit=LIMIT, source=None):
    sku = escape(card['sku'])
    reason = '. '.join(s.rstrip('.') for s in card['signals'])
    if card['risk'] is not None:
        reason += f". Если заказать сегодня, под риском около {number(card['risk'])} ₽ выручки"
    action = ACTIONS[card['action_id']] + '.'
    action += ' ' + escape(card['note'])
    separator = '\n' if card['urgent'] else ' · '
    suffix = f'</b> {sku}{separator}{reason}\n{action}'
    budget = limit - len('<b>') - len(suffix)
    if budget < 1:
        where = f'{source}: ' if source else ''
        raise ValueError(f"{where}Слишком длинная карточка для Telegram, SKU {card['sku'][:80]}")
    return '<b>' + short_name(card['name'], budget) + suffix


def render(report, *, sources=None):
    cards = report['cards']
    urgent = sum(c['urgent'] for c in cards)
    change = report['change']
    delta = '' if change is None else f" ({'+' if change > 0 else ''}{number(change)}%)"
    ratio = 'нет выручки' if report['ratio'] is None else number(report['ratio']) + '%'
    header = (f"<b>Сводка за {report['date']}</b>\n"
              f"Выручка {money(report['revenue'])} ₽{delta} · Реклама {money(report['ads'])} ₽ · ДРР {ratio}")
    if report['periods'] == 1:
        header += '\nОдин день данных, просадку не оценивали.'
    if not cards:
        return [header + '\nВсё в порядке.']
    parts = [header + f'\nСрочных товаров — {urgent}']
    last = None
    for card in cards:
        title = '🔴 <b>Срочно</b>' if card['urgent'] else '🟡 <b>Проверить</b>'
        source = sources.get(card['sku']) if sources else None
        block = format_card(card, LIMIT - len(title) - 1, source)
        addition = (title + '\n' if title != last else '') + block
        if len(parts[-1]) + len(addition) + 2 <= LIMIT:
            parts[-1] += '\n\n' + addition
        else:
            parts.append(title + '\n' + block)
        last = title
    count = sum(c['ai'] for c in cards)
    source = f'Советы AI для {count} из {len(cards)}' if count else 'Без AI'
    footer = f"В норме — {len(report['items']) - len(cards)} · {source}"
    if len(parts[-1]) + len(footer) + 2 <= LIMIT:
        parts[-1] += '\n\n' + footer
    else:
        parts.append(footer)
    return parts
