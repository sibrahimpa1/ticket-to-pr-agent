from .zones import zone_for

BASE = {"domestic": 4.50, "eu": 9.00, "world": 15.00}
PER_KG = {"domestic": 1.20, "eu": 2.40, "world": 4.10}
FREE_SHIPPING_THRESHOLD = 75.00


def shipping_cost(weight_kg, country, order_total):
    """Shipping cost for one parcel. Domestic orders over the threshold ship free."""
    if weight_kg < 0:
        raise ValueError("weight must not be negative")
    zone = zone_for(country)
    if zone == "domestic" and order_total > FREE_SHIPPING_THRESHOLD:
        return 0.0
    return round(BASE[zone] + PER_KG[zone] * weight_kg, 2)
