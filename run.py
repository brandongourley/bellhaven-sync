"""The daily pipeline: scrape the website, read the CRM, store proposals for review.

    python run.py

It only reads. Nothing reaches the CRM until a person approves it in the review app (app.py).
Running it again is safe: decided proposals are never proposed again (see db.upsert_proposals).
"""
import sys
from collections import Counter

import db
from classify import KIND_LABELS, build_proposals
from crm import CRM
from matching import find_bellhaven_id
from scraper import scrape_locations


def main():
    sys.stdout.reconfigure(errors="replace")  # a Windows console can't print every character
    conn = db.connect()
    locations = scrape_locations()
    check_scrape(locations, db.last_location_count(conn))
    crm = CRM()
    summary = sync(conn, locations, crm.list_accounts(), crm.list_contacts())
    print(format_summary(summary))


def check_scrape(locations, previous_count):
    """Stop before proposing anything if the scrape looks broken: a site redesign that hides
    the communities would otherwise flag every Bellhaven account as 'not on the website'."""
    if not locations or (previous_count and len(locations) < 0.8 * previous_count):
        raise SystemExit(f"The website gave {len(locations)} communities (the last run found {previous_count}). "
                         "Stopping without proposing anything: check the scraper.")


def sync(conn, locations, accounts, contacts):
    """Everything after the reads: classify, then store. Returns a summary. No CRM writes."""
    bellhaven_id = find_bellhaven_id(accounts)
    run_id = db.start_run(conn)
    db.save_snapshot(conn, run_id, accounts)
    result = build_proposals(locations, accounts, contacts, bellhaven_id)
    db.save_locations(conn, run_id, result["locations"])
    outcome, obsoleted = db.upsert_proposals(conn, run_id, result["proposals"])

    by_kind = {kind: Counter() for kind in KIND_LABELS}
    for p in result["proposals"]:
        by_kind[p["kind"]][outcome[p["key"]]] += 1
    summary = {
        "run_id": run_id, "communities": len(locations), "accounts": len(accounts), "bellhaven_id": bellhaven_id,
        "locations": dict(Counter(r["status"].split(" (")[0] for r in result["locations"])),
        "by_kind": {kind: dict(counts) for kind, counts in by_kind.items()},
        "obsoleted": obsoleted, "waiting": len(db.proposals_with_status(conn, *db.WAITING)),
    }
    db.finish_run(conn, run_id, summary)
    return summary


def format_summary(s):
    lines = [f"Run {s['run_id']}: {s['communities']} communities on the website, {s['accounts']} CRM accounts "
             f"(Bellhaven parent {s['bellhaven_id']})", ""]
    lines += [f"  {count:3} locations {status}" for status, count in sorted(s["locations"].items())]
    lines += ["", f"  {'Proposals by type':60} {'new':>4} {'waiting':>8} {'decided':>8}"]
    for kind, label in KIND_LABELS.items():
        c = s["by_kind"][kind]
        lines.append(f"  {label:60} {c.get('new', 0):4} {c.get('waiting', 0):8} {c.get('decided', 0):8}")
    totals = Counter()
    for counts in s["by_kind"].values():
        totals.update(counts)
    lines.append(f"  {'Total':60} {totals['new']:4} {totals['waiting']:8} {totals['decided']:8}")
    lines += ["", "  new = first proposed this run; waiting = proposed before, still not decided;",
              "  decided = already approved or rejected, so not proposed again.",
              f"  {s['obsoleted']} earlier proposals are no longer needed and were set aside (obsolete).", "",
              f"{s['waiting']} proposals are waiting for review. Nothing was written to the CRM.",
              "Review them with:  python app.py  (then open http://127.0.0.1:5000)"]
    return "\n".join(lines)


if __name__ == "__main__":
    main()
