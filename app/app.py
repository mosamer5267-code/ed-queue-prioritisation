"""ED Queue Assistant: multi-user web app (thesis prototype).

Nurses register and triage patients, doctors call the next patient. Each hospital has its own accounts,
staffing and queue, stored in a local SQLite file (data/ed_app.sqlite). Runs on http://127.0.0.1:5000 only.
"""
import json, os, re, secrets, sqlite3, time
from functools import wraps

import numpy as np
import pandas as pd
from flask import Flask, g, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

HERE = os.path.dirname(os.path.abspath(__file__))
import sys
sys.path.insert(0, HERE)
from edml import RANGES
from rfv_labels import LABELS
import queue_logic as QL
import scoring as S

DB_PATH = os.environ.get("ED_DB") or os.path.join(HERE, "data", "ed_app.sqlite")
os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)

app = Flask(__name__)


def _secret():
    path = os.path.join(os.path.dirname(DB_PATH), "secret.key")
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(secrets.token_hex(32))
    return open(path).read().strip()


app.secret_key = _secret()
app.config.update(SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_HTTPONLY=True, PERMANENT_SESSION_LIFETIME=12 * 3600)

SCHEMA = """
CREATE TABLE IF NOT EXISTS hospitals(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE,
  doctors INTEGER, nurses INTEGER, auto_apply INTEGER NOT NULL DEFAULT 1, created_ts REAL NOT NULL,
  quick_mode INTEGER NOT NULL DEFAULT 0, ft_staff INTEGER NOT NULL DEFAULT 0, ft_routing TEXT NOT NULL DEFAULT 'off');
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, hospital_id INTEGER NOT NULL REFERENCES hospitals(id),
  username TEXT NOT NULL, username_key TEXT NOT NULL, full_name TEXT NOT NULL,
  role TEXT NOT NULL CHECK(role IN ('nurse','doctor','head')), pw_hash TEXT NOT NULL, created_ts REAL NOT NULL,
  auto_next INTEGER NOT NULL DEFAULT 0, station TEXT NOT NULL DEFAULT 'main',
  UNIQUE(hospital_id, username_key));
CREATE TABLE IF NOT EXISTS patients(
  id INTEGER PRIMARY KEY, hospital_id INTEGER NOT NULL REFERENCES hospitals(id), number INTEGER NOT NULL,
  name TEXT, arrival_ts REAL NOT NULL, esi INTEGER NOT NULL, inputs TEXT, notable TEXT,
  risk REAL, pct REAL, flag INTEGER NOT NULL DEFAULT 0, flag_status TEXT NOT NULL DEFAULT 'pending',
  status TEXT NOT NULL DEFAULT 'waiting' CHECK(status IN ('waiting','in_consult','done','removed')),
  started_ts REAL, finished_ts REAL, doctor_id INTEGER REFERENCES users(id),
  created_by INTEGER REFERENCES users(id), demo_truth INTEGER, removed_reason TEXT, removed_ts REAL,
  pquick REAL, quick INTEGER NOT NULL DEFAULT 0, stream TEXT NOT NULL DEFAULT 'main', consult_station TEXT);
CREATE INDEX IF NOT EXISTS ix_patients_h ON patients(hospital_id, status);
CREATE TABLE IF NOT EXISTS shifts(
  id INTEGER PRIMARY KEY, hospital_id INTEGER NOT NULL REFERENCES hospitals(id), user_id INTEGER NOT NULL REFERENCES users(id),
  station TEXT NOT NULL, shift TEXT NOT NULL, start_ts REAL NOT NULL, end_ts REAL);
CREATE TABLE IF NOT EXISTS staffing_log(
  id INTEGER PRIMARY KEY, hospital_id INTEGER NOT NULL REFERENCES hospitals(id), ts REAL NOT NULL,
  doctors INTEGER NOT NULL, nurses INTEGER NOT NULL);
"""


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH, timeout=10)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys=ON")
    return g.db


@app.teardown_appcontext
def close_db(_):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def migrate(db):
    """Bring a database made by the first version of the app up to date (keeps all data)."""
    cols = {r[1] for r in db.execute("PRAGMA table_info(patients)")}
    if cols and "removed_reason" not in cols:
        db.execute("ALTER TABLE patients ADD COLUMN removed_reason TEXT")
    if cols and "removed_ts" not in cols:
        db.execute("ALTER TABLE patients ADD COLUMN removed_ts REAL")
    if cols and "pquick" not in cols:
        db.execute("ALTER TABLE patients ADD COLUMN pquick REAL")
        db.execute("ALTER TABLE patients ADD COLUMN quick INTEGER NOT NULL DEFAULT 0")
    if cols and "stream" not in cols:
        db.execute("ALTER TABLE patients ADD COLUMN stream TEXT NOT NULL DEFAULT 'main'")
        db.execute("ALTER TABLE patients ADD COLUMN consult_station TEXT")
    hcols = {r[1] for r in db.execute("PRAGMA table_info(hospitals)")}
    if hcols and "quick_mode" not in hcols:
        db.execute("ALTER TABLE hospitals ADD COLUMN quick_mode INTEGER NOT NULL DEFAULT 0")
    if hcols and "ft_staff" not in hcols:
        db.execute("ALTER TABLE hospitals ADD COLUMN ft_staff INTEGER NOT NULL DEFAULT 0")
        db.execute("ALTER TABLE hospitals ADD COLUMN ft_routing TEXT NOT NULL DEFAULT 'off'")
    ucols = {r[1] for r in db.execute("PRAGMA table_info(users)")}
    if ucols and "auto_next" not in ucols:
        db.execute("ALTER TABLE users ADD COLUMN auto_next INTEGER NOT NULL DEFAULT 0")
    if ucols and "station" not in ucols:
        db.execute("ALTER TABLE users ADD COLUMN station TEXT NOT NULL DEFAULT 'main'")
    sql = (db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='users'").fetchone() or [""])[0]
    if sql and "'head'" not in sql:      # allow the new Head of ED role
        db.execute("PRAGMA foreign_keys=OFF")
        db.execute("BEGIN")
        db.execute(sql.replace("CREATE TABLE users", "CREATE TABLE users_new", 1)
                      .replace("('nurse','doctor')", "('nurse','doctor','head')"))
        cols = ",".join(r[1] for r in db.execute("PRAGMA table_info(users)"))
        db.execute(f"INSERT INTO users_new({cols}) SELECT {cols} FROM users")
        db.execute("DROP TABLE users")
        db.execute("ALTER TABLE users_new RENAME TO users")
        db.execute("COMMIT")
        db.execute("PRAGMA foreign_keys=ON")


def init_db():
    db = sqlite3.connect(DB_PATH, isolation_level=None)
    db.execute("PRAGMA journal_mode=WAL")
    migrate(db)
    db.executescript(SCHEMA)
    db.close()


init_db()


# ------------------------------------------------------------------ helpers
def norm_key(s):
    return re.sub(r"\s+", " ", (s or "").strip()).lower()


def clean_name(s, n=80):
    return re.sub(r"\s+", " ", (s or "").strip())[:n]


def current_user():
    uid = session.get("uid")
    if not uid:
        return None
    return get_db().execute(
        "SELECT u.*, h.name AS hospital_name, h.doctors, h.nurses, h.auto_apply, h.quick_mode, h.ft_staff, h.ft_routing "
        "FROM users u JOIN hospitals h ON h.id=u.hospital_id WHERE u.id=?", (uid,)).fetchone()


def login_required(roles=None, page=False):
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            u = current_user()
            if u is None:
                session.clear()
                return redirect(url_for("login_page")) if page else (jsonify({"error": "Please sign in."}), 401)
            if roles and u["role"] not in roles:
                return jsonify({"error": f"Only {' / '.join(roles)} accounts can do this."}), 403
            g.user = u
            return fn(*a, **kw)
        return wrapper
    return deco


def row_to_patient(r):
    d = dict(r)
    d["inputs"] = json.loads(d.get("inputs") or "{}")
    d["notable"] = json.loads(d.get("notable") or "[]")
    d["flag"] = bool(d["flag"])
    d["quick"] = bool(d.get("quick") or 0)
    d["code"] = f"ED-{d['number']:04d}"
    d["label"] = d["name"] or d["code"]
    return d


def add_patient(db, hospital_id, user_id, f, name="", demo_truth=None, arrival_ts=None):
    res = S.score(f)
    if res["esi"] is None:
        raise ValueError("Choose the ESI level (1-5) assigned at triage.")
    number = db.execute("SELECT COALESCE(MAX(number),0)+1 FROM patients WHERE hospital_id=?", (hospital_id,)).fetchone()[0]
    h = db.execute("SELECT ft_routing, ft_staff FROM hospitals WHERE id=?", (hospital_id,)).fetchone()
    stream = QL.ft_route(res["esi"], res["flag"], res.get("quick"), h["ft_routing"] if h and h["ft_staff"] else "off")
    res["stream"] = stream
    keep = ["age", "sex", "ambulance", "injury", "rfv_grp", "pulse", "resp", "bpsys", "bpdias", "popct", "temp", "pain"]
    cur = db.execute(
        "INSERT INTO patients(hospital_id,number,name,arrival_ts,esi,inputs,notable,risk,pct,flag,created_by,demo_truth,pquick,quick,stream) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (hospital_id, number, clean_name(name) or None, arrival_ts or time.time(), res["esi"],
         json.dumps({k: f.get(k) for k in keep}), json.dumps(res["notable"]), res["risk"], res["pct"],
         int(res["flag"]), user_id, demo_truth, res.get("pquick"), int(res.get("quick", False)), stream))
    return cur.lastrowid, res


# ------------------------------------------------------------------ pages
@app.route("/")
@login_required(page=True)
def dashboard():
    u = g.user
    if u["doctors"] is None:
        return redirect(url_for("setup_page"))
    return render_template("home.html", user=u, role=u["role"], shifts=SHIFTS)


@app.route("/area/<area>")
@login_required(page=True)
def area_page(area):
    u = g.user
    if u["doctors"] is None:
        return redirect(url_for("setup_page"))
    if area not in ("main", "ft"):
        return redirect(url_for("dashboard"))
    return render_template("dashboard.html", user=u, role=u["role"], area=area, shifts=SHIFTS)


# ------------------------------------------------------------------ shifts
SHIFTS = {"morning": "Morning 08:00-16:00", "evening": "Evening 16:00-24:00", "night": "Night 00:00-08:00"}
STATION_NAME = {"main": "Main ED", "fasttrack": "Fast track"}


def on_shift(db, hid):
    rows = db.execute("SELECT s.*, u.full_name, u.role FROM shifts s JOIN users u ON u.id=s.user_id "
                      "WHERE s.hospital_id=? AND s.end_ts IS NULL ORDER BY s.start_ts", (hid,)).fetchall()
    return [{"user_id": r["user_id"], "name": r["full_name"], "role": r["role"], "station": r["station"],
             "shift": r["shift"], "shift_label": SHIFTS.get(r["shift"], r["shift"]), "since_ts": r["start_ts"]} for r in rows]


@app.route("/api/shift/start", methods=["POST"])
@login_required()
def api_shift_start():
    b = request.get_json(force=True); st, sh = b.get("station"), b.get("shift")
    if st not in STATION_NAME or sh not in SHIFTS:
        return jsonify({"error": "Choose an area and a shift."}), 400
    db = get_db(); now = time.time()
    db.execute("UPDATE shifts SET end_ts=? WHERE user_id=? AND end_ts IS NULL", (now, g.user["id"]))
    db.execute("INSERT INTO shifts(hospital_id,user_id,station,shift,start_ts) VALUES(?,?,?,?,?)", (g.user["hospital_id"], g.user["id"], st, sh, now))
    db.execute("UPDATE users SET station=? WHERE id=?", (st, g.user["id"]))
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/shift/end", methods=["POST"])
@login_required()
def api_shift_end():
    db = get_db()
    db.execute("UPDATE shifts SET end_ts=? WHERE user_id=? AND end_ts IS NULL", (time.time(), g.user["id"]))
    db.execute("UPDATE users SET auto_next=0 WHERE id=?", (g.user["id"],))
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/home")
@login_required()
def api_home():
    u = g.user
    if u["doctors"] is None:
        return jsonify({"error": "Hospital setup is not finished."}), 409
    db = get_db(); st = hospital_state(db, u); staff = st["on_shift"]
    def area(q, station, cap_staff, busy, label):
        return {"waiting": len(q), "longest": max([p["wait_min"] for p in q], default=None),
                "esi12": sum(p["esi"] <= 2 for p in q), "over": sum(p["over_target"] for p in q),
                "staff": [s for s in staff if s["station"] == station], "planned": cap_staff, "busy": busy, "label": label}
    c = st["capacity"]
    return jsonify({"now": time.time(), "hospital": st["hospital"], "user": st["user"], "my_shift": st["my_shift"], "shifts": SHIFTS,
                    "areas": {"main": area(st["queue"], "main", c["doctors"], c["busy"], "doctors"),
                              "ft": {**area(st["ft_queue"], "fasttrack", c["ft"]["staff"], c["ft"]["busy"], "fast-track staff"),
                                     "on": c["ft"]["on"], "routing": c["ft"]["routing"]}}})


@app.route("/overview")
@login_required(page=True)
def overview_page():
    u = g.user
    if u["doctors"] is None:
        return redirect(url_for("setup_page"))
    return render_template("overview.html", user=u, role=u["role"])


@app.route("/login")
def login_page():
    if current_user() is not None:
        return redirect(url_for("dashboard"))
    return render_template("login.html")


@app.route("/setup")
@login_required(page=True)
def setup_page():
    u = g.user
    if u["doctors"] is not None:
        return redirect(url_for("dashboard"))
    return render_template("setup.html", user=u)


@app.route("/logout", methods=["GET", "POST"])
def logout():
    uid = session.get("uid")
    if uid:                                   # a doctor who signs out must not keep receiving patients
        db = get_db(); db.execute("UPDATE users SET auto_next=0 WHERE id=?", (uid,)); db.commit()
    session.clear()
    return redirect(url_for("login_page"))


@app.route("/favicon.ico")
def favicon():
    return ("", 204)


# ------------------------------------------------------------------ auth + hospital
@app.route("/api/auth/register", methods=["POST"])
def api_register():
    b = request.get_json(force=True)
    hosp, full, uname, pw, role = clean_name(b.get("hospital"), 100), clean_name(b.get("full_name")), \
        clean_name(b.get("username"), 40), b.get("password") or "", b.get("role")
    if not hosp or not full or not uname:
        return jsonify({"error": "Hospital, full name and username are required."}), 400
    if role not in ("nurse", "doctor", "head"):
        return jsonify({"error": "Choose Nurse, Doctor or Head of ED."}), 400
    if len(pw) < 6:
        return jsonify({"error": "Password must be at least 6 characters."}), 400
    if not re.fullmatch(r"[A-Za-z0-9._-]{3,40}", uname):
        return jsonify({"error": "Username: 3-40 letters, numbers, dot, dash or underscore."}), 400
    db = get_db()
    try:
        h = db.execute("SELECT * FROM hospitals WHERE name_key=?", (norm_key(hosp),)).fetchone()
        new_hospital = h is None
        if new_hospital:
            cur = db.execute("INSERT INTO hospitals(name,name_key,created_ts) VALUES(?,?,?)",
                             (hosp, norm_key(hosp), time.time()))
            hid = cur.lastrowid
        else:
            hid = h["id"]
        cur = db.execute("INSERT INTO users(hospital_id,username,username_key,full_name,role,pw_hash,created_ts) "
                         "VALUES(?,?,?,?,?,?,?)",
                         (hid, uname, norm_key(uname), full, role, generate_password_hash(pw), time.time()))
        db.commit()
    except sqlite3.IntegrityError:
        db.rollback()
        return jsonify({"error": "That username is already taken at this hospital."}), 409
    session.clear(); session.permanent = True; session["uid"] = cur.lastrowid
    staffed = db.execute("SELECT doctors FROM hospitals WHERE id=?", (hid,)).fetchone()["doctors"] is not None
    return jsonify({"ok": True, "needs_setup": not staffed, "new_hospital": new_hospital})


@app.route("/api/auth/login", methods=["POST"])
def api_login():
    b = request.get_json(force=True)
    db = get_db()
    u = db.execute("SELECT u.*, h.doctors FROM users u JOIN hospitals h ON h.id=u.hospital_id "
                   "WHERE h.name_key=? AND u.username_key=?",
                   (norm_key(b.get("hospital")), norm_key(b.get("username")))).fetchone()
    if u is None or not check_password_hash(u["pw_hash"], b.get("password") or ""):
        return jsonify({"error": "Hospital, username or password is wrong."}), 401
    session.clear(); session.permanent = True; session["uid"] = u["id"]
    return jsonify({"ok": True, "needs_setup": u["doctors"] is None})


@app.route("/api/hospital/staffing", methods=["POST"])
@login_required()
def api_staffing():
    b = request.get_json(force=True)
    try:
        d, n = int(b.get("doctors")), int(b.get("nurses"))
    except (TypeError, ValueError):
        return jsonify({"error": "Enter whole numbers."}), 400
    if not (1 <= d <= 200 and 1 <= n <= 500):
        return jsonify({"error": "At least 1 doctor and 1 nurse are needed (doctors up to 200, nurses up to 500)."}), 400
    try:
        fs = int(b.get("ft_staff", g.user["ft_staff"] or 0))
    except (TypeError, ValueError):
        return jsonify({"error": "Fast-track staff must be a whole number."}), 400
    fr = b.get("ft_routing", g.user["ft_routing"] or "off")
    if not (0 <= fs <= 50) or fr not in QL.FT_ROUTING:
        return jsonify({"error": "Fast-track staff 0-50; routing off, esi45 or quick."}), 400
    db = get_db()
    db.execute("UPDATE hospitals SET doctors=?, nurses=?, ft_staff=?, ft_routing=? WHERE id=?", (d, n, fs, fr, g.user["hospital_id"]))
    db.execute("INSERT INTO staffing_log(hospital_id,ts,doctors,nurses) VALUES(?,?,?,?)", (g.user["hospital_id"], time.time(), d, n))
    auto_assign(db, g.user["hospital_id"])
    db.commit()
    return jsonify({"ok": True})


# ------------------------------------------------------------------ config + scoring
@app.route("/api/config")
@login_required()
def api_config():
    counts = S.DEMO["rfv_grp"].value_counts().to_dict()
    groups = sorted(LABELS, key=lambda x: -counts.get(x, 0))
    t = S.CFG["test_2022"]
    return jsonify({
        "rfv": [{"value": x, "label": LABELS[x]} for x in groups],
        "metrics": {"auroc_esi35": t["auroc_esi35"], "esi_only_auroc_esi35": t["esi_only_auroc_esi35"],
                    "caught": t["critical_esi35_caught"], "caught_ci": t["caught_ci"],
                    "flagged_share": t["flagged_share_of_esi35"], "precision": t["precision_of_flag"]},
        "service_min": QL.SERVICE_MIN, "target_min": QL.TARGET_MIN, "quick": S.QCFG, "guard_min": QL.GUARD_MIN,
        "ranges": {k: list(v) for k, v in RANGES.items()},
        "warn": {k: {kk: vv for kk, vv in w.items() if kk in ("gt", "ge", "lt", "le", "src")} for k, w in S.WARN.items()},
        "warn_sources": S.WARN_SOURCES,
    })


@app.route("/api/score", methods=["POST"])
@login_required()
def api_score():
    try:
        return jsonify(S.score(request.get_json(force=True)))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


# ------------------------------------------------------------------ queue state
def hospital_state(db, u):
    hid = u["hospital_id"]
    now = time.time()
    rows = [row_to_patient(r) for r in db.execute(
        "SELECT p.*, d.full_name AS doctor_name FROM patients p LEFT JOIN users d ON d.id=p.doctor_id "
        "WHERE p.hospital_id=? AND p.status IN ('waiting','in_consult')", (hid,))]
    allwait = [p for p in rows if p["status"] == "waiting"]
    waiting = [p for p in allwait if p.get("stream", "main") != "ft"]
    ftwait = [p for p in allwait if p.get("stream") == "ft"]
    consult = [p for p in rows if p["status"] == "in_consult"]
    cmain = [p for p in consult if (p.get("consult_station") or "main") == "main"]
    cft = [p for p in consult if p.get("consult_station") == "fasttrack"]
    aa = bool(u["auto_apply"])
    qm = bool(u["quick_mode"])
    fts = int(u["ft_staff"] or 0)
    ordered = QL.order(waiting, aa, qm, now)
    base_rank = {p["id"]: i for i, p in enumerate(QL.baseline_order(waiting))}
    est = QL.estimate_waits(ordered, cmain, u["doctors"], now)
    queue = []
    for i, p in enumerate(ordered):
        p["position"] = i + 1
        p["moved_up"] = base_rank[p["id"]] - i
        p["promoted"] = QL.is_promoted(p, aa)
        p["wait_min"] = round((now - p["arrival_ts"]) / 60, 1)
        p["est_wait_min"] = round(est[p["id"]], 1)
        p["target_min"] = QL.TARGET_MIN[p["esi"]]
        p["over_target"] = p["esi"] >= 2 and p["wait_min"] > p["target_min"]
        p["reason"] = QL.reason(p, aa, p["moved_up"], qm, now)
        p["quick_first"] = qm and QL.quick_priority(p, aa, qm, now) == QL.QUICK_LEVEL
        queue.append(p)
    ft_ordered = QL.ft_order(ftwait)
    ft_est = QL.estimate_waits(ft_ordered, cft, fts, now) if fts else {}
    ft_queue = []
    why = {"esi45": "ESI 4-5", "quick": "QUICK label (likely home without blood tests or scans)"}.get(u["ft_routing"], "moved by staff")
    for i, p in enumerate(ft_ordered):
        p.update(position=i + 1, moved_up=0, promoted=False, quick_first=False, wait_min=round((now - p["arrival_ts"]) / 60, 1),
                 target_min=QL.TARGET_MIN[p["esi"]])
        p["est_wait_min"] = round(ft_est[p["id"]], 1) if p["id"] in ft_est else None
        p["over_target"] = p["wait_min"] > p["target_min"]
        p["reason"] = f"Fast track ({why}). First come first served. Move back to the main ED if tests or admission are needed."
        ft_queue.append(p)
    for p in consult:
        p["elapsed_min"] = round((now - p["started_ts"]) / 60, 1)
        p["waited_min"] = round((p["started_ts"] - p["arrival_ts"]) / 60, 1)
    consult.sort(key=lambda p: p["started_ts"])

    done = [row_to_patient(r) for r in db.execute(
        "SELECT * FROM patients WHERE hospital_id=? AND status='done' AND finished_ts>? ORDER BY finished_ts DESC",
        (hid, now - 12 * 3600))]
    for p in done:
        p["waited_min"] = round((p["started_ts"] - p["arrival_ts"]) / 60, 1)
        p["consult_min"] = round((p["finished_ts"] - p["started_ts"]) / 60, 1)
    flagged = [p["waited_min"] for p in done if p["flag"] and p["esi"] >= 3]
    others35 = [p["waited_min"] for p in done if not p["flag"] and p["esi"] >= 3]
    mean = lambda a: round(float(np.mean(a)), 1) if a else None
    allw = [p["waited_min"] for p in done]
    stats = {"seen": len(done), "mean_wait": mean(allw), "median_wait": pctl(allw, 50), "p90_wait": pctl(allw, 90),
             "mean_wait_flagged": mean(flagged), "n_flagged": len(flagged),
             "mean_wait_other_esi35": mean(others35), "n_other_esi35": len(others35)}

    est_new = QL.estimate_new_arrival(waiting, cmain, u["doctors"], now, aa, quick_mode=qm)
    cap = {"doctors": u["doctors"], "nurses": u["nurses"], "busy": len(cmain), "waiting": len(waiting),
           "free_doctors": max(u["doctors"] - len(cmain), 0),
           "per_nurse": round(len(allwait) / u["nurses"], 1),
           "est_new": {str(k): round(v, 1) for k, v in est_new.items()},
           "ft": {"staff": fts, "busy": len(cft), "waiting": len(ftwait), "free": max(fts - len(cft), 0),
                  "routing": u["ft_routing"], "on": fts > 0 and u["ft_routing"] != "off"}}
    return {"alerts": alerts(queue, cap, ft_queue), "targets": QL.TARGET_MIN,
            "hospital": {"name": u["hospital_name"], "doctors": u["doctors"], "nurses": u["nurses"], "auto_apply": aa, "quick_mode": qm,
                         "ft_staff": fts, "ft_routing": u["ft_routing"]},
            "user": {"id": u["id"], "full_name": u["full_name"], "role": u["role"], "auto_next": bool(u["auto_next"]),
                     "station": u["station"]},
            "queue": queue, "ft_queue": ft_queue, "in_consult": consult, "seen": done[:25], "stats": stats, "capacity": cap,
            "on_shift": (shift_list := on_shift(db, hid)), "my_shift": next((s for s in shift_list if s["user_id"] == u["id"]), None)}


def pctl(a, q):
    """Percentile of a list (linear interpolation), or None when empty."""
    return round(float(np.percentile(a, q)), 1) if a else None


def alerts(queue, cap, ft_queue=()):
    """Only things someone must act on now. Kept short on purpose, so staff keep reading them."""
    out = []
    crit = [p for p in queue if p["esi"] <= 2]
    if crit:
        longest = max(p["wait_min"] for p in crit)
        out.append({"level": "critical", "text": f"{len(crit)} ESI 1-2 patient{'s' if len(crit) > 1 else ''} waiting "
                    f"({'just arrived' if longest < 1 else f'longest {longest:.0f} min'}). See now."})
    over = [p for p in list(queue) + list(ft_queue) if p["esi"] >= 3 and p["over_target"]]
    if over:
        out.append({"level": "warning", "text": f"{len(over)} ESI 3-5 patient{'s are' if len(over) > 1 else ' is'} "
                    "past the target wait for their level."})
    if cap["free_doctors"] == 0 and cap["waiting"] >= 2 * max(cap["doctors"], 1):
        out.append({"level": "warning", "text": f"All {cap['doctors']} doctors busy with {cap['waiting']} waiting. "
                    "Consider calling extra help."})
    if ft_queue and cap["ft"]["staff"] == 0:
        out.append({"level": "warning", "text": f"{len(ft_queue)} patient{'s' if len(ft_queue) > 1 else ''} in the fast-track queue "
                    "but no fast-track staff on duty. Main-ED doctors will take them when their own queue is empty."})
    return out


@app.route("/api/state")
@login_required()
def api_state():
    u = g.user
    if u["doctors"] is None:
        return jsonify({"error": "Hospital setup is not finished."}), 409
    return jsonify(hospital_state(get_db(), u))


# ------------------------------------------------------------------ patient actions
def own_patient(db, pid, hid, statuses):
    q = "SELECT * FROM patients WHERE id=? AND hospital_id=? AND status IN (%s)" % ",".join("?" * len(statuses))
    return db.execute(q, (pid, hid, *statuses)).fetchone()


@app.route("/api/patients", methods=["POST"])
@login_required(roles=["nurse"])
def api_add():
    b = request.get_json(force=True)
    if b.get("sex") not in ("F", "M"):
        return jsonify({"error": "Choose the patient's sex."}), 400
    db = get_db()
    try:
        pid, res = add_patient(db, g.user["hospital_id"], g.user["id"], b, name=b.get("name", ""))
    except ValueError as e:
        db.rollback()
        return jsonify({"error": str(e)}), 400
    auto_assign(db, g.user["hospital_id"])
    db.commit()
    return jsonify({"id": pid, "result": res})


@app.route("/api/patients/<int:pid>/flag", methods=["POST"])
@login_required()
def api_flag(pid):
    action = request.get_json(force=True).get("action")
    if action not in ("accept", "dismiss", "reset"):
        return jsonify({"error": "bad action"}), 400
    db = get_db()
    if not own_patient(db, pid, g.user["hospital_id"], ["waiting"]):
        return jsonify({"error": "Patient not found in the waiting list."}), 404
    db.execute("UPDATE patients SET flag_status=? WHERE id=?",
               ({"accept": "accepted", "dismiss": "dismissed", "reset": "pending"}[action], pid))
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/patients/<int:pid>/remove", methods=["POST"])
@login_required(roles=["nurse"])
def api_remove(pid):
    db = get_db()
    if not own_patient(db, pid, g.user["hospital_id"], ["waiting"]):
        return jsonify({"error": "Patient not found in the waiting list."}), 404
    db.execute("UPDATE patients SET status='removed', removed_reason='error', removed_ts=? WHERE id=?", (time.time(), pid))
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/patients/<int:pid>/left", methods=["POST"])
@login_required(roles=["nurse", "doctor"])
def api_left(pid):
    """Patient left the ED before a doctor saw them (LWBS). Counted in the overview, unlike a mistaken entry."""
    db = get_db()
    if not own_patient(db, pid, g.user["hospital_id"], ["waiting"]):
        return jsonify({"error": "Patient not found in the waiting list."}), 404
    db.execute("UPDATE patients SET status='removed', removed_reason='lwbs', removed_ts=? WHERE id=?", (time.time(), pid))
    db.commit()
    return jsonify({"ok": True})


def auto_assign(db, hid):
    """Give waiting patients to free clinicians who switched on automatic call-next (doctors at either station,
    nurses only at fast track). The one free longest goes first. Returns [(user_id, patient_id)]."""
    done = []
    while True:
        free = db.execute(
            "SELECT u.id, u.station, u.role, COALESCE((SELECT MAX(finished_ts) FROM patients p WHERE p.doctor_id=u.id), 0) AS last "
            "FROM users u WHERE u.hospital_id=? AND u.auto_next=1 AND (u.role='doctor' OR (u.role='nurse' AND u.station='fasttrack')) "
            "AND NOT EXISTS (SELECT 1 FROM patients p WHERE p.doctor_id=u.id AND p.status='in_consult') ORDER BY last, u.id", (hid,)).fetchall()
        got = False
        for f in free:
            nxt, _ = pick_next(db, hid, f["station"] or "main")
            if nxt:
                start_consult(db, nxt, f["id"], f["station"] or "main"); done.append((f["id"], nxt["id"])); got = True
                break
        if not got:
            return done


@app.route("/api/me/station", methods=["POST"])
@login_required(roles=["doctor", "nurse"])
def api_station():
    st = request.get_json(force=True).get("station")
    if st not in ("main", "fasttrack"):
        return jsonify({"error": "Station must be main or fasttrack."}), 400
    db = get_db()
    db.execute("UPDATE users SET station=? WHERE id=?", (st, g.user["id"]))
    if st == "main" and g.user["role"] == "nurse":
        db.execute("UPDATE users SET auto_next=0 WHERE id=?", (g.user["id"],))
    auto_assign(db, g.user["hospital_id"]); db.commit()
    return jsonify({"ok": True, "station": st})


@app.route("/api/patients/<int:pid>/stream", methods=["POST"])
@login_required(roles=["doctor", "nurse"])
def api_stream(pid):
    """Move a waiting patient between the main ED and fast track (arrival time, and so their place, is kept)."""
    to = request.get_json(force=True).get("stream")
    db = get_db()
    r = own_patient(db, pid, g.user["hospital_id"], ["waiting"])
    if not r or to not in ("main", "ft"):
        return jsonify({"error": "Patient not found in the waiting list."}), 404
    if to == "ft" and (r["esi"] <= 2 or (r["flag"] and r["flag_status"] != "dismissed")):
        return jsonify({"error": "ESI 1-2 and flagged patients stay in the main ED."}), 400
    db.execute("UPDATE patients SET stream=? WHERE id=?", (to, pid))
    auto_assign(db, g.user["hospital_id"]); db.commit()
    return jsonify({"ok": True})


@app.route("/api/me/auto-next", methods=["POST"])
@login_required(roles=["doctor", "nurse"])
def api_auto_next():
    on = bool(request.get_json(force=True).get("on"))
    if on and g.user["role"] == "nurse" and g.user["station"] != "fasttrack":
        return jsonify({"error": "Nurses can use automatic call-next only in fast track."}), 400
    db = get_db()
    db.execute("BEGIN IMMEDIATE")
    db.execute("UPDATE users SET auto_next=? WHERE id=?", (int(on), g.user["id"]))
    auto_assign(db, g.user["hospital_id"])
    db.commit()
    return jsonify({"ok": True, "on": on})


def pick_next(db, hid, station):
    """Next patient for a clinician at `station` (main or fasttrack), or (None, reason).

    Capacity is checked per station: main-ED consultations <= doctors, fast-track consultations <= fast-track staff.
    Main ED takes its own queue (protected promote) and, when that is empty, the oldest fast-track patient.
    Fast track takes its own queue (first come first served) and, when that is empty, the first ESI 3-5 patient of the
    main queue; it never takes ESI 1-2. (These are the 'flex' rules tested in the simulation.)
    """
    h = db.execute("SELECT * FROM hospitals WHERE id=?", (hid,)).fetchone()
    cap = h["doctors"] if station == "main" else h["ft_staff"]
    busy = db.execute("SELECT COUNT(*) FROM patients WHERE hospital_id=? AND status='in_consult' AND COALESCE(consult_station,'main')=?",
                      (hid, station)).fetchone()[0]
    if busy >= (cap or 0):
        who = "doctors" if station == "main" else "fast-track staff"
        return None, f"All {cap or 0} {who} are busy. Finish a consultation first." if cap else "No fast-track staff on duty."
    waiting = [row_to_patient(r) for r in db.execute("SELECT * FROM patients WHERE hospital_id=? AND status='waiting'", (hid,))]
    main = QL.order([p for p in waiting if p.get("stream") != "ft"], bool(h["auto_apply"]), bool(h["quick_mode"]), time.time())
    ft = QL.ft_order([p for p in waiting if p.get("stream") == "ft"])
    if station == "main":
        cand = main or ft
    else:
        cand = ft or [p for p in main if p["esi"] >= 3]
    return (cand[0], None) if cand else (None, "Nobody is waiting." if station == "main" else "Nobody is waiting for fast track.")


def start_consult(db, p, uid, station):
    db.execute("UPDATE patients SET status='in_consult', started_ts=?, doctor_id=?, consult_station=? WHERE id=?",
               (time.time(), uid, station, p["id"]))


def call_next_for(db, u):
    """Give the next patient to user u at their station. Returns (patient dict, None) or (None, error)."""
    station = u["station"] or "main"
    if u["role"] == "nurse" and station != "fasttrack":
        return None, "Nurses call patients only when working in fast track."
    db.execute("BEGIN IMMEDIATE")          # two clinicians clicking at once must not take the same patient
    if db.execute("SELECT 1 FROM patients WHERE status='in_consult' AND doctor_id=?", (u["id"],)).fetchone() and u["role"] == "nurse":
        db.rollback(); return None, "Finish your current patient first."
    nxt, err = pick_next(db, u["hospital_id"], station)
    if err:
        db.rollback(); return None, err
    start_consult(db, nxt, u["id"], station)
    db.commit()
    return nxt, None


@app.route("/api/call-next", methods=["POST"])
@login_required(roles=["doctor", "nurse"])
def api_call_next():
    nxt, err = call_next_for(get_db(), g.user)
    if err:
        return jsonify({"error": err}), 409
    return jsonify({"ok": True, "id": nxt["id"], "label": nxt["label"]})


@app.route("/api/patients/<int:pid>/finish", methods=["POST"])
@login_required(roles=["doctor", "nurse"])
def api_finish(pid):
    db = get_db()
    r = own_patient(db, pid, g.user["hospital_id"], ["in_consult"])
    if not r:
        return jsonify({"error": "Patient is not in consultation."}), 404
    if g.user["role"] == "nurse" and r["doctor_id"] != g.user["id"]:
        return jsonify({"error": "Nurses can only finish fast-track patients they are seeing."}), 403
    db.execute("UPDATE patients SET status='done', finished_ts=? WHERE id=?", (time.time(), pid))
    nxt = auto_assign(db, g.user["hospital_id"])
    db.commit()
    mine = [p for d, p in nxt if d == g.user["id"]]
    if mine:
        r = db.execute("SELECT * FROM patients WHERE id=?", (mine[0],)).fetchone()
        return jsonify({"ok": True, "next": {"id": r["id"], "label": row_to_patient(r)["label"]}})
    return jsonify({"ok": True})


@app.route("/api/settings", methods=["POST"])
@login_required()
def api_settings():
    db = get_db(); b = request.get_json(force=True)
    if "auto_apply" in b:
        db.execute("UPDATE hospitals SET auto_apply=? WHERE id=?", (1 if b["auto_apply"] else 0, g.user["hospital_id"]))
    if "quick_mode" in b:
        db.execute("UPDATE hospitals SET quick_mode=? WHERE id=?", (1 if b["quick_mode"] else 0, g.user["hospital_id"]))
    db.commit()
    return jsonify({"ok": True})


# ------------------------------------------------------------------ head of ED overview
def doctors_by_hour(db, hid, current, starts):
    """Doctors on duty at the start of each hour, from the staffing log (current value when there is no log)."""
    log = db.execute("SELECT ts, doctors FROM staffing_log WHERE hospital_id=? ORDER BY ts", (hid,)).fetchall()
    out = []
    for t in starts:
        before = [r["doctors"] for r in log if r["ts"] <= t + 3600]
        out.append(before[-1] if before else (log[0]["doctors"] if log else current))
    return out


@app.route("/api/overview")
@login_required()
def api_overview():
    u = g.user
    if u["doctors"] is None:
        return jsonify({"error": "Hospital setup is not finished."}), 409
    return jsonify(overview_data(get_db(), u))


def overview_data(db, u):
    hid, now = u["hospital_id"], time.time()
    st = hospital_state(db, u)
    window = 12 * 3600

    # waiting now, by ESI
    now_by = []
    for e in range(1, 6):
        q = [p for p in st["queue"] + st["ft_queue"] if p["esi"] == e]
        now_by.append({"esi": e, "waiting": len(q), "longest": max([p["wait_min"] for p in q], default=None),
                       "over_target": sum(p["over_target"] for p in q), "target": QL.TARGET_MIN[e]})

    # door-to-doctor for patients a doctor started seeing in the window
    started = [dict(r) for r in db.execute(
        "SELECT esi, arrival_ts, started_ts, flag FROM patients WHERE hospital_id=? AND started_ts>?", (hid, now - window))]
    d2d = []
    for e in [None, 1, 2, 3, 4, 5]:
        w = [(r["started_ts"] - r["arrival_ts"]) / 60 for r in started if e is None or r["esi"] == e]
        tgt = None if e is None else QL.TARGET_MIN[e]
        within = None
        if w and e is not None:
            within = round(100 * sum(x <= max(tgt, 1) for x in w) / len(w), 0)
        d2d.append({"esi": e or "all", "n": len(w), "median": pctl(w, 50), "p90": pctl(w, 90),
                    "target": tgt, "within_target_pct": within})

    # arrivals, LWBS, flags in the window
    arr = [dict(r) for r in db.execute(
        "SELECT esi, arrival_ts, flag, flag_status, status, removed_reason, quick FROM patients "
        "WHERE hospital_id=? AND arrival_ts>? AND NOT (status='removed' AND removed_reason IN ('error','cleared'))",
        (hid, now - window))]
    lwbs = sum(r["status"] == "removed" and r["removed_reason"] == "lwbs" for r in arr)
    fl = [r for r in arr if r["flag"]]
    flags = {"raised": len(fl), "accepted": sum(r["flag_status"] == "accepted" for r in fl),
             "dismissed": sum(r["flag_status"] == "dismissed" for r in fl),
             "pending": sum(r["flag_status"] == "pending" for r in fl),
             "share_of_esi35": round(100 * len(fl) / max(sum(r["esi"] >= 3 for r in arr), 1), 1),
             "quick": sum(bool(r["quick"]) for r in arr), "quick_mode": bool(u["quick_mode"])}

    # arrivals per hour over the last 24 h versus what the doctors on duty could see per hour
    day0 = (int(now // 3600) - 23) * 3600
    hours = [day0 + 3600 * i for i in range(24)]
    arr24 = [r["arrival_ts"] for r in db.execute(
        "SELECT arrival_ts FROM patients WHERE hospital_id=? AND arrival_ts>=? "
        "AND NOT (status='removed' AND removed_reason IN ('error','cleared'))", (hid, day0))]
    counts = [sum(h <= t < h + 3600 for t in arr24) for h in hours]
    docs = doctors_by_hour(db, hid, u["doctors"], hours)
    mix = [r["esi"] for r in arr] or [3]
    avg_consult = float(np.mean([QL.SERVICE_MIN[e] for e in mix]))
    by_hour = [{"hour_ts": h, "arrivals": c, "doctors": d, "capacity": round(d * 60 / avg_consult, 1)}
               for h, c, d in zip(hours, counts, docs)]

    return ({"now": now, "hospital": st["hospital"], "capacity": st["capacity"], "alerts": st["alerts"],
                    "fast_track": {**st["capacity"]["ft"], "longest": max([p["wait_min"] for p in st["ft_queue"]], default=None)},
                    "waiting_by_esi": now_by, "door_to_doctor": d2d,
                    "arrivals": len(arr), "lwbs": lwbs, "lwbs_pct": round(100 * lwbs / max(len(arr), 1), 1),
                    "flags": flags, "by_hour": by_hour, "avg_consult_min": round(avg_consult, 1),
                    "window_hours": window // 3600})


# ------------------------------------------------------------------ demo tools (for presentations)
@app.route("/api/demo", methods=["POST"])
@login_required()
def api_demo():
    n = max(1, min(int(request.get_json(force=True).get("n", 25)), len(S.DEMO)))
    rng = np.random.default_rng()
    pick = S.DEMO.sample(n=n, random_state=int(rng.integers(0, 10**6))).reset_index(drop=True)
    now = time.time()
    ages_min = np.sort(rng.uniform(2, 120, n))[::-1]
    db = get_db()
    for (_, r), a in zip(pick.iterrows(), ages_min):
        f = {"age": r["age"], "sex": "F" if r["female"] == 1 else "M", "ambulance": "1" if r["ambulance"] == 1 else "",
             "injury": "1" if r["injury"] == 1 else "", "rfv_grp": "" if pd.isna(r["rfv_grp"]) else int(r["rfv_grp"]),
             "esi": int(r["esi"]), "hour": r["hour"], "weekend": "1" if r["weekend"] == 1 else ""}
        for k in RANGES:
            f[k] = "" if pd.isna(r[k]) else float(r[k])
        add_patient(db, g.user["hospital_id"], g.user["id"], f, demo_truth=int(r["critical"]), arrival_ts=now - a * 60)
    auto_assign(db, g.user["hospital_id"])
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/clear-waiting", methods=["POST"])
@login_required()
def api_clear():
    db = get_db()
    db.execute("UPDATE patients SET status='removed', removed_reason='cleared', removed_ts=? WHERE hospital_id=? AND status='waiting'",
               (time.time(), g.user["hospital_id"]))
    db.commit()
    return jsonify({"ok": True})


# ------------------------------------------------------------------ assistant
import assistant as AS


def patient_by_code(db, hid, code, statuses=("waiting",)):
    m = re.search(r"(\d+)", str(code or ""))
    if not m:
        return None
    q = "SELECT * FROM patients WHERE hospital_id=? AND number=? AND status IN (%s)" % ",".join("?" * len(statuses))
    r = db.execute(q, (hid, int(m.group(1)), *statuses)).fetchone()
    return row_to_patient(r) if r else None


def do_action(db, u, name, args):
    """Carry out a confirmed assistant action with the same rules as the buttons. Returns (ok, message)."""
    role, hid = u["role"], u["hospital_id"]
    if name not in AS.ACTION_ROLES or role not in AS.ACTION_ROLES[name]:
        return False, "Your role cannot do that."
    if name == "call_next_patient":
        p, err = call_next_for(db, u)
        return (False, err) if err else (True, f"You are now seeing {p['code']} (ESI {p['esi']}).")
    if name == "finish_my_patient":
        r = db.execute("SELECT * FROM patients WHERE hospital_id=? AND status='in_consult' AND doctor_id=?", (hid, u["id"])).fetchone()
        if not r:
            return False, "You have no patient in consultation."
        db.execute("UPDATE patients SET status='done', finished_ts=? WHERE id=?", (time.time(), r["id"]))
        nxt = [p for d, p in auto_assign(db, hid) if d == u["id"]]
        db.commit()
        msg = f"Finished ED-{r['number']:04d}."
        if nxt:
            msg += f" Next for you: ED-{db.execute('SELECT number FROM patients WHERE id=?', (nxt[0],)).fetchone()[0]:04d}."
        return True, msg
    if name == "set_auto_next":
        on = bool(args.get("on"))
        db.execute("UPDATE users SET auto_next=? WHERE id=?", (int(on), u["id"])); auto_assign(db, hid); db.commit()
        return True, f"Automatic call-next is {'on' if on else 'off'}."
    p = patient_by_code(db, hid, args.get("code"))
    if p is None:
        return False, f"No waiting patient {args.get('code')}."
    if name in ("accept_flag", "dismiss_flag"):
        if not p["flag"]:
            return False, f"{p['code']} has no risk flag."
        db.execute("UPDATE patients SET flag_status=? WHERE id=?", ("accepted" if name == "accept_flag" else "dismissed", p["id"])); db.commit()
        return True, f"Flag {'accepted' if name == 'accept_flag' else 'dismissed'} for {p['code']}."
    if name == "mark_left":
        db.execute("UPDATE patients SET status='removed', removed_reason='lwbs', removed_ts=? WHERE id=?", (time.time(), p["id"])); db.commit()
        return True, f"{p['code']} recorded as left without being seen."
    return False, "Unknown action."


def assistant_context(db, u):
    return AS.Context(user=dict(u), state=lambda: hospital_state(db, u), overview=lambda: overview_data(db, u),
                      models={"flag": S.CFG["test_2022"], "flag_cutoff": S.CUTOFF, "quick": S.QCFG,
                              "targets": QL.TARGET_MIN, "service_min": QL.SERVICE_MIN, "guard_min": QL.GUARD_MIN})


@app.route("/api/assistant", methods=["POST"])
@login_required()
def api_assistant():
    b = request.get_json(force=True)
    msgs = [m for m in (b.get("messages") or []) if m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str)][-12:]
    if not msgs or msgs[-1]["role"] != "user" or not msgs[-1]["content"].strip():
        return jsonify({"error": "Type a question."}), 400
    u = g.user
    if u["doctors"] is None:
        return jsonify({"error": "Hospital setup is not finished."}), 409
    out = AS.answer(assistant_context(get_db(), u), msgs)
    if out.get("action"):                    # remember the proposed action; it runs only after Confirm
        token = secrets.token_urlsafe(12)
        session["pending_action"] = {"token": token, **out["action"]}
        out["action"]["token"] = token
    return jsonify(out)


@app.route("/api/assistant/confirm", methods=["POST"])
@login_required()
def api_assistant_confirm():
    b = request.get_json(force=True)
    pa = session.pop("pending_action", None)
    if not pa or pa.get("token") != b.get("token"):
        return jsonify({"error": "That action has expired. Ask again."}), 409
    if not b.get("confirm"):
        return jsonify({"ok": True, "message": "Cancelled. Nothing was changed."})
    ok_, msg = do_action(get_db(), g.user, pa["name"], pa.get("input") or {})
    return (jsonify({"ok": True, "message": msg}) if ok_ else (jsonify({"error": msg}), 409))


@app.route("/api/assistant/status")
@login_required()
def api_assistant_status():
    return jsonify({"mode": AS.mode(), "model": AS.MODEL if AS.mode() == "claude" else None})


if __name__ == "__main__":
    print("\nED Queue Assistant -> http://127.0.0.1:5000\n")
    app.run(host="127.0.0.1", port=5000, debug=False)
