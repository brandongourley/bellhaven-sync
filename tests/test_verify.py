"""verify.py passes when the CRM matches what was approved, and catches anything else."""
import pytest

import db
import review
import run
import verify
from fake_crm import FakeCRM
from fixtures import OTHER, account, location, parent_accounts

LOCATIONS = [
    location("tiffin", "Bellhaven of Tiffin", "45 St Lawrence Dr", "Tiffin", "OH", "44883"),
    location("erie", "Bellhaven Shores of Erie", "4930 W Lake Rd", "Erie", "PA", "16505"),
    location("ashtabula", "Bellhaven of Ashtabula", "3156 W Prospect Rd", "Ashtabula", "OH", "44004"),
]
ACCOUNTS = parent_accounts() + [
    account("T1", "Bellhaven of Tiffin", "45 St Lawrence Dr", "Tiffin", "OH", "44883", parent=OTHER,
            revenue=84000, ar=12400),
    account("E1", "Bellhaven Shores of Erie", "4930 W Lake Rd", "Erie", "PA", "16505"),
    account("E2", "Harborview Shores of Erie", "4930 W Lake Road", "Erie", "PA", "16505", parent=OTHER),
    account("A1", "Bellhaven of Ashtabula", "PO Box 517", "Ashtabula", "OH", "44004"),
]


@pytest.fixture
def approved_all(tmp_path):
    conn = db.connect(tmp_path / "test.db")
    crm = FakeCRM(ACCOUNTS)
    run.sync(conn, LOCATIONS, crm.list_accounts(), [])
    for p in db.proposals_with_status(conn, *db.WAITING):
        assert review.approve(conn, crm, p["key"])[0]
    return conn, crm


def results(conn, crm):
    return [c["result"] for c in verify.verify(conn, crm.list_accounts())]


def test_everything_passes_after_the_approvals(approved_all):
    conn, crm = approved_all
    assert results(conn, crm) == ["PASS", "PASS", "PASS", "PASS", "OK", "OK"]


def test_an_edit_to_a_protected_account_fails_checks_2_and_4(approved_all):
    conn, crm = approved_all
    crm.accounts["T1"]["name"] = "Renamed by someone"
    assert results(conn, crm)[:4] == ["PASS", "FAIL", "PASS", "FAIL"]


def test_an_unapproved_write_fails_check_4(approved_all):
    conn, crm = approved_all
    crm.accounts["A1"]["status"] = "Inactive"
    assert results(conn, crm)[3] == "FAIL"


def test_a_duplicate_brought_back_fails_check_3(approved_all):
    conn, crm = approved_all
    crm.accounts["E2"]["status"] = "Active"
    assert results(conn, crm)[2] == "FAIL"


def test_unfinished_reviews_show_up_as_notes_not_failures(tmp_path):
    conn = db.connect(tmp_path / "test.db")
    crm = FakeCRM(ACCOUNTS)
    run.sync(conn, LOCATIONS, crm.list_accounts(), [])
    assert results(conn, crm) == ["PASS", "PASS", "PASS", "PASS", "NOTE", "NOTE"]
    report = verify.format_report(verify.verify(conn, crm.list_accounts()), len(ACCOUNTS))
    assert "Result: PASS" in report and "0 of 3 website communities" in report
