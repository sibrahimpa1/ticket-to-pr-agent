from shipcalc.rates import shipping_cost


def test_express_domestic():
    assert shipping_cost(2.0, "US", 20.0, express=True) == 14.90


def test_express_on_free_order():
    assert shipping_cost(2.0, "US", 120.0, express=True) == 8.0


def test_express_eu():
    assert shipping_cost(1.0, "DE", 20.0, express=True) == 19.40


def test_default_is_standard():
    assert shipping_cost(1.0, "JP", 20.0) == 19.10
