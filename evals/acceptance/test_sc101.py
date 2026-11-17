from shipcalc.rates import shipping_cost


def test_exact_threshold_is_free():
    assert shipping_cost(3.0, "US", 75.00) == 0.0


def test_below_threshold_pays():
    assert shipping_cost(3.0, "US", 74.99) == 8.10


def test_threshold_is_domestic_only():
    assert shipping_cost(1.0, "DE", 75.00) == 11.40
