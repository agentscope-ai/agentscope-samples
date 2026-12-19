from inventory import total_price


def render(items, tax_rate):
    total = total_price(tax_rate, items)
    return f"Total: {total:.2f}"
