def money(amount):
    """Round an amount to cents."""
    return round(amount, 2)


def line_total(qty, unit_price, tax_rate):
    return money(qty * unit_price * (1 + tax_rate))


def invoice_total(lines):
    """lines: iterable of (qty, unit_price, tax_rate)."""
    return money(sum(line_total(*line) for line in lines))
