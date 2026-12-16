"""Loads the trained random forests and scores one patient."""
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


def notable(f):
    """Plain-language list of abnormal inputs (simple thresholds, NOT the model's reasoning)."""
    out = []

    def g(k):
        try:
            return float(f.get(k))
        except (TypeError, ValueError):
            return None

    age, hr, rr, sbp, spo2, t, pain = g("age"), g("pulse"), g("resp"), g("bpsys"), g("popct"), g("temp"), g("pain")
    if age is not None and age >= 65: out.append(f"age {int(age)}")
    if hr is not None and (hr > 100 or hr < 50): out.append(f"pulse {int(hr)}")
    if rr is not None and (rr > 22 or rr < 10): out.append(f"resp rate {int(rr)}")
    if sbp is not None and (sbp < 100 or sbp > 180): out.append(f"systolic BP {int(sbp)}")
    if spo2 is not None and spo2 < 92: out.append(f"SpO2 {int(spo2)}%")
    if t is not None and (t >= 100.4 or t < 96.8): out.append(f"temp {t:g}F")
    if pain is not None and pain >= 8: out.append(f"pain {int(pain)}/10")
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
