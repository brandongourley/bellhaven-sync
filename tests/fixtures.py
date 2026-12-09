"""Tiny builders for fake website locations and CRM accounts, shaped like the real ones."""
from classify import build_proposals

BELLHAVEN = "P-BELLHAVEN"
OTHER = "P-CEDAR"
PARENTS = [
    {"account_id": BELLHAVEN, "name": "Bellhaven Senior Living (Parent Account)"},
    {"account_id": OTHER, "name": "Cedar Trail Communities (Parent Account)"},
]


def account(account_id, name, street, city, state, zip_code, parent=BELLHAVEN, revenue=0, ar=0, **extra):
    record = {"account_id": account_id, "name": name, "parent_id": parent, "parent_name": "",
              "billing_street": street, "billing_city": city, "billing_state": state, "billing_zip": zip_code,
              "care_type": "Assisted Living", "status": "Active", "phone": "", "lifetime_revenue": revenue,
              "outstanding_ar": ar, "chow_current_account": "", "duplicate_of_account": "", "note": "",
              "created_by_candidate": False}
    return {**record, **extra}


def parent_accounts():
    return [account(p["account_id"], p["name"], "", "", "", "", parent="") for p in PARENTS]


def location(slug, name, street, city, state, zip_code, offerings=("Assisted Living",)):
    return {"slug": slug, "url": f"https://example.test/communities/{slug}", "name": name, "street": street,
            "city": city, "state": state, "zip": zip_code, "care_offerings": list(offerings),
            "administrator": "", "phone": ""}


def run(locations, accounts, contacts=()):
    """build_proposals with the two parent accounts added, like the real CRM."""
    return build_proposals(locations, parent_accounts() + list(accounts), list(contacts), BELLHAVEN)
