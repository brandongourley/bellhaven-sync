import pytest

from sop import NEEDS_REVIEW, NEW_ACCOUNT, REPARENT, chow_decision


@pytest.mark.parametrize("revenue, ar, expected", [
    (84000, 12400, NEW_ACCOUNT),  # revenue history AND open AR: keep old, create new (Tiffin)
    (47000, 0, REPARENT),         # revenue history, no AR: move directly (Lima)
    (0, 0, REPARENT),             # no revenue, no AR: move directly (Zanesville)
    (0, 500, NEEDS_REVIEW),       # open AR but never billed: odd, so a person decides
])
def test_the_four_revenue_and_ar_combinations(revenue, ar, expected):
    assert chow_decision(revenue, ar)[0] == expected


@pytest.mark.parametrize("revenue, ar", [
    (None, 0), (0, None), (None, None),  # missing
    ("", 0), ("84000", 12400),           # blank, or text instead of a number
    (True, 1),                           # a yes/no flag is not an amount
    (float("nan"), 0),                   # not a number
    (-100, 0), (100, -5),                # negative
])
def test_missing_or_unreadable_values_go_to_needs_review(revenue, ar):
    assert chow_decision(revenue, ar)[0] == NEEDS_REVIEW


def test_decimal_amounts_follow_the_same_rules():
    assert chow_decision(51250.50, 3800.0)[0] == NEW_ACCOUNT
    assert chow_decision(0.0, 0.0)[0] == REPARENT


def test_every_decision_says_why():
    for revenue, ar in [(1, 1), (1, 0), (0, 0), (0, 1), (None, 1)]:
        decision, why = chow_decision(revenue, ar)
        assert isinstance(why, str) and why
