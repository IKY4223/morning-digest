import csv
import re
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path


def rows(path, columns):
    with Path(path).open(encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f, strict=True)
        if set(reader.fieldnames or []) != set(columns.split()) or len(reader.fieldnames) != len(columns.split()):
            raise ValueError(f'{path}:1: ожидаются колонки {columns}')
        try:
            for row in reader:
                where = f'{path}:{reader.line_num}'
                if None in row or not all(v and v.strip() for v in row.values()):
                    raise ValueError(f'{where}: пустое или лишнее поле')
                for key, value in row.items():
                    value = value.strip()
                    if key in ('name', 'sku'):
                        row[key] = value
                    elif key == 'date':
                        try:
                            row[key] = date.fromisoformat(value).isoformat()
                        except ValueError:
                            raise ValueError(f'{where}: неверная дата') from None
                    else:
                        money = key in ('revenue', 'ad_spend', 'margin_pct')
                        pattern = r'(?:[0-9]+|[0-9]{1,3}(?:[ \u00a0][0-9]{3})+)' + (r'(?:\.[0-9]{1,2})?' if money else '')
                        if not re.fullmatch(pattern, value):
                            raise ValueError(f'{where}: неверное число в {key}')
                        row[key] = (Decimal if money else int)(''.join(value.split()))
                yield where, row
        except csv.Error as e:
            raise ValueError(f'{path}:{reader.line_num}: {e}') from None


def load(sales='data/sales.csv', products='data/products.csv'):
    catalog = {}
    for where, row in rows(products, 'sku name margin_pct lead_time_days'):
        sku = row['sku']
        if sku in catalog or row['margin_pct'] > 100:
            raise ValueError(f'{where}: повтор SKU или маржа выше 100%')
        catalog[sku] = dict(row, history={}, source=where)
    dates = set()
    for where, row in rows(sales, 'date sku orders revenue ad_spend stock'):
        sku, day = row['sku'], row['date']
        if sku not in catalog:
            raise ValueError(f'{where}: неизвестный SKU {sku}')
        history = catalog[sku]['history']
        if day in history:
            raise ValueError(f'{where}: повтор {sku} за {day}')
        history[day] = row
        dates.add(day)
    if not dates:
        raise ValueError(f'{sales}:1: нет продаж для анализа')
    calendar = sorted(map(date.fromisoformat, dates))
    for previous, current in zip(calendar, calendar[1:]):
        expected = previous + timedelta(days=1)
        if current != expected:
            raise ValueError(f'{sales}: нет данных за {expected}')
    for sku, item in catalog.items():
        missing = dates - item['history'].keys()
        if missing:
            raise ValueError(f"{sales}: нет {sku} за {max(missing)} (справочник {item['source']})")
    return list(catalog.values())
