"""Approve, reject and reopen, against an in-memory CRM."""
import pytest

import app as review_app
import db
import review
import run
from fake_crm import FakeCRM
from fixtures import BELLHAVEN, OTHER, account, location, parent_accounts

TIFFIN = location("tiffin", "Bellhaven of Tiffin", "45 St Lawrence Dr", "Tiffin", "OH", "44883")
OLD_TIFFIN = account("T1", "Bellhaven of Tiffin", "45 St Lawrence Dr", "Tiffin", "OH", "44883",
                     parent=OTHER, revenue=84000, ar=12400)


@pytest.fixture
def env(tmp_path):
    path = tmp_path / "test.db"
    conn = db.connect(path)
    crm = FakeCRM(parent_accounts() + [OLD_TIFFIN])
    run.sync(conn, [TIFFIN], crm.list_accounts(), [])
    key = conn.execute("SELECT key FROM proposals WHERE kind = 'chow_new_account'").fetchone()[0]
    return conn, crm, key, path


def created_accounts(crm):
    return [a for a in crm.accounts.values() if a.get("created_by_candidate")]


def test_approving_a_chow_creates_the_new_account_then_links_the_old_one(env):
    conn, crm, key, _ = env
    ok, _ = review.approve(conn, crm, key, "billing history stays on T1")
    assert ok
    assert [(method, path) for method, path, _ in crm.sent] == [("POST", "/accounts"), ("PATCH", "/accounts/T1")]
    [new] = created_accounts(crm)
    assert new["parent_id"] == BELLHAVEN and new["name"] == "Bellhaven of Tiffin"
    changed = {field for field, value in OLD_TIFFIN.items() if crm.accounts["T1"][field] != value}
    assert changed == {"chow_current_account"}  # the ONLY change to the protected account
    assert crm.accounts["T1"]["chow_current_account"] == new["account_id"]
    assert db.get_proposal(conn, key)["status"] == "approved"
    assert [entry["ok"] for entry in db.api_log(conn, key)] == [1, 1]

    again = run.sync(conn, [TIFFIN], crm.list_accounts(), [])  # the next daily run
    assert again["waiting"] == 0 and all("new" not in c for c in again["by_kind"].values())


def test_nothing_is_written_if_the_crm_changed_since_proposing(env):
    conn, crm, key, _ = env
    crm.accounts["T1"]["parent_id"] = "SOMEONE-ELSE"
    ok, message = review.approve(conn, crm, key)
    assert not ok and "changed" in message
    assert crm.sent == []
    assert db.get_proposal(conn, key)["status"] == "obsolete"
    assert db.history(conn)[0]["action"] == "blocked"


def test_a_failed_step_is_retried_without_resending_the_steps_before_it(env):
    conn, crm, key, _ = env
    crm.fail_write[2] = (422, {"detail": "invalid chow_current_account"})
    ok, message = review.approve(conn, crm, key)
    assert not ok and "422" in message
    assert db.get_proposal(conn, key)["status"] == "failed"

    ok, _ = review.approve(conn, crm, key)
    assert ok
    assert [method for method, _, _ in crm.sent] == ["POST", "PATCH", "PATCH"]  # the POST was not repeated
    assert len(created_accounts(crm)) == 1


def test_a_lost_answer_never_creates_the_account_twice(env):
    conn, crm, key, _ = env
    crm.lose_answer_on = 1  # the POST goes through, but its answer never arrives
    ok, _ = review.approve(conn, crm, key)
    assert not ok
    ok, _ = review.approve(conn, crm, key)
    assert ok
    [new] = created_accounts(crm)
    assert crm.accounts["T1"]["chow_current_account"] == new["account_id"]
    assert [method for method, _, _ in crm.sent] == ["POST", "PATCH"]


def test_a_second_approve_click_is_refused(env):
    conn, crm, key, _ = env
    assert review.approve(conn, crm, key)[0]
    ok, message = review.approve(conn, crm, key)
    assert not ok and "isn't waiting" in message
    assert len(crm.sent) == 2


def test_reject_records_the_decision_and_reopen_reverses_it(env):
    conn, crm, key, _ = env
    assert review.reject(conn, key, "check with billing first")[0]
    assert run.sync(conn, [TIFFIN], crm.list_accounts(), [])["waiting"] == 0  # not proposed again
    assert review.reopen(conn, key, "billing confirmed")[0]
    assert db.get_proposal(conn, key)["status"] == "pending"
    assert [(e["action"], e["comment"]) for e in db.history(conn)] == [
        ("reopened", "billing confirmed"), ("rejected", "check with billing first")]
    assert crm.sent == []  # rejecting and reopening never write to the CRM
    assert not review.reopen(conn, key)[0]  # only a rejected proposal can be reopened


def test_an_interrupted_approval_can_be_finished(env):
    conn, crm, key, _ = env
    db.move(conn, key, db.WAITING, "applying")  # as if the app closed mid-approval
    review.recover_interrupted(conn)
    assert db.get_proposal(conn, key)["status"] == "failed"
    assert review.approve(conn, crm, key)[0]


def test_the_app_shows_evidence_and_takes_decisions(env):
    conn, crm, key, path = env
    review_app.app.config.update(TESTING=True, CRM=crm, DB_PATH=str(path))
    client = review_app.app.test_client()

    page = client.get("/").get_data(as_text=True)
    assert "CHOW: new Bellhaven account for Bellhaven of Tiffin" in page
    assert "$84,000 revenue" in page and "POST /api/v1/accounts" in page

    client.post(f"/proposals/{key}/reject", data={"comment": "demo"})
    history = client.get("/history").get_data(as_text=True)
    assert "rejected" in history and "Reopen" in history

    client.post(f"/proposals/{key}/reopen")
    client.post(f"/proposals/{key}/approve")
    assert db.get_proposal(conn, key)["status"] == "approved"
    assert "landed" in client.get("/history").get_data(as_text=True)
    assert "Bellhaven of Tiffin" in client.get("/matched").get_data(as_text=True)
