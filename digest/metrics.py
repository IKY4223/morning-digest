from fractions import Fraction


def percent(part, total):
    return 100 * Fraction(part) / Fraction(total) if total else None


def compute(products):
    days = sorted(products[0]['history'])
    items = []
    for product in products:
        history = product['history']
        last = history[days[-1]]
        orders = sum(row['orders'] for row in history.values())
        # Keep the means exact through comparisons and the final risk rounding.
        avg = Fraction(orders, len(days))
        base = Fraction(orders - last['orders'], len(days) - 1) if len(days) > 1 else 0
        stock = last['stock']
        items.append(dict(
            sku=product['sku'], name=product['name'], margin=product['margin_pct'],
            lead=product['lead_time_days'], stock=stock, ads=last['ad_spend'],
            revenue=last['revenue'], ratio=percent(last['ad_spend'], last['revenue']),
            daily=Fraction(sum(row['revenue'] for row in history.values())) / len(days),
            days=(stock / avg if avg else None) if stock else 0,
            base=base, drop=percent(base - last['orders'], base)))
    revenue = sum(i['revenue'] for i in items)
    ads = sum(i['ads'] for i in items)
    prev = sum(p['history'][days[-2]]['revenue'] for p in products) if len(days) > 1 else 0
    return dict(date=days[-1], periods=len(days), revenue=revenue, ads=ads,
                ratio=percent(ads, revenue), change=percent(revenue - prev, prev), items=items)
