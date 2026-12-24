import pytest

from shipcalc.invoice import invoice_total, line_total


def test_discount_comes_off_before_tax():
    assert line_total(4, 25.0, 0.2, discount=0.25) == 90.0


def test_a_free_line():
    assert line_total(1, 99.0, 0.2, discount=1) == 0.0


def test_outside_the_range():
    for bad in (-0.01, 1.01):
        with pytest.raises(ValueError):
            line_total(1, 10.0, 0.0, discount=bad)


def test_invoices_without_discount_are_unchanged():
    assert invoice_total([(1, 10.0, 0.0), (2, 2.5, 0.0)]) == 15.0
