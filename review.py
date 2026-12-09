"""Approve, reject and reopen proposals. This is the ONLY code that writes to the CRM.

Approving a proposal:
  1. claims it (pending/failed -> applying) in one database step, so a double click can't send twice;
  2. re-reads the accounts it was built on; if any of them changed, it writes nothing and sets the
     proposal aside (the next run re-checks it against fresh data);
  3. sends its API calls in order, logging each request and response, and the account before and after;
  4. reads every account back after writing and checks each field landed exactly as sent.
If a step fails, it stops there (status: failed). Approving again resumes: steps that already went
through are never sent twice.
"""
import requests

import db
from classify import CREATED_ID
from normalize import normalize_street, normalize_zip


def approve(conn, crm, key, comment=""):
    """Returns (ok, message) for the review app to show."""
    if not db.move(conn, key, db.WAITING, "applying"):
        return False, "Not applied: this proposal isn't waiting for approval any more."
    proposal = db.get_proposal(conn, key)

    changed = what_changed(crm, proposal["expected"])
    if changed:
        db.move(conn, key, ["applying"], "obsolete")
        db.add_history(conn, key, "blocked", f"Nothing written: the CRM changed since this was proposed "
                                             f"({changed}). The next run re-checks it.")
        return False, f"Not applied: the CRM changed since this was proposed ({changed})."

    done = db.completed_steps(conn, key)
    created_id = None
    for step, action in enumerate(proposal["actions"], start=1):
        if step in done:  # went through on an earlier attempt: never send it twice
            if action["method"] == "POST":
                created_id = account_id_of(done[step]["response"])
            continue
        ok, new_id, problem = send(conn, crm, key, step, action, created_id)
        if not ok:
            db.move(conn, key, ["applying"], "failed")
            db.add_history(conn, key, "failed", f"Step {step}: {problem}")
            return False, f"Step {step} failed: {problem}. Nothing after it was sent; approve again to retry."
        created_id = new_id or created_id

    db.move(conn, key, ["applying"], "approved", comment)
    db.add_history(conn, key, "approved", comment)
    return True, f"Applied: {proposal['title']}."


def reject(conn, key, comment=""):
    if not db.move(conn, key, db.WAITING, "rejected", comment):
        return False, "Not rejected: this proposal isn't waiting for a decision."
    db.add_history(conn, key, "rejected", comment)
    return True, "Rejected. It won't be proposed again unless you reopen it from the History page."


def reopen(conn, key, comment=""):
    """Reverse a rejection: back to the review queue (and logged in the history)."""
    if not db.move(conn, key, ["rejected"], "pending", comment):
        return False, "Only a rejected proposal can be reopened."
    db.add_history(conn, key, "reopened", comment)
    return True, "Reopened: it is back in the review queue."


def recover_interrupted(conn):
    """An approval cut off mid-way (app closed or crashed) is left 'applying'. Mark it failed so
    it can be approved again; the steps that already went through won't be sent twice."""
    for p in db.proposals_with_status(conn, "applying"):
        db.move(conn, p["key"], ["applying"], "failed")
        db.add_history(conn, p["key"], "failed", "The approval was interrupted; approve again to finish it.")


# --- one API call --------------------------------------------------------------------------------
def send(conn, crm, key, step, action, created_id):
    """Send one logged write. Returns (ok, id of an account it created, problem)."""
    method, path = action["method"], action["path"]
    body = {field: created_id if value == CREATED_ID else value for field, value in action["body"].items()}

    if method == "POST":
        earlier = find_created(crm, body)
        if earlier:  # an earlier attempt created it but the answer got lost: don't make a second one
            db.log_write(conn, key, step, method, path, body, None, None, None, earlier, ok=True,
                         note="Not sent again: reused the account this tool already created for this facility.")
            return True, earlier["account_id"], None

    account_id = path.rsplit("/", 1)[-1] if method == "PATCH" else None
    before = read(crm, account_id) if account_id else None
    try:
        status_code, response = crm.write(method, path, body)
    except requests.RequestException as error:
        status_code, response = None, {"error": str(error)}
    accepted = status_code is not None and 200 <= status_code < 300
    if accepted and method == "POST":
        account_id = account_id_of(response) or (find_created(crm, body) or {}).get("account_id")
    after = read(crm, account_id) if accepted and account_id else None
    missing = [field for field, value in body.items() if after is not None and not same(after.get(field), value)]
    ok = accepted and after is not None and not missing
    db.log_write(conn, key, step, method, path, body, status_code, response, before, after, ok=ok,
                 note=f"Did not land as sent: {', '.join(missing)}" if missing else None)

    if not accepted:
        return False, None, f"the CRM answered {status_code or 'nothing'}: {response}"
    if after is None:
        return False, None, "the CRM accepted it, but the account could not be read back to check it"
    if missing:
        return False, None, f"the CRM accepted it, but these fields read back differently: {', '.join(missing)}"
    return True, account_id if method == "POST" else None, None


def what_changed(crm, expected):
    """Compare the values a proposal was built on with the CRM now. Empty if nothing changed."""
    changes = []
    for account_id, fields in expected.items():
        current = read(crm, account_id)
        if current is None:
            changes.append(f"{account_id} could not be read")
            continue
        for field, value in fields.items():
            if not same(current.get(field), value):
                changes.append(f"{account_id} {field} is now '{current.get(field) or ''}', was '{value}'")
    return "; ".join(changes)


def find_created(crm, body):
    """An account this tool already created for the same facility (same name search, parent,
    street and zip), or None."""
    try:
        candidates = crm.list_accounts(q=body["name"])
    except requests.RequestException:
        return None
    for account in candidates:
        if (account.get("created_by_candidate") and account.get("parent_id") == body.get("parent_id")
                and normalize_street(account.get("billing_street")) == normalize_street(body.get("billing_street"))
                and normalize_zip(account.get("billing_zip")) == normalize_zip(body.get("billing_zip"))):
            return account
    return None


def read(crm, account_id):
    try:
        return crm.get_account(account_id)
    except requests.RequestException:
        return None


def account_id_of(response):
    if not isinstance(response, dict):
        return None
    record = response["data"] if isinstance(response.get("data"), dict) else response
    return record.get("account_id") or record.get("id")


def same(a, b):
    """Equal once missing values count as empty: the CRM uses "" for blank fields."""
    return str("" if a is None else a).strip() == str("" if b is None else b).strip()
