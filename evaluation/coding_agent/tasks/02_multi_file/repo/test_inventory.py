from inventory import total_price


def test_total_price_public_signature():
    items = [
        {"price": 10.0, "qty": 2},
        {"price": 5.0, "qty": 1},
    ]
    assert total_price(0.1, items) == 27.5
