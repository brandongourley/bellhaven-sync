"""A small client for the CRM API.

The pipeline (run.py) and verify.py only read. Writes go through write(), which is called
from exactly one place: review.py, after a person clicks Approve.
"""
import requests

import config


class CRM:
    def __init__(self, token=None):
        token = token or config.CRM_TOKEN
        if not token:
            raise SystemExit("CRM_TOKEN is missing. Copy .env.example to .env and paste your token.")
        self.session = requests.Session()
        self.session.headers["Authorization"] = f"Bearer {token}"

    # --- reads ------------------------------------------------------------------------
    def _get(self, path, **params):
        response = self.session.get(config.API_URL + path, params=params, timeout=30)
        response.raise_for_status()
        return response.json()

    def _list_all(self, path, **filters):
        """Every row, 100 per page, until the API's `total` is reached."""
        rows, page = [], 1
        while True:
            data = self._get(path, page=page, page_size=100, **filters)
            rows += data["data"]
            if not data["data"] or len(rows) >= data["total"]:
                return rows
            page += 1

    def list_accounts(self, **filters):
        """All accounts. Filters the API supports: q (name search), city, state, zip, street, parent_id."""
        return self._list_all("/accounts", **filters)

    def list_contacts(self):
        return self._list_all("/contacts")

    def get_account(self, account_id):
        return self._get(f"/accounts/{account_id}")

    # --- writes (only ever called by review.py after approval) ------------------------
    def write(self, method, path, body):
        """Send a POST or PATCH. Returns (status_code, response_json) instead of raising,
        so the review app can log a failure exactly like a success."""
        response = self.session.request(method, config.API_URL + path, json=body, timeout=30)
        try:
            payload = response.json()
        except ValueError:
            payload = {"raw": response.text}
        return response.status_code, payload
