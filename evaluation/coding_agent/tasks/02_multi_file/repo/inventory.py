def total_price(tax_rate, items):
    """Return the total price including tax."""
    subtotal = sum(item["price"] * item["qty"] for item in items)
    return round(subtotal * (1 + tax_rate), 2)
