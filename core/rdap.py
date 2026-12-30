import requests

_HEADERS = {"accept": "application/rdap+json, application/json"}


def _vcard_get(vcard_array, field):
    """Pulls a field (e.g. 'fn', 'org') out of an RDAP entity's jCard/vCard
    array - RDAP's verbose, nested format for contact info."""
    if not vcard_array or len(vcard_array) < 2:
        return None
    for entry in vcard_array[1]:
        if len(entry) >= 4 and entry[0] == field:
            value = entry[3]
            if isinstance(value, list):
                return ", ".join(str(v) for v in value if v)
            return value or None
    return None


def _entity_name(entity):
    name = _vcard_get(entity.get("vcardArray"), "fn") or _vcard_get(entity.get("vcardArray"), "org")
    return name or entity.get("handle")


def lookup(kind, value, timeout=10):
    """RDAP lookup - the IETF-standardized, JSON-over-HTTPS successor to the
    WHOIS protocol (RFC 7482/7483), mandatory for registries since 2019 -
    used here instead of raw WHOIS sockets since it's structured, doesn't
    need per-TLD server discovery, and works over plain HTTPS.
    `kind` is 'domain' or 'ip'; rdap.org transparently redirects to
    whichever registry (gTLD registry, ccTLD registry, or regional internet
    registry for an IP) is actually authoritative. Returns (data, error) -
    data is None if the lookup failed or came back 404 (not registered /
    no RDAP record)."""
    try:
        res = requests.get(f"https://rdap.org/{kind}/{value}", headers=_HEADERS, timeout=timeout)
    except Exception as e:
        return None, f"request failed ({e})"
    if res.status_code == 404:
        return None, "not found (unregistered, or no RDAP record)"
    if res.status_code != 200:
        return None, f"HTTP {res.status_code}"
    try:
        return res.json(), None
    except Exception as e:
        return None, f"invalid response ({e})"


def entity_name(data, role):
    for entity in (data.get("entities") or []):
        if role in (entity.get("roles") or []):
            name = _entity_name(entity)
            if name:
                return name
    return None


def event_date(data, action):
    for event in (data.get("events") or []):
        if event.get("eventAction") == action:
            return event.get("eventDate")
    return None


def nameservers(data):
    return [ns.get("ldhName") for ns in (data.get("nameservers") or []) if ns.get("ldhName")]
