"""Every setting in one place. To tune matching or change what gets compared, start here."""
import os
from pathlib import Path

from dotenv import load_dotenv

HERE = Path(__file__).parent
load_dotenv(HERE / ".env")  # puts CRM_TOKEN from .env into the environment

# --- Where things live --------------------------------------------------------------
SITE_URL = "https://analyst-assessment-production.up.railway.app"
API_URL = SITE_URL + "/api/v1"
CRM_TOKEN = os.environ.get("CRM_TOKEN", "")  # never hard-code the token
DB_PATH = os.environ.get("BELLHAVEN_DB", str(HERE / "bellhaven.db"))
VERIFY_REPORT = HERE / "verify_report.md"

# --- The parent company every website location belongs under -----------------------
# Looked up by this exact name on every run; the run stops if it finds zero or several.
BELLHAVEN_PARENT_NAME = "Bellhaven Senior Living (Parent Account)"

# --- Matching -----------------------------------------------------------------------
# A website location and a CRM account get a score from 0 to 100 for "same facility".
# The address is worth 70 points, so a rebranded facility (new name, same address) still
# matches, while a look-alike name somewhere else can't reach the threshold on its name.
WEIGHTS = {"street": 40, "zip": 20, "city_state": 10, "name": 30}
MATCH_THRESHOLD = 55  # on the real data: weakest true match 60, strongest look-alike 48.8
NEAR_MISS_SCORE = 25  # non-matches scoring at least this are shown as evidence ("closest was...")

# --- What we keep in sync with the website ------------------------------------------
# Each field listed here is compared (ignoring formatting); a difference becomes an
# "update" proposal. Adding "phone" here also compares phone numbers.
UPDATE_FIELDS = ["name", "billing_street", "billing_city", "billing_state", "billing_zip"]

# Website care offering -> the CRM's care_type words (used when we create an account).
CARE_TYPE_MAP = {
    "Assisted Living": "Assisted Living",
    "Memory Support": "Memory Care",
    "Short-Term Rehabilitation & Nursing": "Skilled Nursing",
}

# --- Statuses the CRM accepts -------------------------------------------------------
ACTIVE, INACTIVE, NEEDS_REVIEW = "Active", "Inactive", "Needs Review"
