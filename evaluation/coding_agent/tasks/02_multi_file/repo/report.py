from inventory import total_price


def render(items, tax_rate):
    total = total_price(items, tax_rate)
    return f"Total: {total:.2f}"
