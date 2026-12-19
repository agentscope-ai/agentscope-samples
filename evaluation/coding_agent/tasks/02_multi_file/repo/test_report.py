from report import render


def test_render_total():
    items = [
        {"price": 10.0, "qty": 2},
        {"price": 5.0, "qty": 1},
    ]
    assert render(items, 0.1) == "Total: 27.50"
