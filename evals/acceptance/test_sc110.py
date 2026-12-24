from shipcalc.zones import zone_for


def test_both_countries():
    assert zone_for("PT") == "eu"
    assert zone_for("PL") == "eu"


def test_the_rest_is_unchanged():
    assert zone_for("CH") == "world"
