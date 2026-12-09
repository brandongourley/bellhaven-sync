"""SQLite storage. bellhaven.db is the memory between runs: how a re-run knows what was decided.

Tables: runs, crm_snapshots (every account as each run read it), locations (what each run
scraped and matched), proposals (one row per change, keyed by its stable hash), history (every
decision) and api_log (every write sent to the CRM, with its response).
"""
import json
import sqlite3
from datetime import datetime, timezone

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    summary TEXT
);
CREATE TABLE IF NOT EXISTS crm_snapshots (
    run_id INTEGER NOT NULL,
    account_id TEXT NOT NULL,
    data TEXT NOT NULL,
    PRIMARY KEY (run_id, account_id)
);
CREATE TABLE IF NOT EXISTS locations (
    run_id INTEGER NOT NULL,
    slug TEXT NOT NULL,
    data TEXT NOT NULL,
    account_id TEXT,
    account_name TEXT,
    score REAL,
    status TEXT,
    PRIMARY KEY (run_id, slug)
);
CREATE TABLE IF NOT EXISTS proposals (
    key TEXT PRIMARY KEY,      -- hash of kind + subject + target values: the same change gets the same key
    kind TEXT NOT NULL,
    subject TEXT NOT NULL,
    title TEXT NOT NULL,
    reason TEXT NOT NULL,
    score REAL,
    evidence TEXT NOT NULL,
    actions TEXT NOT NULL,     -- the exact API calls an approval sends
    expected TEXT NOT NULL,    -- the CRM values it was built on, re-checked just before writing
    status TEXT NOT NULL,      -- pending, applying, approved, rejected, failed, obsolete
    first_run INTEGER NOT NULL,
    last_run INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    decided_at TEXT,
    comment TEXT
);
CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    proposal_key TEXT NOT NULL,
    action TEXT NOT NULL,      -- approved, rejected, reopened, failed, blocked
    comment TEXT,
    at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS api_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    proposal_key TEXT NOT NULL,
    step INTEGER NOT NULL,
    method TEXT NOT NULL,
    path TEXT NOT NULL,
    request TEXT NOT NULL,
    status_code INTEGER,       -- empty if the request never got an answer
    response TEXT,
    before TEXT,               -- the account just before the write
    after TEXT,                -- the account just after it
    ok INTEGER NOT NULL,       -- 1 = accepted AND read back exactly as sent
    note TEXT,
    at TEXT NOT NULL
);
"""

JSON_COLUMNS = {"evidence", "actions", "expected", "summary", "data", "request", "response", "before", "after"}
WAITING = ("pending", "failed")                   # shown in the review queue
DECIDED = ("approved", "rejected", "applying")    # never proposed again


def connect(path=None):
    conn = sqlite3.connect(path or config.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")


def decode(row):
    """A database row -> a plain dict, with the JSON columns turned back into Python."""
    record = dict(row)
    for column in JSON_COLUMNS & record.keys():
        if record[column] is not None:
            record[column] = json.loads(record[column])
    return record


# --- runs ------------------------------------------------------------------------------------
def start_run(conn):
    run_id = conn.execute("INSERT INTO runs (started_at) VALUES (?)", (now(),)).lastrowid
    conn.commit()
    return run_id


def finish_run(conn, run_id, summary):
    conn.execute("UPDATE runs SET finished_at = ?, summary = ? WHERE id = ?", (now(), json.dumps(summary), run_id))
    conn.commit()


def save_snapshot(conn, run_id, accounts):
    conn.executemany("INSERT INTO crm_snapshots VALUES (?, ?, ?)",
                     [(run_id, a["account_id"], json.dumps(a)) for a in accounts])
    conn.commit()


def save_locations(conn, run_id, rows):
    conn.executemany("INSERT INTO locations VALUES (?, ?, ?, ?, ?, ?, ?)",
                     [(run_id, r["slug"], json.dumps(r["location"]), r["account_id"], r["account_name"],
                       r["score"], r["status"]) for r in rows])
    conn.commit()


def last_location_count(conn):
    """How many website communities the latest run found (0 before the first run)."""
    return conn.execute("SELECT COUNT(*) FROM locations WHERE run_id = (SELECT MAX(run_id) FROM locations)").fetchone()[0]


def latest_locations(conn):
    rows = conn.execute("SELECT * FROM locations WHERE run_id = (SELECT MAX(run_id) FROM locations)")
    return [decode(r) for r in rows]


def baseline_snapshot(conn):
    """The CRM as the very first run saw it, before any approval: {account_id: account}."""
    rows = conn.execute("SELECT data FROM crm_snapshots WHERE run_id = (SELECT MIN(run_id) FROM crm_snapshots)")
    return {a["account_id"]: a for a in (json.loads(r["data"]) for r in rows)}


# --- proposals -------------------------------------------------------------------------------
def upsert_proposals(conn, run_id, proposals):
    """Store this run's proposals. The re-run rules live here:
      - a new key            -> inserted as pending
      - approved or rejected -> left alone: a decided change is never proposed again
      - pending or failed    -> refreshed with today's evidence
      - obsolete             -> pending again (it's needed again)
    Waiting proposals this run did NOT produce become obsolete: the CRM or the website no longer
    calls for them (for example, someone fixed the account by hand).
    Returns ({key: "new" | "waiting" | "decided"}, number made obsolete)."""
    outcome = {}
    for p in proposals:
        row = conn.execute("SELECT status FROM proposals WHERE key = ?", (p["key"],)).fetchone()
        values = (p["kind"], p["subject"], p["title"], p["reason"], p["score"], json.dumps(p["evidence"]),
                  json.dumps(p["actions"]), json.dumps(p["expected"]), run_id)
        if row is None:
            conn.execute("""INSERT INTO proposals (kind, subject, title, reason, score, evidence, actions, expected,
                            last_run, key, status, first_run, created_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)""",
                         values + (p["key"], run_id, now()))
            outcome[p["key"]] = "new"
        elif row["status"] in DECIDED:
            outcome[p["key"]] = "decided"
        else:
            status = "pending" if row["status"] == "obsolete" else row["status"]
            conn.execute("""UPDATE proposals SET kind = ?, subject = ?, title = ?, reason = ?, score = ?,
                            evidence = ?, actions = ?, expected = ?, last_run = ?, status = ? WHERE key = ?""",
                         values + (status, p["key"]))
            outcome[p["key"]] = "waiting"
    obsoleted = conn.execute("UPDATE proposals SET status = 'obsolete' WHERE status IN ('pending', 'failed') "
                             "AND last_run < ?", (run_id,)).rowcount
    conn.commit()
    return outcome, obsoleted


def get_proposal(conn, key):
    row = conn.execute("SELECT * FROM proposals WHERE key = ?", (key,)).fetchone()
    return decode(row) if row else None


def proposals_with_status(conn, *statuses):
    marks = ",".join("?" * len(statuses))
    rows = conn.execute(f"SELECT * FROM proposals WHERE status IN ({marks}) ORDER BY title", statuses)
    return [decode(r) for r in rows]


def status_counts(conn):
    return dict(conn.execute("SELECT status, COUNT(*) FROM proposals GROUP BY status").fetchall())


def move(conn, key, from_statuses, to_status, comment=None):
    """Change a proposal's status only if it is currently in from_statuses. True if it moved.
    Doing the check and the change in one UPDATE means two clicks can't both get through."""
    marks = ",".join("?" * len(from_statuses))
    decided_at = now() if to_status in ("approved", "rejected") else None
    moved = conn.execute(f"UPDATE proposals SET status = ?, decided_at = ?, comment = COALESCE(?, comment) "
                         f"WHERE key = ? AND status IN ({marks})",
                         (to_status, decided_at, comment, key, *from_statuses)).rowcount
    conn.commit()
    return moved == 1


# --- history and the API log -------------------------------------------------------------------
def add_history(conn, key, action, comment=""):
    conn.execute("INSERT INTO history (proposal_key, action, comment, at) VALUES (?, ?, ?, ?)",
                 (key, action, comment, now()))
    conn.commit()


def history(conn):
    rows = conn.execute("""SELECT h.*, p.title, p.kind, p.status FROM history h
                           JOIN proposals p ON p.key = h.proposal_key ORDER BY h.id DESC""")
    return [dict(r) for r in rows]


def log_write(conn, key, step, method, path, request, status_code, response, before, after, ok, note=None):
    conn.execute("""INSERT INTO api_log (proposal_key, step, method, path, request, status_code, response,
                    before, after, ok, note, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                 (key, step, method, path, json.dumps(request), status_code, json.dumps(response),
                  json.dumps(before), json.dumps(after), int(ok), note, now()))
    conn.commit()


def api_log(conn, key=None):
    if key:
        rows = conn.execute("SELECT * FROM api_log WHERE proposal_key = ? ORDER BY id", (key,))
    else:
        rows = conn.execute("""SELECT a.*, p.title FROM api_log a
                               JOIN proposals p ON p.key = a.proposal_key ORDER BY a.id""")
    return [decode(r) for r in rows]


def completed_steps(conn, key):
    """{step number: log entry} for the steps of this proposal that fully went through."""
    return {entry["step"]: entry for entry in api_log(conn, key) if entry["ok"]}
