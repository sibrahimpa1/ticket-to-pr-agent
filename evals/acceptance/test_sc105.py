from shipcalc.invoice import invoice_total, money


def test_half_up():
    assert money(0.125) == 0.13
    assert money(1.005) == 1.01
    assert money(2.675) == 2.68


def test_below_half():
    assert money(1.111) == 1.11


def test_invoice_total_half_up():
    assert invoice_total([(1, 0.125, 0.0)]) == 0.13
