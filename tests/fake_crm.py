"""An in-memory CRM with the same methods as crm.CRM, so review tests never touch the real API."""
import requests

BLANK_ACCOUNT = {"parent_name": "", "care_type": "", "status": "Active", "phone": "", "lifetime_revenue": 0,
                 "outstanding_ar": 0, "chow_current_account": "", "duplicate_of_account": "", "note": ""}


class FakeCRM:
    def __init__(self, accounts):
        self.accounts = {a["account_id"]: dict(a) for a in accounts}
        self.sent = []             # every write received, in order: (method, path, body)
        self.fail_write = {}       # write number -> (status_code, body) to answer instead
        self.lose_answer_on = None  # write number that goes through but whose answer never arrives

    def list_accounts(self, q=None, **filters):
        rows = [dict(a) for a in self.accounts.values()]
        return [a for a in rows if q.lower() in a["name"].lower()] if q else rows

    def list_contacts(self):
        return []

    def get_account(self, account_id):
        if account_id not in self.accounts:
            raise requests.HTTPError("404 Account not found")
        return dict(self.accounts[account_id])

    def write(self, method, path, body):
        self.sent.append((method, path, body))
        number = len(self.sent)
        if number in self.fail_write:
            return self.fail_write[number]
        if method == "POST":
            new_id = f"NEW{number}"
            self.accounts[new_id] = {**BLANK_ACCOUNT, **body, "account_id": new_id, "created_by_candidate": True}
            result = dict(self.accounts[new_id])
        else:
            account_id = path.rsplit("/", 1)[-1]
            self.accounts[account_id].update(body)
            result = dict(self.accounts[account_id])
        if number == self.lose_answer_on:
            raise requests.ConnectionError("connection dropped before the answer arrived")
        return (201 if method == "POST" else 200), result
