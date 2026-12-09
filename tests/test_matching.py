"""The traps found in the real data, each as a tiny example."""
import datetime

import classify
from fixtures import BELLHAVEN, OTHER, account, location, run


def only(result, kind=None):
    proposals = [p for p in result["proposals"] if kind is None or p["kind"] == kind]
    assert len(proposals) == 1, [p["title"] for p in result["proposals"]]
    return proposals[0]


# --- matching ---------------------------------------------------------------------------------
def test_same_address_with_a_new_name_is_a_rename_not_a_new_account():
    loc = location("chagrin", "Bellhaven of Chagrin Falls", "150 River St", "Chagrin Falls", "OH", "44022")
    acct = account("A1", "Riverbend Manor Care Center", "150 River Street", "Chagrin Falls", "OH", "44022")
    p = only(run([loc], [acct]))
    assert p["kind"] == "update"
    assert p["actions"] == [{"method": "PATCH", "path": "/accounts/A1", "body": {"name": "Bellhaven of Chagrin Falls"}}]


def test_same_name_in_another_state_is_not_a_match():
    loc = location("amberly", "Amberly Manor", "4390 Darrow Rd", "Hudson", "OH", "44236")
    lookalike = account("A2", "Amberly Manor", "918 S Nevada Ave", "Colorado Springs", "CO", "80903", parent=OTHER)
    p = only(run([loc], [lookalike]))
    assert p["kind"] == "new_location"
    assert p["actions"][0]["method"] == "POST" and p["actions"][0]["body"]["parent_id"] == BELLHAVEN
    assert "Colorado Springs" in p["reason"]  # the look-alike is named as evidence


def test_similar_name_in_the_same_zip_on_another_street_is_not_a_match():
    loc = location("union", "Bellhaven at Union Square", "118 Union Square Dr", "New Albany", "OH", "43054")
    nearby = account("A3", "Union Square Senior Living", "240 Market St", "New Albany", "OH", "43054", parent=OTHER)
    assert only(run([loc], [nearby]))["kind"] == "new_location"


def test_po_box_billing_address_still_matches_on_name_and_zip():
    loc = location("ashtabula", "Bellhaven of Ashtabula", "3156 W Prospect Rd", "Ashtabula", "OH", "44004")
    acct = account("A4", "Bellhaven of Ashtabula", "PO Box 517", "Ashtabula", "OH", "44004")
    p = only(run([loc], [acct]))
    assert p["actions"][0]["body"] == {"billing_street": "3156 W Prospect Rd"}
    assert p["score"] == 60


def test_transposed_zip_matches_on_street_and_gets_fixed():
    loc = location("portsmouth", "Bellhaven of Portsmouth", "2222 Gallia St", "Portsmouth", "OH", "45662")
    acct = account("A5", "Bellhaven of Portsmouth", "2222 Gallia Street", "Portsmouth", "OH", "45626")
    assert only(run([loc], [acct]))["actions"][0]["body"] == {"billing_zip": "45662"}


def test_formatting_differences_alone_propose_nothing():
    loc = location("toledo", "Bellhaven Woods of Toledo", "4850 NW Sylvania Ave", "Toledo", "OH", "43623")
    acct = account("A6", "Bellhaven Woods of Toledo", "4850 Northwest Sylvania Avenue", "TOLEDO", "OH", "43623-0001")
    assert run([loc], [acct])["proposals"] == []


# --- the CHOW SOP inside classification --------------------------------------------------------
def test_wrong_parent_follows_the_chow_sop():
    lima = location("lima", "Bellhaven Crossings of Lima", "3115 N Cole St", "Lima", "OH", "45801")
    tiffin = location("tiffin", "Bellhaven of Tiffin", "45 St Lawrence Dr", "Tiffin", "OH", "44883")
    no_ar = account("L1", "Bellhaven Crossings of Lima", "3115 N Cole St", "Lima", "OH", "45801",
                    parent=OTHER, revenue=47000, ar=0)
    billed = account("T1", "Bellhaven of Tiffin", "45 St Lawrence Dr", "Tiffin", "OH", "44883",
                     parent=OTHER, revenue=84000, ar=12400)
    result = run([lima, tiffin], [no_ar, billed])

    move = only(result, "reparent")
    assert move["actions"] == [{"method": "PATCH", "path": "/accounts/L1", "body": {"parent_id": BELLHAVEN}}]

    chow = only(result, "chow_new_account")
    create, link = chow["actions"]
    assert create["method"] == "POST" and create["body"]["parent_id"] == BELLHAVEN
    assert link == {"method": "PATCH", "path": "/accounts/T1", "body": {"chow_current_account": "{created_id}"}}


def test_a_protected_old_account_gets_no_other_edits():
    loc = location("marietta", "Bellhaven of Marietta", "805 Colegate Dr", "Marietta", "OH", "45750")
    old = account("M1", "Cedar Trail of Marietta", "805 Colegate Drive", "Marietta", "OH", "45750",
                  parent=OTHER, revenue=51250, ar=3800)
    proposals = run([loc], [old])["proposals"]
    assert [p["kind"] for p in proposals] == ["chow_new_account"]  # no rename of the old account
    old_account_edits = [a["body"] for a in proposals[0]["actions"] if a["path"] == "/accounts/M1"]
    assert old_account_edits == [{"chow_current_account": "{created_id}"}]
    assert proposals[0]["actions"][0]["body"]["name"] == "Bellhaven of Marietta"  # the NEW account gets the website name


def test_open_ar_without_revenue_is_flagged_not_moved():
    loc = location("xenia", "Bellhaven of Xenia", "1 Main St", "Xenia", "OH", "45385")
    acct = account("X1", "Bellhaven of Xenia", "1 Main St", "Xenia", "OH", "45385", parent=OTHER, revenue=0, ar=500)
    p = only(run([loc], [acct]))
    assert p["kind"] == "needs_review"
    assert p["actions"][0]["body"]["status"] == "Needs Review"
    assert "parent_id" not in p["actions"][0]["body"]


# --- duplicates ---------------------------------------------------------------------------------
def test_duplicate_keeps_the_copy_with_billing_history():
    loc = location("owosso", "Bellhaven of Owosso", "1120 W Main St", "Owosso", "MI", "48867")
    clean = account("B1", "Bellhaven of Owosso", "1120 W Main St", "Owosso", "MI", "48867")
    billed = account("B2", "Owosso Care", "1120 West Main Street", "Owosso", "MI", "48867", revenue=1000)
    dup = only(run([loc], [clean, billed]), "duplicate")
    assert dup["subject"] == "B1"
    assert dup["actions"][0]["body"]["duplicate_of_account"] == "B2"
    assert dup["actions"][0]["body"]["status"] == "Inactive"


def test_otherwise_the_copy_with_more_correct_data_survives():
    loc = location("erie", "Bellhaven Shores of Erie", "4930 W Lake Rd", "Erie", "PA", "16505")
    stale = account("E1", "Harborview Shores of Erie", "4930 West Lake Road", "Erie", "PA", "16505", parent=OTHER)
    right = account("E2", "Bellhaven Shores of Erie", "4930 W Lake Rd", "Erie", "PA", "16505")
    dup = only(run([loc], [stale, right]), "duplicate")
    assert dup["subject"] == "E1" and dup["actions"][0]["body"]["duplicate_of_account"] == "E2"


def test_duplicate_with_open_ar_goes_to_needs_review_not_inactive():
    loc = location("erie", "Bellhaven Shores of Erie", "4930 W Lake Rd", "Erie", "PA", "16505")
    keep = account("E1", "Bellhaven Shores of Erie", "4930 W Lake Rd", "Erie", "PA", "16505", revenue=5000)
    owes = account("E2", "Harborview Shores of Erie", "4930 W Lake Rd", "Erie", "PA", "16505", parent=OTHER, ar=750)
    body = only(run([loc], [keep, owes]), "duplicate")["actions"][0]["body"]
    assert body["duplicate_of_account"] == "E1" and body["status"] == "Needs Review"


def test_retired_accounts_are_ignored():
    loc = location("erie", "Bellhaven Shores of Erie", "4930 W Lake Rd", "Erie", "PA", "16505")
    keep = account("E1", "Bellhaven Shores of Erie", "4930 W Lake Rd", "Erie", "PA", "16505")
    retired = account("E2", "Harborview Shores of Erie", "4930 W Lake Rd", "Erie", "PA", "16505",
                      duplicate_of_account="E1", status="Inactive")
    assert run([loc], [keep, retired])["proposals"] == []


# --- accounts under Bellhaven that the website doesn't list --------------------------------------
def test_missing_from_the_website_is_flagged_not_deleted():
    goshen = location("goshen", "Bellhaven of Goshen", "1 Elm St", "Goshen", "IN", "46526")
    gone = account("C1", "Bellhaven of Coldwater", "90 N Michigan Ave", "Coldwater", "MI", "49036")
    p = [p for p in run([goshen], [gone])["proposals"] if p["subject"] == "C1"][0]
    assert p["kind"] == "not_on_website"
    assert p["actions"][0]["body"]["status"] == "Needs Review"


def test_sold_facility_with_billing_is_linked_to_the_new_owners_account():
    goshen = location("goshen", "Bellhaven of Goshen", "1 Elm St", "Goshen", "IN", "46526")
    old = account("S1", "Bellhaven of Sandusky", "2715 Columbus Ave", "Sandusky", "OH", "44870",
                  revenue=130000, ar=5200)
    buyer = account("S2", "Millstone Care of Sandusky", "2715 Columbus Avenue", "Sandusky", "OH", "44870", parent=OTHER)
    p = [p for p in run([goshen], [old, buyer])["proposals"] if p["subject"] == "S1"][0]
    assert p["kind"] == "chow_link"
    assert p["actions"] == [{"method": "PATCH", "path": "/accounts/S1", "body": {"chow_current_account": "S2"}}]


# --- proposal keys -------------------------------------------------------------------------------
def test_keys_ignore_dates_and_note_wording(monkeypatch):
    goshen = location("goshen", "Bellhaven of Goshen", "1 Elm St", "Goshen", "IN", "46526")
    gone = account("C1", "Bellhaven of Coldwater", "90 N Michigan Ave", "Coldwater", "MI", "49036")
    today = sorted(p["key"] for p in run([goshen], [gone])["proposals"])

    class NextYear:
        @staticmethod
        def today():
            return datetime.date(2027, 12, 9)

    monkeypatch.setattr(classify, "date", NextYear)  # notes now carry a different date
    assert sorted(p["key"] for p in run([goshen], [gone])["proposals"]) == today
