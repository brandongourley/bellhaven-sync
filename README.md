# Bellhaven → CRM sync

Keeps the CRM's Bellhaven Senior Living accounts in line with Bellhaven's public website. It scrapes
every community, links each one to its CRM account, and proposes the fixes the CRM needs, each with
its evidence and the exact API calls. **Nothing is written to the CRM until a person approves the
change** in a small local review app. Re-runs are safe: a decided change is never proposed again.

## Setup

Python 3.12, three runtime libraries (requests, beautifulsoup4, flask) plus python-dotenv and pytest.

```
python -m venv .venv
.venv\Scripts\activate            # Windows   (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt
copy .env.example .env            # macOS/Linux: cp .env.example .env
```

Then paste your CRM token after `CRM_TOKEN=` in `.env`. `.env` is in `.gitignore`: the token never
goes into code, commits or this README.

## How to run

| Step | Command | What it does |
|---|---|---|
| 1 | `python run.py` | Scrapes the site, reads the CRM, stores proposals in `bellhaven.db`, prints counts per type. **Read-only.** |
| 2 | `python app.py`, then open http://127.0.0.1:5000 | Review queue: approve or reject each proposal. The History page has Reopen and the full API log. |
| 3 | `python verify.py` | Re-reads the CRM and prints a pass/fail report (also saved as `verify_report.md`). |
| – | `python -m pytest` | 61 tests (SOP, normalization, matching traps, re-runs, approvals, verification). |

The first run on the real data:

```
Run 1: 35 communities on the website, 121 CRM accounts (Bellhaven parent 0015QAPLGS3FVYEEEM)
   16 locations matched: already correct
   15 locations matched: changes proposed
    4 locations not in the CRM: create

  Proposals by type                                             new  waiting  decided
  Change of ownership: keep the old account, create a new one     2        0        0
  Change of ownership: link to the new owner's account            1        0        0
  Move under Bellhaven                                            4        0        0
  Can't apply the SOP: flag for review                            0        0        0
  Update name or address                                         11        0        0
  New location: create the account                                4        0        0
  Duplicate: retire the extra copy                                7        0        0
  No longer on the website: flag for review                       2        0        0
  Total                                                          31        0        0
```

Running it a second time proposes nothing new (all 31 show as "waiting").

## How matching works

1. **Scrape** (`scraper.py`). The directory is paginated: the scraper follows the "Next" link rather
   than counting pages, because asking for a page past the end quietly repeats the last one. It also
   reads the homepage, because one community (Bellhaven Meadows of Findlay) is linked only from a
   notice there. That gives 35 communities: name, address, care offerings, administrator, phone.
2. **Normalize** (`normalize.py`), for comparing only (the CRM always gets the website's own text).
   Street words become one spelling (Street/St, Northwest/N.W./NW, Pike/Pk, Suite/Ste/#), punctuation
   and case are ignored, and zips are cut to 5 digits.
3. **Score** every website location against every CRM account (`matching.py`), out of 100:
   same street 40, same zip 20, same city/state 10, plus name similarity × 30. **Match at 55.**
   The address carries 70 points, so a rebranded facility still matches at its address (Riverbend
   Manor Care Center → Bellhaven of Chagrin Falls scores 73). A same-name facility elsewhere can't
   match on its name alone (Amberly Manor in Colorado Springs scores 30; Union Square Senior Living,
   same zip but another street, scores 49). On this data the weakest true match is 60 (Ashtabula,
   whose billing address is a PO box) and the strongest non-match is 49.
4. **Duplicates.** Each account goes to the location it scores highest on. When several accounts match
   one location at the same street, one is kept: the one with billing history, then the one with more
   data already right (parent, name, street, zip, phone), then more contacts, a higher score, the
   lowest id.
5. **Evidence.** Every proposal stores its score, the signals behind it (street, zip, city, name %,
   phone, and whether the website's administrator is a contact on the account) and one plain-English
   sentence a sales rep can read, naming the website data, the CRM data and why the change is needed.

## What gets proposed, and why

| Kind | When | API calls |
|---|---|---|
| Move under Bellhaven | wrong parent, and the SOP allows a direct move | `PATCH parent_id` |
| Change of ownership: new account | wrong parent, revenue history **and** open AR | `POST` new account, then `PATCH chow_current_account` on the old one |
| Change of ownership: link | a protected Bellhaven account whose facility the new owner already has in the CRM | `PATCH chow_current_account` |
| Can't apply the SOP | wrong parent, but billing data is missing, unreadable, or AR without revenue | `PATCH status` = Needs Review + note |
| Update name or address | name, street, city, state or zip differs from the website | `PATCH` the differing fields only |
| New location | on the website, no CRM account matches | `POST` under Bellhaven |
| Duplicate | an extra copy of a facility | `PATCH duplicate_of_account` + Inactive (Needs Review if it has open AR) + note |
| Not on the website | under Bellhaven and Active, but not on the website | `PATCH status` = Needs Review + note |

## Change of ownership (CHOW) and duplicates

The SOP is one small, fully tested function: `sop.chow_decision(lifetime_revenue, outstanding_ar)`.

- **Revenue > 0 and AR > 0:** the old account is protected. One proposal holds two calls: create a new
  account under Bellhaven with the website's data, then set the old account's `chow_current_account` to
  the new id. That is the only change to the old account: no rename, no address fix, no status change.
  (Tiffin: $84,000 revenue, $12,400 AR. Marietta: $51,250, $3,800.)
- **Otherwise** (no revenue history, or no outstanding AR): re-parent the existing account directly
  (Findlay, Lima, Zanesville, Kettering).
- **Anything odd goes to a person:** missing, non-numeric or negative amounts, and AR without
  revenue, become Needs Review with a note instead of a guess.

Where we interpreted the SOP:

- **Sandusky is linked, not recreated.** The SOP says to create a new account under the new parent,
  but Millstone already has an account at the same address, so creating another would make a
  duplicate. We only set `chow_current_account` on the protected Bellhaven account.
- **AR without revenue goes to Needs Review.** Read literally, the SOP would re-parent it (no revenue
  history), but money owed on an account that was never billed is a data problem billing should check
  before anything moves.

Duplicates follow the CRM convention (no merge, no delete): the extra copy gets `duplicate_of_account`
pointing at the kept copy and becomes Inactive, or Needs Review if it still has open AR. Accounts under
Bellhaven that the website doesn't list (Alliance, Coldwater) are flagged Needs Review with a note,
never deleted or inactivated on absence alone.

## Nothing writes without approval

- `run.py` and `verify.py` only read. `review.py` is the only module that calls the CRM's `write()`,
  and only after a click on Approve.
- An approval first claims the proposal in one database step, so a double click can't send twice.
  It then re-reads the accounts the proposal was built on: if any changed, nothing is written and
  the proposal is set aside for the next run to re-check.
- Every request is logged with its response and the account before and after. Each field is read
  back to confirm it landed as sent.
- If a step fails, the approval stops. Approving again resumes without re-sending the steps that
  already went through. A `POST` whose answer got lost is found and reused, never sent twice.

## Re-runs are safe

- **Stable keys.** A proposal's key is a hash of its kind, its account (or website location) and its
  target values, never note text or dates. The same change gets the same key on every run.
- **Two guards.** Keys already approved or rejected are skipped. And proposals come from the CRM's
  current state, so once a change is applied the gap is gone and nothing is proposed. Accounts retired
  by an approval (a marked duplicate, or an old account with `chow_current_account` set) are left out
  of matching.
- Waiting proposals that a run no longer produces (someone fixed the CRM by hand) are set aside as
  obsolete; if they're needed again, they come back with the same key.
- A rejected proposal can be **reopened** from the History page, and that is logged too.
- If a scrape finds no communities, or 20% fewer than last time, the run stops without proposing
  anything, so a site redesign can't flag every account as "not on the website".

## Daily schedule

**GitHub Actions:** `.github/workflows/daily.yml` runs the tests and `run.py` every day at 11:00 UTC
(and on demand). Add the token as a repository secret named `CRM_TOKEN`. `bellhaven.db` is carried
between runs in the Actions cache. The review app keeps its own copy on the reviewer's computer, so the
Actions run works as a daily monitor: what changed, what's waiting, and a loud failure if the site or
API breaks.

**cron**, on the computer that runs the review app, so both share one `bellhaven.db`:

```
0 6 * * * cd /path/to/bellhaven-crm-sync && .venv/bin/python run.py >> run.log 2>&1
```

Windows equivalent:
`schtasks /Create /SC DAILY /ST 06:00 /TN "Bellhaven CRM sync" /TR "C:\path\to\bellhaven-crm-sync\.venv\Scripts\python.exe C:\path\to\bellhaven-crm-sync\run.py"`

Keep `bellhaven.db`: it holds the decisions, the API log and the first run's snapshot that
`verify.py` compares against.

## What I'd build next

- **One shared memory** for the scheduler and the reviewer: move `bellhaven.db` to a small hosted
  Postgres, or host the review app (with a login) next to the scheduler, and post the daily summary to
  Slack.
- **Phones and contacts.** 17 of the 31 matched accounts have a different phone from the website. I
  left phones alone because the brief scoped updates to name and address, and a CRM phone can be a
  billing line. Adding `"phone"` to `UPDATE_FIELDS` turns it on. Next: propose the website's
  administrator as a contact, and move contacts off retired duplicates.
- **Bulk approve** for low-risk, high-confidence kinds (for example renames scoring 95+), still with
  one log entry per change.
- **Undo** for an approved change: the log already holds the "before" values to write back.

## How I used AI tools

_To be written by me._

## File guide (and where to change things)

| File | What it does |
|---|---|
| `config.py` | Every setting: URLs, the Bellhaven parent's name, **match weights and threshold**, fields kept in sync, care-type mapping |
| `scraper.py` | Website → list of locations. **Add a scraped field** in `parse_community` |
| `normalize.py` | Address/name/zip/phone normalization and `same_value` (how a field is compared) |
| `crm.py` | API client: paged reads, plus the single `write()` method |
| `sop.py` | The CHOW SOP decision |
| `matching.py` | Scoring, best-match assignment, duplicate survivor choice |
| `classify.py` | Matches → proposals: the decision flow (`build_proposals`), the reason sentences and API calls. **Change a classification rule here** |
| `db.py` | SQLite tables and the re-run rules (`upsert_proposals`) |
| `run.py` | The daily read-only pipeline |
| `review.py` | Approve / reject / reopen: the only code that writes |
| `app.py`, `templates/` | The review app (Flask, plain HTML) |
| `verify.py` | The post-approval pass/fail report |
| `tests/` | pytest suite, with an in-memory fake CRM |
| `.github/workflows/daily.yml` | The daily schedule |
