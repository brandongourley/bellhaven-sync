"""Turn messy text into comparable keys.

Only used for comparing. We never write normalized text back to the CRM: when we update a
field, we write the website's own text.
"""
import difflib
import re

# Street words -> one standard spelling (USPS-style abbreviations). Both the website and the
# CRM go through this, so "Street" == "St" and "Northwest" == "NW".
# We abbreviate rather than expand on purpose: "45 St Lawrence Dr" means Saint, and
# expanding every "St" to "Street" would corrupt it. "Saint" -> "st" keeps both spellings equal.
STREET_WORDS = {
    "street": "st", "saint": "st", "avenue": "ave", "av": "ave", "road": "rd",
    "drive": "dr", "lane": "ln", "boulevard": "blvd", "court": "ct", "place": "pl",
    "parkway": "pkwy", "highway": "hwy", "circle": "cir", "terrace": "ter",
    "pk": "pike", "suite": "ste",
    "north": "n", "south": "s", "east": "e", "west": "w",
    "northeast": "ne", "northwest": "nw", "southeast": "se", "southwest": "sw",
}


def normalize_street(street):
    """'1250 N.W. Franklin Street, Suite 4' -> '1250 nw franklin st ste 4'."""
    text = (street or "").lower().replace(".", "").replace("#", " ste ")
    words = re.sub(r"[^a-z0-9]+", " ", text).split()
    return " ".join(STREET_WORDS.get(word, word) for word in words)


def normalize_zip(zip_code):
    """'45840-1234' -> '45840' (the first 5 digits)."""
    return re.sub(r"\D", "", zip_code or "")[:5]


def normalize_text(text):
    """Ignore case, punctuation and spacing: 'The Arbors - Dayton' -> 'the arbors dayton'."""
    text = (text or "").lower().replace("&", " and ")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def normalize_phone(phone):
    """'(614) 555-7729' -> '6145557729'."""
    return re.sub(r"\D", "", phone or "")[-10:]


def name_similarity(a, b):
    """0-100. Words are sorted first, so word order doesn't matter."""
    a = " ".join(sorted(normalize_text(a).split()))
    b = " ".join(sorted(normalize_text(b).split()))
    return round(100 * difflib.SequenceMatcher(None, a, b).ratio())


def same_value(field, crm_value, site_value):
    """Does the CRM already say what the website says, ignoring formatting?"""
    if field == "billing_street":
        return normalize_street(crm_value) == normalize_street(site_value)
    if field == "billing_zip":
        return normalize_zip(crm_value) == normalize_zip(site_value)
    if field == "phone":
        return normalize_phone(crm_value) == normalize_phone(site_value)
    return normalize_text(crm_value) == normalize_text(site_value)
