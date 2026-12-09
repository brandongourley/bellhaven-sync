"""The review app. Start it with  python app.py  and open http://127.0.0.1:5000

  /          the review queue: each waiting proposal with its evidence, Approve and Reject
  /matched   every website location and the CRM account it matched (incl. the ones already correct)
  /history   every decision, a Reopen button for rejections, and the log of every API write

It runs on this computer only. Approve is the only path to a CRM write (via review.py).
"""
import json
import secrets

from flask import Flask, flash, g, redirect, render_template, request, url_for

import config
import db
import review
from classify import KIND_LABELS
from crm import CRM

app = Flask(__name__)
app.secret_key = secrets.token_hex(16)  # only signs the one-off messages after a click


def get_db():
    if "db" not in g:
        g.db = db.connect(app.config.get("DB_PATH"))
    return g.db


@app.teardown_appcontext
def close_db(error):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def get_crm():
    if "CRM" not in app.config:  # tests put a fake CRM here
        app.config["CRM"] = CRM()
    return app.config["CRM"]


@app.template_filter("pretty")
def pretty(value):
    return json.dumps(value, indent=2, ensure_ascii=False)


@app.context_processor
def page_globals():
    return {"counts": db.status_counts(get_db()), "threshold": config.MATCH_THRESHOLD,
            "kind_labels": KIND_LABELS}


# --- pages ----------------------------------------------------------------------------------------
@app.route("/")
def queue():
    conn = get_db()
    waiting = db.proposals_with_status(conn, *db.WAITING)
    groups = [(label, [p for p in waiting if p["kind"] == kind]) for kind, label in KIND_LABELS.items()]
    attempts = {p["key"]: db.api_log(conn, p["key"]) for p in waiting if p["status"] == "failed"}
    return render_template("queue.html", groups=[g for g in groups if g[1]], attempts=attempts)


@app.route("/matched")
def matched():
    rows = sorted(db.latest_locations(get_db()), key=lambda r: (r["status"], r["data"]["name"]))
    return render_template("matched.html", rows=rows)


@app.route("/history")
def history():
    conn = get_db()
    events = db.history(conn)
    reopenable, seen = set(), set()
    for event in events:  # newest first: offer Reopen on the latest rejection of a still-rejected proposal
        if event["action"] == "rejected" and event["status"] == "rejected" and event["proposal_key"] not in seen:
            reopenable.add(event["id"])
        seen.add(event["proposal_key"])
    decided = db.proposals_with_status(conn, "approved", "rejected")
    return render_template("history.html", events=events, reopenable=reopenable, decided=decided,
                           log=list(reversed(db.api_log(conn))))


# --- decisions (each one a POST, then back to the page it came from) ------------------------------
@app.post("/proposals/<key>/approve")
def approve(key):
    ok, message = review.approve(get_db(), get_crm(), key, request.form.get("comment", "").strip())
    flash(message, "ok" if ok else "error")
    return redirect(url_for("queue"))


@app.post("/proposals/<key>/reject")
def reject(key):
    ok, message = review.reject(get_db(), key, request.form.get("comment", "").strip())
    flash(message, "ok" if ok else "error")
    return redirect(url_for("queue"))


@app.post("/proposals/<key>/reopen")
def reopen(key):
    ok, message = review.reopen(get_db(), key, request.form.get("comment", "").strip())
    flash(message, "ok" if ok else "error")
    return redirect(url_for("history"))


if __name__ == "__main__":
    get_crm()  # stop now, not at the first click, if CRM_TOKEN is missing
    with app.app_context():
        review.recover_interrupted(get_db())
    app.run(host="127.0.0.1", port=5000)
