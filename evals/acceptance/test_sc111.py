import pytest

from shipcalc.rates import shipping_cost


@pytest.mark.parametrize("code", ["USA", "U", "", "1A"])
def test_not_a_country_code(code):
    with pytest.raises(ValueError):
        shipping_cost(1.0, code, 20.0)


def test_known_codes_keep_their_price():
    assert shipping_cost(1.0, "DE", 20.0) == 11.40
    assert shipping_cost(1.0, "JP", 20.0) == 19.10
