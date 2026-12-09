"""Running the pipeline again must never re-propose a decided change or duplicate a proposal."""
import pytest

import db
import run
from fixtures import BELLHAVEN, OTHER, account, location, parent_accounts

LOCATIONS = [
    location("lima", "Bellhaven Crossings of Lima", "3115 N Cole St", "Lima", "OH", "45801"),
    location("ashtabula", "Bellhaven of Ashtabula", "3156 W Prospect Rd", "Ashtabula", "OH", "44004"),
    location("batavia", "Bellhaven of Batavia", "2000 Hospital Dr", "Batavia", "OH", "45103"),
]


def crm_accounts():
    return parent_accounts() + [
        account("L1", "Bellhaven Crossings of Lima", "3115 N Cole St", "Lima", "OH", "45801", parent=OTHER, revenue=47000),
        account("A1", "Bellhaven of Ashtabula", "PO Box 517", "Ashtabula", "OH", "44004"),
    ]


@pytest.fixture
def conn(tmp_path):
    return db.connect(tmp_path / "test.db")


def sync(conn, accounts=None):
    return run.sync(conn, LOCATIONS, accounts or crm_accounts(), [])


def count(conn):
    return conn.execute("SELECT COUNT(*) FROM proposals").fetchone()[0]


def by_kind(conn, kind):
    return conn.execute("SELECT * FROM proposals WHERE kind = ?", (kind,)).fetchone()


def test_running_twice_creates_no_duplicate_proposals(conn):
    first = sync(conn)
    assert first["by_kind"]["reparent"] == {"new": 1}
    assert count(conn) == 3  # reparent Lima, fix Ashtabula's street, create Batavia
    second = sync(conn)
    assert count(conn) == 3
    assert all("new" not in counts for counts in second["by_kind"].values())
    assert second["waiting"] == 3


def test_a_rejected_proposal_is_never_proposed_again(conn):
    sync(conn)
    key = by_kind(conn, "update")["key"]
    assert db.move(conn, key, db.WAITING, "rejected")
    summary = sync(conn)
    assert db.get_proposal(conn, key)["status"] == "rejected"
    assert summary["by_kind"]["update"] == {"decided": 1}
    assert summary["waiting"] == 2


def test_an_applied_change_is_not_proposed_again(conn):
    sync(conn)
    key = by_kind(conn, "reparent")["key"]
    db.move(conn, key, db.WAITING, "approved")
    accounts = crm_accounts()
    accounts[2]["parent_id"] = BELLHAVEN  # what the CRM looks like after the approved write
    summary = sync(conn, accounts)
    assert summary["by_kind"]["reparent"] == {}  # nothing left to propose: the CRM already agrees
    assert count(conn) == 3


def test_a_change_made_by_hand_retires_the_waiting_proposal(conn):
    sync(conn)
    accounts = crm_accounts()
    accounts[3]["billing_street"] = "3156 West Prospect Road"  # someone fixed it directly in the CRM
    summary = sync(conn, accounts)
    assert summary["obsoleted"] == 1
    assert by_kind(conn, "update")["status"] == "obsolete"
    sync(conn)  # the CRM goes back to the old street: the same proposal (same key) is waiting again
    assert by_kind(conn, "update")["status"] == "pending"
    assert count(conn) == 3


def test_the_scrape_guard_stops_a_run_that_lost_most_communities():
    with pytest.raises(SystemExit):
        run.check_scrape([], 35)
    with pytest.raises(SystemExit):
        run.check_scrape(LOCATIONS, 35)
    run.check_scrape(LOCATIONS * 10, 35)  # 30 of 35 is fine
