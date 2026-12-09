"""Check that the CRM ended up exactly as approved. Run it after reviewing:

    python verify.py

It re-reads every CRM account (read-only) and compares it with two records in bellhaven.db: the CRM
as the first run saw it (the baseline, before any approval) and the log of every write the review
app sent. Checks:
  1. every approved change landed exactly as proposed;
  2. CHOW-protected old accounts are unchanged except chow_current_account;
  3. every duplicate copy is Inactive (Needs Review if it had open AR) with duplicate_of_account set;
  4. no unapproved change was written: every difference from the baseline matches a logged write,
     and every new account was created by one.
Two information lines follow (website coverage, review queue). Prints the report, saves it as
verify_report.md, and exits with 1 if a check failed.
"""
import sys
from collections import Counter
from datetime import datetime, timezone

import config
import db
from classify import SITE_FIELD
from crm import CRM
from matching import find_bellhaven_id, is_current, match_all
from normalize import same_value
from review import same

IGNORED = {"updated_at"}  # the server stamps this on every write


def main():
    sys.stdout.reconfigure(errors="replace")
    conn = db.connect()
    accounts = CRM().list_accounts()
    report = format_report(verify(conn, accounts), len(accounts))
    print(report)
    config.VERIFY_REPORT.write_text(report, encoding="utf-8")
    print(f"(saved as {config.VERIFY_REPORT.name})")
    sys.exit(1 if "Result: FAIL" in report else 0)


def verify(conn, accounts):
    now = {a["account_id"]: a for a in accounts}
    baseline = db.baseline_snapshot(conn)
    if not baseline:
        return [check("Baseline", False, "no baseline yet: run python run.py before approving anything", [])]
    writes = [entry for entry in db.api_log(conn) if entry["ok"]]
    expected, created = replay(writes)
    approved = db.proposals_with_status(conn, "approved")
    return [
        landed(conn, approved, now, expected),
        chow_protected(approved, now, baseline),
        duplicates(approved, now),
        no_unapproved(now, baseline, expected, created),
        website_coverage(conn, accounts),
        review_queue(conn),
    ]


def account_of(entry):
    """The account a logged write touched: the created one for a POST, the one in the path for a PATCH."""
    return entry["after"]["account_id"] if entry["method"] == "POST" else entry["path"].rsplit("/", 1)[-1]


def replay(writes):
    """Replay the logged writes in order: what the CRM should hold now, {account_id: {field: value}},
    and the set of accounts they created."""
    expected, created = {}, set()
    for entry in writes:
        account_id = account_of(entry)
        if entry["method"] == "POST":
            created.add(account_id)
        expected.setdefault(account_id, {}).update(entry["request"])
    return expected, created


def check(title, passed, summary, problems, info=False):
    result = ("OK" if passed else "NOTE") if info else ("PASS" if passed else "FAIL")
    return {"title": title, "result": result, "summary": summary, "problems": problems}


# --- the four checks ---------------------------------------------------------------------------------
def landed(conn, approved, now, expected):
    problems, writes = [], 0
    for p in approved:
        steps = db.completed_steps(conn, p["key"])
        if len(steps) != len(p["actions"]):
            problems.append(f"{p['title']}: only {len(steps)} of {len(p['actions'])} steps went through")
        for entry in steps.values():
            writes += 1
            account_id = account_of(entry)
            current = now.get(account_id)
            if current is None:
                problems.append(f"{p['title']}: account {account_id} is missing from the CRM")
                continue
            for field in entry["request"]:
                if not same(current.get(field), expected[account_id][field]):
                    problems.append(f"{p['title']}: {account_id} {field} is '{current.get(field)}', "
                                    f"approved '{expected[account_id][field]}'")
    for p in db.proposals_with_status(conn, "failed"):
        problems.append(f"{p['title']}: approved but not finished; approve it again in the review app")
    return check("Every approved change landed exactly as proposed", not problems,
                 f"{len(approved)} approved proposals, {writes} writes checked field by field", problems)


def chow_protected(approved, now, baseline):
    problems, protected = [], [p for p in approved if p["kind"] in ("chow_new_account", "chow_link")]
    for p in protected:
        old_id = p["subject"]
        before, current = baseline.get(old_id), now.get(old_id)
        if before is None or current is None:
            problems.append(f"{old_id}: missing from the baseline or the CRM")
            continue
        changed = [field for field in before if field not in IGNORED | {"chow_current_account"}
                   and not same(before.get(field), current.get(field))]
        if changed:
            problems.append(f"{old_id} ({before['name']}): {', '.join(changed)} changed")
        link = current.get("chow_current_account")
        if not link or link not in now:
            problems.append(f"{old_id} ({before['name']}): chow_current_account '{link}' is not an existing account")
    names = ", ".join(f"{p['subject']} -> {now.get(p['subject'], {}).get('chow_current_account')}" for p in protected)
    return check("CHOW-protected old accounts are unchanged except chow_current_account", not problems,
                 f"{len(protected)} protected accounts compared with the baseline, field by field"
                 + (f" ({names})" if names else ""), problems)


def duplicates(approved, now):
    problems, copies = [], [p for p in approved if p["kind"] == "duplicate"]
    for p in copies:
        body, copy = p["actions"][0]["body"], now.get(p["subject"], {})
        survivor = now.get(body["duplicate_of_account"])
        if copy.get("duplicate_of_account") != body["duplicate_of_account"]:
            problems.append(f"{p['subject']}: duplicate_of_account is '{copy.get('duplicate_of_account')}'")
        if copy.get("status") != body["status"]:
            problems.append(f"{p['subject']}: status is '{copy.get('status')}', approved '{body['status']}'")
        if survivor is None or not is_current(survivor):
            problems.append(f"{p['subject']}: the kept copy {body['duplicate_of_account']} is missing or retired itself")
    statuses = Counter(now.get(p["subject"], {}).get("status") for p in copies)
    return check("Every duplicate copy is Inactive (Needs Review if it had open AR) with duplicate_of_account set",
                 not problems, f"{len(copies)} copies: " + (", ".join(f"{n} {s}" for s, n in statuses.items()) or "none"),
                 problems)


def no_unapproved(now, baseline, expected, created):
    problems, changed = [], 0
    for account_id, current in now.items():
        before = baseline.get(account_id)
        if before is None:
            if account_id not in created:
                problems.append(f"{account_id} ({current.get('name')}) was created, but not by an approved write")
            continue
        allowed = expected.get(account_id, {})
        diffs = [field for field in current if field not in IGNORED and not same(before.get(field), current.get(field))]
        changed += bool(diffs)
        for field in diffs:
            if field == "parent_name" and "parent_id" in allowed:
                continue  # the CRM fills this in from parent_id
            if field not in allowed or not same(current.get(field), allowed[field]):
                problems.append(f"{account_id} ({current.get('name')}): {field} changed from "
                                f"'{before.get(field)}' to '{current.get(field)}' without an approved write")
    problems += [f"{account_id} ({before.get('name')}) is missing from the CRM"
                 for account_id, before in baseline.items() if account_id not in now]
    return check("No unapproved changes were written", not problems,
                 f"{changed} accounts differ from the baseline and {len(created & now.keys())} were created; "
                 "every difference matches an approved write", problems)


# --- information ----------------------------------------------------------------------------------
def website_coverage(conn, accounts):
    locations = [row["data"] for row in db.latest_locations(conn)]
    bellhaven_id = find_bellhaven_id(accounts)
    gaps, claimed = [], set()
    for result in match_all(locations, accounts, bellhaven_id):
        loc, primary = result["location"], result["primary"]
        if primary is None:
            gaps.append(f"{loc['name']}: no CRM account yet")
            continue
        account = primary["account"]
        claimed |= {account["account_id"]} | {d["account"]["account_id"] for d in result["duplicates"]}
        wrong = [] if account.get("parent_id") == bellhaven_id else ["not under Bellhaven"]
        wrong += [f"{SITE_FIELD[f]} differs" for f in config.UPDATE_FIELDS
                  if not same_value(f, account.get(f), loc[SITE_FIELD[f]])]
        copies = len(result["duplicates"])
        if copies:
            wrong.append(f"{copies} duplicate {'copy' if copies == 1 else 'copies'} still current")
        if wrong:
            gaps.append(f"{loc['name']} ({account['account_id']}): {'; '.join(wrong)}")
    unlisted = [a for a in accounts if a.get("parent_id") == bellhaven_id and a.get("status") == config.ACTIVE
                and is_current(a) and a["account_id"] not in claimed]
    unlisted_notes = [f"{a['name']} ({a['account_id']}) is under Bellhaven and Active but not on the website"
                      for a in unlisted]
    return check("Website coverage", not gaps and not unlisted,
                 f"{len(locations) - len(gaps)} of {len(locations)} website communities have one current Bellhaven "
                 f"account with the website's name and address; {len(unlisted)} unlisted Bellhaven accounts "
                 "still Active", gaps + unlisted_notes, info=True)


def review_queue(conn):
    counts = db.status_counts(conn)
    waiting = counts.get("pending", 0) + counts.get("failed", 0)
    summary = (f"{waiting} waiting, {counts.get('approved', 0)} approved, {counts.get('rejected', 0)} rejected, "
               f"{counts.get('obsolete', 0)} obsolete")
    return check("Review queue", waiting == 0, summary, [], info=True)


def format_report(checks, n_accounts):
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = ["# Verification report", "",
             f"Checked {stamp}: {n_accounts} CRM accounts read back and compared with the first run's snapshot "
             "and the log of approved writes.", ""]
    for number, c in enumerate(checks, start=1):
        lines.append(f"- **{c['result']}** {number}. {c['title']}: {c['summary']}.")
        lines += [f"  - {problem}" for problem in c["problems"][:40]]
        if len(c["problems"]) > 40:
            lines.append(f"  - ... and {len(c['problems']) - 40} more")
    failed = any(c["result"] == "FAIL" for c in checks)
    lines += ["", f"**Result: {'FAIL' if failed else 'PASS'}**"]
    return "\n".join(lines)


if __name__ == "__main__":
    main()
