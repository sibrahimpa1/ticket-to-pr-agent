from shipcalc.rates import shipping_cost_lb


def test_pounds_domestic():
    assert shipping_cost_lb(10, "US", 20.0) == 9.94


def test_pounds_world():
    assert shipping_cost_lb(5, "JP", 20.0) == 24.30


def test_free_shipping_still_applies():
    assert shipping_cost_lb(10, "US", 80.0) == 0.0
