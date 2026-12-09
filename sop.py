"""The CHOW (change of ownership) SOP as one small function.

Before an account moves to a different parent company, check its billing:
  - revenue history AND outstanding AR > 0: billing needs the old account preserved, so keep
    it exactly as it is, create a new account under the new parent, and set the old account's
    chow_current_account to the new account's id;
  - otherwise (no revenue history, or no outstanding AR): re-parent the account directly.

One interpretation of ours: anything we can't read cleanly (missing, non-numeric or negative
amounts, or open AR with no revenue history) goes to a person as Needs Review instead of a guess.
"""
import math

REPARENT = "reparent"          # move the existing account to the new parent
NEW_ACCOUNT = "new_account"    # keep the old account, create a new one, link them
NEEDS_REVIEW = "needs_review"  # the data doesn't let us apply the SOP safely


def as_number(value):
    """The value if it is a real number, else None (missing, blank, text, True/False, NaN)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    return value


def chow_decision(lifetime_revenue, outstanding_ar):
    """Decide how to move an account to a different parent. Returns (decision, why)."""
    revenue, ar = as_number(lifetime_revenue), as_number(outstanding_ar)
    if revenue is None or ar is None:
        return NEEDS_REVIEW, "its revenue or AR value is missing"
    if revenue < 0 or ar < 0:
        return NEEDS_REVIEW, "its revenue or AR value is negative"
    if ar > 0 and revenue == 0:
        # The SOP's literal text would re-parent this (no revenue history), but money owed on
        # an account that was never billed is a data problem billing should look at first.
        return NEEDS_REVIEW, "it has open AR but no revenue history"
    if revenue > 0 and ar > 0:
        return NEW_ACCOUNT, "it has revenue history and open AR"
    if revenue == 0:
        return REPARENT, "it has no revenue history"
    return REPARENT, "it has no outstanding AR"
