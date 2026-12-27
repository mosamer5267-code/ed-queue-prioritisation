"""RAPID-Q scoring module: loads the trained random forests and scores one patient.
One module, two outputs: the risk flag and the QUICK label."""
import json, os, sys
import numpy as np
import pandas as pd
import joblib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from edml import form_to_row, RANGES

MODELS = os.path.join(HERE, "models")

try:
    CFG = json.load(open(os.path.join(MODELS, "config.json")))
    RF_ESI = joblib.load(os.path.join(MODELS, "rf_esi.joblib"))
    RF_NOESI = joblib.load(os.path.join(MODELS, "rf_noesi.joblib"))
    REF_ESI35 = np.load(os.path.join(MODELS, "ref_scores_esi35.npy"))
    REF_NOESI = np.load(os.path.join(MODELS, "ref_scores_noesi_all.npy"))
    RF_QUICK = joblib.load(os.path.join(MODELS, "rf_quick.joblib"))
    QCFG = json.load(open(os.path.join(MODELS, "quick_config.json")))
except Exception as e:  # most likely a scikit-learn version mismatch or missing files
    print("\nCould not load the saved models:", repr(e))
    print("Re-create them with:  python train4.py frames.pkl   (see README)\n")
    raise

CUTOFF = CFG["flag_cutoff"]
DEMO = pd.read_csv(os.path.join(MODELS, "demo_patients.csv"))


def pct_of(ref, v):
    return float(np.searchsorted(ref, v, side="right") / len(ref) * 100)


# Warning limits shown beside a score. They explain the flag to the nurse and are NOT the model's rule.
# Sources (as cited in the thesis): ESI Implementation Handbook v4 (pulse, breathing rate, SpO2, pain),
# SIRS criteria, Bone et al. 1992 (temperature), qSOFA, Seymour et al. 2016 (low systolic BP),
# 2017 ACC/AHA guideline, Whelton et al. (hypertensive crisis), NEWS2, RCP 2017 (slow pulse, slow breathing).
# Keys: gt = above, ge = at or above, lt = below, le = at or below.
WARN = {
    "pulse": {"gt": 100, "le": 50, "label": "pulse", "fmt": "{:.0f}", "src": "ESI handbook; NEWS2"},
    "resp":  {"gt": 20, "le": 8, "label": "resp rate", "fmt": "{:.0f}", "src": "ESI handbook; NEWS2"},
    "popct": {"lt": 92, "label": "SpO2", "fmt": "{:.0f}%", "src": "ESI handbook"},
    "bpsys": {"le": 100, "gt": 180, "label": "systolic BP", "fmt": "{:.0f}", "src": "qSOFA; ACC/AHA"},
    "temp":  {"ge": 100.4, "lt": 96.8, "label": "temp", "fmt": "{:g}F", "src": "SIRS criteria"},
    "pain":  {"ge": 7, "label": "pain", "fmt": "{:.0f}/10", "src": "ESI handbook"},
}
WARN_SOURCES = "ESI handbook, SIRS, qSOFA, ACC/AHA and NEWS2"


def beyond(key, x):
    """True when value x is past a warning limit for this vital sign."""
    w = WARN[key]
    return (("gt" in w and x > w["gt"]) or ("ge" in w and x >= w["ge"]) or
            ("lt" in w and x < w["lt"]) or ("le" in w and x <= w["le"]))


def notable(f):
    """Plain-language list of inputs past the cited warning limits (NOT the model's reasoning)."""
    out = []
    for k, w in WARN.items():
        try:
            x = float(f.get(k))
        except (TypeError, ValueError):
            continue
        if x == x and beyond(k, x):
            out.append(f"{w['label']} {w['fmt'].format(x)}")
    if str(f.get("ambulance", "")).lower() in ("1", "true", "yes", "on"): out.append("arrived by ambulance")
    return out


def score(f):
    """Score one patient dict. Returns dict; raises ValueError on bad input."""
    try:
        age = float(f.get("age"))
    except (TypeError, ValueError):
        raise ValueError("Age is required.")
    if not (0 <= age <= 120):
        raise ValueError("Age must be between 0 and 120.")
    esi = None
    if f.get("esi") not in (None, ""):
        try:
            esi = int(float(f["esi"]))
        except ValueError:
            raise ValueError("ESI must be 1-5.")
        if esi not in (1, 2, 3, 4, 5):
            raise ValueError("ESI must be 1-5.")
    warnings = []
    for k, (lo, hi) in RANGES.items():
        v = f.get(k)
        if v not in (None, ""):
            try:
                x = float(v)
            except ValueError:
                x = float("nan")
            if not (lo <= x <= hi):
                warnings.append(f"{k} {v} is outside {lo}-{hi}; treated as missing")
    if f.get("rfv_grp") in (None, ""):
        warnings.append("No chief-complaint group chosen; the model fills it with a typical value")

    r_n = float(RF_NOESI.predict_proba(form_to_row(f, with_esi=False))[0, 1])
    res = {"risk_noesi": r_n, "pct_noesi": pct_of(REF_NOESI, r_n), "esi": esi, "warnings": warnings,
           "notable": notable(f), "risk": None, "pct": None, "flag": False}
    if esi is not None:
        g = dict(f); g["esi"] = esi
        r = float(RF_ESI.predict_proba(form_to_row(g, with_esi=True))[0, 1])
        res["risk"] = r
        res["pct"] = pct_of(REF_ESI35, r)
        res["flag"] = bool(esi >= 3 and r >= CUTOFF)
        if esi >= 3:      # quick-visit model: likely sent home without blood tests or advanced imaging
            q = float(RF_QUICK.predict_proba(form_to_row(g, with_esi=True))[0, 1])
            res["pquick"] = q
            res["quick"] = bool(q >= QCFG["cutoff"])
    res.setdefault("pquick", None); res.setdefault("quick", False)
    return res
