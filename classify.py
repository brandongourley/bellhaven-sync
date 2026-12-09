"""Turn matches into proposals: what to change, the exact API calls, and one plain-English reason.

Nothing here talks to the CRM. A proposal is a plain dict: run.py stores it, the review app
shows it, and only an approval (review.py) sends its API calls. The kinds:
  reparent          move the account under Bellhaven (the SOP allows a direct move)
  chow_new_account  SOP-protected: keep the old account as is, create a new one, link old -> new
  chow_link         SOP-protected, and the new owner's account already exists: link old -> it
  needs_review      should move, but its billing data doesn't let us apply the SOP: flag it
  update            the name or address differs from the website
  new_location      on the website but not in the CRM: create it under Bellhaven
  duplicate         an extra copy of a facility: point it at the copy we keep and retire it
  not_on_website    under Bellhaven in the CRM but not on Bellhaven's website: flag it
"""
import hashlib
import json
from collections import Counter
from datetime import date

import config
from matching import is_current, match_all, score, survivor_rank
from normalize import normalize_phone, normalize_street, normalize_text, normalize_zip, same_value
from sop import NEW_ACCOUNT, REPARENT, as_number, chow_decision

KIND_LABELS = {  # also the order the review app lists them in
    "chow_new_account": "Change of ownership: keep the old account, create a new one",
    "chow_link": "Change of ownership: link to the new owner's account",
    "reparent": "Move under Bellhaven",
    "needs_review": "Can't apply the SOP: flag for review",
    "update": "Update name or address",
    "new_location": "New location: create the account",
    "duplicate": "Duplicate: retire the extra copy",
    "not_on_website": "No longer on the website: flag for review",
}

CREATED_ID = "{created_id}"  # in a later step, stands for the id returned by the POST step

# CRM field -> the matching key in a scraped location, and its plain-English label.
SITE_FIELD = {"name": "name", "billing_street": "street", "billing_city": "city",
              "billing_state": "state", "billing_zip": "zip", "phone": "phone"}
FIELD_LABEL = {"name": "name", "billing_street": "street", "billing_city": "city",
               "billing_state": "state", "billing_zip": "zip", "phone": "phone"}
NEW_ACCOUNT_DEFAULTS = {"lifetime_revenue": 0, "outstanding_ar": 0, "status": config.ACTIVE}
SOP_OUTCOME = {
    REPARENT: "move the existing account directly",
    NEW_ACCOUNT: "keep the old account exactly as it is, create a new one and link them",
}


def build_proposals(locations, accounts, contacts, bellhaven_id):
    """Compare the website with the CRM. Returns the proposals plus one status row per location."""
    b = Builder(accounts, contacts, bellhaven_id, len(locations))
    proposals, location_rows, claimed = [], [], set()

    for result in match_all(locations, accounts, bellhaven_id, b.contact_counts):
        loc, primary = result["location"], result["primary"]
        if primary is None:
            proposals.append(b.new_location(loc, result["near_misses"]))
            location_rows.append(status_row(loc, None, "not in the CRM: create"))
            continue

        account = primary["account"]
        claimed.add(account["account_id"])
        found, protected = [], False
        if account.get("parent_id") != bellhaven_id:  # wrong parent: the CHOW SOP decides how to move it
            decision, why = chow_decision(account.get("lifetime_revenue"), account.get("outstanding_ar"))
            if decision == REPARENT:
                found.append(b.reparent(loc, primary, why))
            elif decision == NEW_ACCOUNT:
                found.append(b.chow_new_account(loc, primary, why))
                protected = True
            else:
                found.append(b.needs_review(loc, primary, why))
                protected = True
        if not protected:  # a protected account is never edited; its new account gets the website data
            changes = {field: loc[SITE_FIELD[field]] for field in config.UPDATE_FIELDS
                       if not same_value(field, account.get(field), loc[SITE_FIELD[field]])}
            if changes:
                found.append(b.update(loc, primary, changes))
        own_changes = len(found)
        for dup in result["duplicates"]:
            claimed.add(dup["account"]["account_id"])
            if protected:  # copies wait for the CHOW: once the new account exists, they point at it
                continue
            if not dup["account"].get("created_by_candidate"):  # never retire an account this tool created
                found.append(b.duplicate(loc, primary, dup))
        proposals += found
        status = "matched: changes proposed" if own_changes else "matched: already correct"
        if len(found) > own_changes:
            status += " (+ duplicate copies to retire)"
        location_rows.append(status_row(loc, primary, status))

    # Accounts under Bellhaven that no website location claimed.
    for account in accounts:
        if (account.get("parent_id") == bellhaven_id and account.get("status") == config.ACTIVE
                and is_current(account) and account["account_id"] not in claimed):
            other = same_address_elsewhere(account, accounts, bellhaven_id)
            decision, why = chow_decision(account.get("lifetime_revenue"), account.get("outstanding_ar"))
            if other and decision == NEW_ACCOUNT:
                proposals.append(b.chow_link(account, other, why))
            else:
                closest = max(((score(loc, account)[0], loc) for loc in locations),
                              key=lambda pair: pair[0], default=None)
                proposals.append(b.not_on_website(account, other, closest))

    return {"proposals": proposals, "locations": location_rows}


def status_row(loc, match, status):
    account = match["account"] if match else {}
    return {"slug": loc["slug"], "location": loc, "account_id": account.get("account_id"),
            "account_name": account.get("name"), "score": match["score"] if match else None,
            "status": status}


def same_address_elsewhere(account, accounts, bellhaven_id):
    """Another operator's current account at the same street and zip: a sign the facility was sold."""
    street, zip_code = normalize_street(account.get("billing_street")), normalize_zip(account.get("billing_zip"))
    if not street:
        return None
    for other in accounts:
        if (other["account_id"] != account["account_id"] and is_current(other)
                and other.get("parent_id") not in ("", None, bellhaven_id)
                and normalize_street(other.get("billing_street")) == street
                and normalize_zip(other.get("billing_zip")) == zip_code):
            return other
    return None


def proposal_key(kind, subject, target):
    """The same change gets the same key on every run, so a decided proposal is never proposed
    again. Built only from what the change IS: not from notes, wording or dates."""
    raw = json.dumps({"kind": kind, "subject": subject, "target": target}, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def patch(account, body):
    return {"method": "PATCH", "path": f"/accounts/{account['account_id']}", "body": body}


def identity(body):
    """The fields that say WHICH account a create makes (used in the proposal key)."""
    return {k: body[k] for k in ("name", "parent_id", "billing_street", "billing_city", "billing_state", "billing_zip")}


def add_note(account, note):
    """Keep any note already on the account and add ours after it."""
    existing = (account.get("note") or "").strip()
    return f"{existing}\n{note}" if existing else note


def money(value):
    number = as_number(value)
    return "an unreadable amount" if number is None else f"${number:,.0f}"


def site_address(loc):
    return f"{loc['street']}, {loc['city']}, {loc['state']} {loc['zip']}"


def crm_address(account):
    return (f"{account.get('billing_street') or '(no street)'}, {account.get('billing_city') or '?'}, "
            f"{account.get('billing_state') or '?'} {account.get('billing_zip') or ''}").strip()


def join_words(words):
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


class Builder:
    """Builds each kind of proposal. Holds what every proposal needs to know."""

    def __init__(self, accounts, contacts, bellhaven_id, n_locations):
        self.bellhaven_id = bellhaven_id
        self.names = {a["account_id"]: a["name"] for a in accounts}
        self.contact_counts = Counter(c["account_id"] for c in contacts)
        self.contact_names = {(c["account_id"], normalize_text(c["name"])) for c in contacts}
        self.n_locations = n_locations
        self.today = date.today().isoformat()

    # --- one method per kind --------------------------------------------------------------
    def reparent(self, loc, match, why):
        account = match["account"]
        body = {"parent_id": self.bellhaven_id}
        reason = (f"The website lists {loc['name']} at {site_address(loc)}, and {self.matched_by(match)} "
                  f"({account['name']}) is {self.under(account)}; since {why} ({self.billing(account)}), "
                  f"the SOP says move it to Bellhaven directly.")
        return self.proposal(
            "reparent", account["account_id"], f"Move {account['name']} under Bellhaven", reason,
            actions=[patch(account, body)], target=body,
            expected={account["account_id"]: {"parent_id": account.get("parent_id") or ""}},
            table=self.table(("Website", "site", loc), ("CRM now", "crm", account),
                             ("After approval", "crm", {**account, **body})),
            signals=self.signals(loc, match), notes=[self.sop_note(account, REPARENT, why)], score=match["score"])

    def chow_new_account(self, loc, match, why):
        old = match["account"]
        new = self.new_account_body(loc, f"Created under the CHOW SOP. The previous account {old['account_id']} "
                                         f"({self.parent(old)}) keeps the billing history.")
        link = {"chow_current_account": CREATED_ID}
        reason = (f"The website lists {loc['name']} at {site_address(loc)} as a Bellhaven community, but its CRM "
                  f"account is still under {self.parent(old)} with {self.billing(old, 'open AR')}, so the CHOW SOP says "
                  f"leave that account exactly as it is, create a new account under Bellhaven, and point the old "
                  f"account's chow_current_account at the new one.")
        return self.proposal(
            "chow_new_account", old["account_id"], f"CHOW: new Bellhaven account for {loc['name']}", reason,
            actions=[{"method": "POST", "path": "/accounts", "body": new}, patch(old, link)],
            target={"new_account": identity(new)},
            expected={old["account_id"]: {"parent_id": old.get("parent_id") or "",
                                          "chow_current_account": old.get("chow_current_account") or ""}},
            table=self.table(("Website", "site", loc), ("Old account now", "crm", old),
                             ("Old account after", "crm", {**old, "chow_current_account": "(new account's id)"}),
                             ("New account", "crm", {**NEW_ACCOUNT_DEFAULTS, **new}), compare=(1, 2)),
            signals=self.signals(loc, match),
            notes=[self.sop_note(old, NEW_ACCOUNT, why),
                   "Only chow_current_account changes on the old account: its parent, name and billing stay as they are."],
            score=match["score"])

    def chow_link(self, account, other, why):
        body = {"chow_current_account": other["account_id"]}
        reason = (f"Bellhaven's website no longer lists {account['name']} ({crm_address(account)}), and the CRM already "
                  f"has {other['name']} at the same address under {self.parent(other)}, so the facility appears to have "
                  f"changed owners; because the Bellhaven account has {self.billing(account, 'open AR')}, the SOP says "
                  f"leave it exactly as it is and only point its chow_current_account at the {self.parent(other)} account.")
        return self.proposal(
            "chow_link", account["account_id"], f"CHOW: link {account['name']} to {other['name']}", reason,
            actions=[patch(account, body)], target=body,
            expected={account["account_id"]: {"parent_id": account.get("parent_id") or "", "chow_current_account": ""},
                      other["account_id"]: {"parent_id": other.get("parent_id") or "", "duplicate_of_account": "",
                                            "chow_current_account": ""}},
            table=self.table(("Same-address account", "crm", other), ("This account now", "crm", account),
                             ("After approval", "crm", {**account, **body})),
            notes=[f"Not among the {self.n_locations} communities on the Bellhaven website (checked {self.today}).",
                   f"SOP check: lifetime_revenue {money(account.get('lifetime_revenue'))}, outstanding_ar "
                   f"{money(account.get('outstanding_ar'))}: {why}, so this account is protected: only "
                   f"chow_current_account is set.",
                   "Interpretation: the SOP says create a new account under the new parent, but one already exists "
                   "at this address, so we link to it instead of creating a duplicate."])

    def needs_review(self, loc, match, why):
        account = match["account"]
        note = (f"Needs Review: listed on the Bellhaven website ({loc['url']}), so it should move from "
                f"{self.parent(account)} to Bellhaven, but {why} ({self.billing(account)}). "
                f"Billing should check before it moves.")
        body = {"status": config.NEEDS_REVIEW, "note": add_note(account, note)}
        reason = (f"The website lists {loc['name']} at {site_address(loc)}, so its CRM account should move from "
                  f"{self.parent(account)} to Bellhaven, but {why} ({self.billing(account)}), which the SOP doesn't "
                  f"cover, so we flag it Needs Review with a note for billing instead of guessing.")
        return self.proposal(
            "needs_review", account["account_id"], f"Flag {account['name']}: can't apply the SOP", reason,
            actions=[patch(account, body)],
            target={"status": config.NEEDS_REVIEW, "should_move_to": self.bellhaven_id},
            expected={account["account_id"]: {"status": account.get("status") or "", "parent_id": account.get("parent_id") or ""}},
            table=self.table(("Website", "site", loc), ("CRM now", "crm", account),
                             ("After approval", "crm", {**account, **body})),
            signals=self.signals(loc, match), notes=[f"SOP check: {why}; no move is made."], score=match["score"])

    def update(self, loc, match, changes):
        account = match["account"]
        labels = [FIELD_LABEL[field] for field in changes]
        found = " and ".join(f"the {FIELD_LABEL[f]} '{account.get(f) or ''}'" for f in changes)
        reason = (f"The website lists {loc['name']} at {site_address(loc)}, but {self.matched_by(match)} has "
                  f"{found}, so we update the {join_words(labels)} to match the website.")
        title = (f"Rename {account['name']} to {loc['name']}" if list(changes) == ["name"]
                 else f"Update the {join_words(labels)} of {loc['name']}")
        return self.proposal(
            "update", account["account_id"], title, reason, actions=[patch(account, changes)], target=changes,
            expected={account["account_id"]: {field: account.get(field) or "" for field in changes}},
            table=self.table(("Website", "site", loc), ("CRM now", "crm", account),
                             ("After approval", "crm", {**account, **changes})),
            signals=self.signals(loc, match), score=match["score"])

    def new_location(self, loc, near_misses):
        body = self.new_account_body(loc, f"Created from the Bellhaven website listing: {loc['url']}")
        if near_misses:
            closest = near_misses[0]
            nearest = (f" (the closest, {closest['account']['name']} at {crm_address(closest['account'])} under "
                       f"{self.parent(closest['account'])}, scores only {closest['score']:.0f} of the "
                       f"{config.MATCH_THRESHOLD} needed)")
        else:
            nearest = " (no CRM account comes close)"
        reason = (f"The website lists {loc['name']} at {site_address(loc)}, but no CRM account matches it{nearest}, "
                  f"so we create a new account for it under Bellhaven.")
        notes = [f"Closest non-match: {m['account']['name']} ({crm_address(m['account'])}, {self.parent(m['account'])}), "
                 f"score {m['score']}: " + ", ".join(self.signals(loc, m)[:4]) for m in near_misses]
        return self.proposal(
            "new_location", f"site:{loc['slug']}", f"Create {loc['name']}", reason,
            actions=[{"method": "POST", "path": "/accounts", "body": body}], target=identity(body), expected={},
            table=self.table(("Website", "site", loc), ("New account", "crm", {**NEW_ACCOUNT_DEFAULTS, **body}),
                             compare=None),
            notes=notes)

    def duplicate(self, loc, keep, drop):
        survivor, copy = keep["account"], drop["account"]
        ar = as_number(copy.get("outstanding_ar"))
        has_ar = ar is None or ar > 0  # unreadable AR counts as "might owe money"
        status = config.NEEDS_REVIEW if has_ar else config.INACTIVE
        note = (f"Duplicate of {survivor['account_id']}, the account kept for {loc['name']} "
                f"({site_address(loc)}).")
        if has_ar:
            note += f" Left as Needs Review instead of Inactive because it has {money(ar)} outstanding AR."
        body = {"duplicate_of_account": survivor["account_id"], "status": status, "note": add_note(copy, note)}
        outcome = ("mark it Inactive" if not has_ar
                   else f"flag it Needs Review instead of Inactive because it still has {money(ar)} open AR")
        reason = (f"{copy['name']} ({copy['account_id']}, {self.parent(copy)}) and {survivor['name']} "
                  f"({survivor['account_id']}) are both at {site_address(loc)}, which the website lists as "
                  f"{loc['name']}; we keep {survivor['account_id']} because {self.why_kept(loc, keep, drop)}, so this "
                  f"copy gets duplicate_of_account set to it and we {outcome}.")
        return self.proposal(
            "duplicate", copy["account_id"], f"Duplicate: retire {copy['name']} ({copy['account_id']})", reason,
            actions=[patch(copy, body)], target={"duplicate_of_account": survivor["account_id"], "status": status},
            expected={copy["account_id"]: {"duplicate_of_account": "", "status": copy.get("status") or ""},
                      survivor["account_id"]: {"duplicate_of_account": "", "chow_current_account": ""}},
            table=self.table(("Copy we keep", "crm", survivor), ("This copy now", "crm", copy),
                             ("After approval", "crm", {**copy, **body})),
            signals=self.signals(loc, drop), score=drop["score"])

    def not_on_website(self, account, other, closest):
        note = (f"Needs Review: not among the {self.n_locations} communities on the Bellhaven website "
                f"(checked {self.today}). It may have closed or changed owners; confirm before inactivating.")
        if other:
            note += f" {other['name']} ({self.parent(other)}) is at the same address."
        body = {"status": config.NEEDS_REVIEW, "note": add_note(account, note)}
        reason = (f"{account['name']} ({crm_address(account)}) sits under Bellhaven in the CRM but is not among the "
                  f"{self.n_locations} communities on Bellhaven's website, so we flag it Needs Review with a note "
                  f"instead of deleting it or guessing what happened.")
        notes = [f"Compared with all {self.n_locations} website communities: none reaches the match score "
                 f"of {config.MATCH_THRESHOLD}."]
        if closest:
            points, loc = closest
            notes.append(f"Closest website community: {loc['name']} ({site_address(loc)}), score {points}.")
        return self.proposal(
            "not_on_website", account["account_id"], f"Flag {account['name']}: not on the website", reason,
            actions=[patch(account, body)], target={"status": config.NEEDS_REVIEW, "not_on_website": True},
            expected={account["account_id"]: {"status": account.get("status") or "", "parent_id": account.get("parent_id") or ""}},
            table=self.table(("CRM now", "crm", account), ("After approval", "crm", {**account, **body})),
            notes=notes)

    # --- shared pieces --------------------------------------------------------------------
    def proposal(self, kind, subject, title, reason, actions, target, expected, table,
                 signals=(), notes=(), score=None):
        return {"key": proposal_key(kind, subject, target), "kind": kind, "subject": subject,
                "title": title, "reason": reason, "score": score, "actions": actions, "expected": expected,
                "evidence": {"table": table, "signals": list(signals), "notes": list(notes)}}

    def new_account_body(self, loc, note):
        # care_type takes the website's first care offering: on the 31 locations already in the
        # CRM, the existing care_type equals that first offering every time.
        offerings = loc["care_offerings"]
        return {"name": loc["name"], "parent_id": self.bellhaven_id,
                "billing_street": loc["street"], "billing_city": loc["city"],
                "billing_state": loc["state"], "billing_zip": loc["zip"],
                "care_type": config.CARE_TYPE_MAP.get(offerings[0], offerings[0]) if offerings else "",
                "phone": loc["phone"], "status": config.ACTIVE, "note": note}

    def parent(self, account):
        name = self.names.get(account.get("parent_id") or "")
        return name.replace(" (Parent Account)", "") if name else "no parent company"

    def under(self, account):
        return f"still under {self.parent(account)}" if account.get("parent_id") else "not linked to any parent company"

    def billing(self, account, ar_label="AR"):
        return f"{money(account.get('lifetime_revenue'))} revenue, {money(account.get('outstanding_ar'))} {ar_label}"

    def matched_by(self, match):
        if match["evidence"]["street"]:
            return "the CRM account at that street address"
        return "the CRM account with that name in the same zip"

    def sop_note(self, account, decision, why):
        return (f"SOP check: lifetime_revenue {money(account.get('lifetime_revenue'))}, outstanding_ar "
                f"{money(account.get('outstanding_ar'))}: {why}, so {SOP_OUTCOME[decision]}.")

    def why_kept(self, loc, keep, drop):
        k = survivor_rank(loc, keep, self.bellhaven_id, self.contact_counts)
        d = survivor_rank(loc, drop, self.bellhaven_id, self.contact_counts)
        if k[0] != d[0]:
            return "it has billing history and this copy doesn't"
        if k[1] != d[1]:
            return f"more of its data already matches the website ({-k[1]} of 5 fields vs {-d[1]})"
        if k[2] != d[2]:
            return f"it has more contacts ({-k[2]} vs {-d[2]})"
        if k[3] != d[3]:
            return f"it is the closer match (score {-k[3]} vs {-d[3]})"
        return "the copies tie on everything else, so the lower account id is kept"

    def signals(self, loc, match):
        ev, account = match["evidence"], match["account"]
        tick = {True: "✓", False: "✗"}
        admin = loc.get("administrator", "")
        has_admin = bool(admin) and (account["account_id"], normalize_text(admin)) in self.contact_names
        same_phone = bool(normalize_phone(loc.get("phone"))) and same_value("phone", account.get("phone"), loc.get("phone"))
        return [f"same street {tick[ev['street']]}", f"same zip {tick[ev['zip']]}",
                f"same city/state {tick[ev['city_state']]}", f"name {ev['name']}% similar",
                f"same phone {tick[same_phone]}",
                f"administrator {admin or '?'} is a contact here {tick[has_admin]}"]

    ROWS = [("Name", "name"), ("Street", "street"), ("City / State / Zip", "place"), ("Care", "care"),
            ("Phone", "phone"), ("Parent", "parent"), ("Status", "status"), ("Revenue / AR", "billing"),
            ("chow_current_account", "chow"), ("duplicate_of_account", "dup"), ("Note", "note")]

    def table(self, *columns, compare=(-2, -1)):
        """Side-by-side table. columns = (header, 'site' or 'crm', record). A row is marked
        changed when the two compared columns ("now" and "after approval") differ."""
        rows = []
        for label, row in self.ROWS:
            cells = [self.cell(row, kind, record) for _, kind, record in columns]
            if any(cells):
                changed = bool(compare) and cells[compare[0]] != cells[compare[1]]
                rows.append({"label": label, "cells": cells, "changed": changed})
        return {"columns": [header for header, _, _ in columns], "rows": rows}

    def cell(self, row, kind, record):
        if kind == "site":
            return {"name": record["name"], "street": record["street"],
                    "place": f"{record['city']}, {record['state']} {record['zip']}",
                    "care": ", ".join(record["care_offerings"]), "phone": record["phone"],
                    "parent": "Bellhaven (it's on their website)"}.get(row, "")
        values = {"name": record.get("name"), "street": record.get("billing_street"),
                  "place": f"{record.get('billing_city') or ''}, {record.get('billing_state') or ''} "
                           f"{record.get('billing_zip') or ''}".strip(" ,"),
                  "care": record.get("care_type"), "phone": record.get("phone"), "parent": self.parent(record),
                  "status": record.get("status"), "billing": self.billing(record),
                  "chow": record.get("chow_current_account"), "dup": record.get("duplicate_of_account"),
                  "note": record.get("note")}
        return str(values.get(row) or "")
