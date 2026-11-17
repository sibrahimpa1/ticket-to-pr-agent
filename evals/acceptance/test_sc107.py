from shipcalc.zones import zone_for


def test_lowercase():
    assert zone_for("de") == "eu"


def test_whitespace_from_address_form():
    assert zone_for(" de ") == "eu"
    assert zone_for("us ") == "domestic"
