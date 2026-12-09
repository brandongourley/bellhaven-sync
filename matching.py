"""Link website locations to CRM accounts: address first, name as support."""
import config
from normalize import name_similarity, normalize_phone, normalize_street, normalize_text, normalize_zip
from sop import as_number


def find_bellhaven_id(accounts):
    """The id of the one Bellhaven parent account. Stops if there are none or several."""
    found = [a["account_id"] for a in accounts if a["name"].strip() == config.BELLHAVEN_PARENT_NAME]
    if len(found) != 1:
        raise SystemExit(f"Expected exactly one '{config.BELLHAVEN_PARENT_NAME}' account, found {len(found)}.")
    return found[0]


def is_current(account):
    """False once an approved change has retired the account: a marked duplicate, or an old
    account whose facility now lives in a new account (CHOW). Retired accounts are skipped,
    which is how an applied change stops being proposed."""
    return not account.get("duplicate_of_account") and not account.get("chow_current_account")


def score(location, account):
    """How strongly the evidence says 'same facility', 0-100, plus the evidence itself."""
    zip_code = normalize_zip(location["zip"])
    evidence = {
        "street": bool(account.get("billing_street"))
        and normalize_street(account["billing_street"]) == normalize_street(location["street"]),
        "zip": bool(zip_code) and normalize_zip(account.get("billing_zip")) == zip_code,
        "city_state": normalize_text(account.get("billing_city")) == normalize_text(location["city"])
        and normalize_text(account.get("billing_state")) == normalize_text(location["state"]),
        "name": name_similarity(location["name"], account.get("name")),
    }
    w = config.WEIGHTS
    points = (w["street"] * evidence["street"] + w["zip"] * evidence["zip"]
              + w["city_state"] * evidence["city_state"] + w["name"] * evidence["name"] / 100)
    return round(points, 1), evidence


def match_all(locations, accounts, bellhaven_id, contact_counts=None):
    """For every website location, find the CRM account(s) that are the same facility.

    Returns one dict per location:
      primary      the account to keep (None = the location isn't in the CRM yet)
      duplicates   other matching accounts at the same street (extra copies to retire)
      near_misses  the closest accounts that did NOT reach the threshold (evidence only)
    Each account belongs to at most one location: the one it scores highest on.
    """
    contact_counts = contact_counts or {}
    current = [a for a in accounts if is_current(a)]
    scored = {(loc["slug"], a["account_id"]): score(loc, a) for loc in locations for a in current}

    owner = {}  # account_id -> slug of the location it matches best, if above the threshold
    for a in current:
        best = max(locations, key=lambda loc: scored[loc["slug"], a["account_id"]][0], default=None)
        if best and scored[best["slug"], a["account_id"]][0] >= config.MATCH_THRESHOLD:
            owner[a["account_id"]] = best["slug"]

    results = []
    for loc in locations:
        def as_match(account):
            points, evidence = scored[loc["slug"], account["account_id"]]
            return {"account": account, "score": points, "evidence": evidence}

        matches = [as_match(a) for a in current if owner.get(a["account_id"]) == loc["slug"]]
        primary = pick_survivor(loc, matches, bellhaven_id, contact_counts) if matches else None
        duplicates = [m for m in matches if m is not primary and m["evidence"]["street"]]
        others = sorted((as_match(a) for a in current if owner.get(a["account_id"]) != loc["slug"]),
                        key=lambda m: -m["score"])
        near_misses = [m for m in others
                       if config.NEAR_MISS_SCORE <= m["score"] < config.MATCH_THRESHOLD][:2]
        results.append({"location": loc, "primary": primary, "duplicates": duplicates,
                        "near_misses": near_misses})
    return results


def pick_survivor(location, matches, bellhaven_id, contact_counts):
    """Which copy to keep when several accounts are the same facility (the rest get retired)."""
    return min(matches, key=lambda m: survivor_rank(location, m, bellhaven_id, contact_counts))


def survivor_rank(location, match, bellhaven_id, contact_counts):
    """Sort key, smaller is better: billing history first, then more fields already right,
    more contacts, a higher match score, and finally the lower account id (so every run
    picks the same copy)."""
    account = match["account"]
    has_billing = (as_number(account.get("lifetime_revenue")) or 0) > 0
    return (not has_billing,
            -fields_already_right(location, account, bellhaven_id),
            -contact_counts.get(account["account_id"], 0),
            -match["score"],
            account["account_id"])


def fields_already_right(location, account, bellhaven_id):
    """How many of parent, name, street (exactly as written), zip and phone match the website."""
    return sum([
        account.get("parent_id") == bellhaven_id,
        normalize_text(account.get("name")) == normalize_text(location["name"]),
        (account.get("billing_street") or "").strip().lower() == location["street"].strip().lower(),
        normalize_zip(account.get("billing_zip")) == normalize_zip(location["zip"]),
        bool(normalize_phone(location["phone"]))
        and normalize_phone(account.get("phone")) == normalize_phone(location["phone"]),
    ])
