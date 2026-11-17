from shipcalc.invoice import invoice_total, line_total


def test_line_total_with_tax():
    assert line_total(2, 10.0, 0.2) == 24.0


def test_invoice_total():
    assert invoice_total([(1, 10.0, 0.0), (2, 2.5, 0.0)]) == 15.0
