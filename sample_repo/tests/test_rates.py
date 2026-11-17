import pytest

from shipcalc.rates import shipping_cost


def test_domestic_rate():
    assert shipping_cost(2.0, "US", 20.0) == 6.90


def test_eu_rate():
    assert shipping_cost(1.0, "DE", 20.0) == 11.40


def test_world_rate():
    assert shipping_cost(1.0, "JP", 20.0) == 19.10


def test_free_shipping_over_threshold():
    assert shipping_cost(2.0, "US", 120.0) == 0.0


def test_negative_weight_rejected():
    with pytest.raises(ValueError):
        shipping_cost(-1, "US", 10.0)
