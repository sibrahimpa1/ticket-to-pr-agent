DOMESTIC = {"US"}
EU = {"AT", "BE", "DE", "ES", "FR", "IE", "IT", "NL"}


def zone_for(country):
    """Map an ISO country code to a shipping zone."""
    code = country
    if code in DOMESTIC:
        return "domestic"
    if code in EU:
        return "eu"
    return "world"
