import argparse
import json
import os
import sys
from pathlib import Path

from .advisor import advise
from .loader import load
from .metrics import compute
from .render import render
from .rules import analyze
from .telegram import deliver


def main():
    parser = argparse.ArgumentParser(description='Сводка по магазину')
    parser.add_argument('--dry-run', action='store_true', help='Без отправки в Telegram')
    parser.add_argument('--no-llm', action='store_true', help='Советы по правилам')
    parser.add_argument('--resume', nargs='?', const='', metavar='ID',
                        help='Продолжить прерванную отправку без пересчёта')
    args = parser.parse_args()
    if args.resume is not None and (args.dry_run or args.no_llm):
        parser.error('--resume используется отдельно от --dry-run и --no-llm')
    if Path('.env').exists() and not (args.dry_run and args.no_llm):
        try:
            from dotenv import load_dotenv
        except ImportError:
            raise RuntimeError('Установите зависимости из requirements.txt') from None
        load_dotenv('.env', interpolate=False)
    required = [] if args.dry_run else ['TELEGRAM_BOT_TOKEN', 'TELEGRAM_CHAT_ID']
    if args.resume is None:
        products = load()
        report = compute(products)
        cards = report['cards'] = analyze(report)
        if cards and not args.no_llm:
            required.extend(['LLM_API_KEY', 'LLM_BASE_URL', 'LLM_MODEL'])
    missing = [key for key in required if not os.getenv(key)]
    if missing:
        raise ValueError('Заполните .env или переменные окружения: ' + ', '.join(missing))
    if args.resume is not None:
        deliver(None, os.environ['TELEGRAM_BOT_TOKEN'], os.environ['TELEGRAM_CHAT_ID'],
                delivery_id=args.resume)
        print('Сводка отправлена.')
        return
    report['advisor'] = advise(cards, args.no_llm, single_attempt=args.dry_run)
    if report['advisor']['status'] == 'rate_limited':
        print('Лимит запросов AI (429). Повтора не будет.', file=sys.stderr)
    path = Path('out') / f"report_{report['date']}"
    path.parent.mkdir(exist_ok=True)
    path.with_suffix('.json').write_text(json.dumps(report, ensure_ascii=False, indent=2,
                                                   default=float), encoding='utf8')
    parts = render(report, sources={p['sku']: p['source'] for p in products})
    text = '\n\n'.join(parts)
    path.with_suffix('.txt').write_text(text, encoding='utf8')
    if args.dry_run:
        sys.stdout.reconfigure(encoding='utf8')
        print(text)
    else:
        deliver(parts, os.environ['TELEGRAM_BOT_TOKEN'], os.environ['TELEGRAM_CHAT_ID'])
        print('Сводка отправлена.')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, RuntimeError, OSError) as exc:
        sys.exit(str(exc))
