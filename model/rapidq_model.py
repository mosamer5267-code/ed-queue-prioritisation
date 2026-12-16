"""RAPID-Q prediction model: a small, self-contained package you can use in any Python project or web app.

    from rapidq_model import RapidQModel
    model = RapidQModel()
    result = model.predict({"age": 71, "sex": "female", "esi": 3, "pulse": 118, "popct": 91})

It gives two predictions for an emergency-department patient at triage:
  * risk  - chance of a critical outcome (ICU, operating room, cath lab or death in the ED); "flag" = in the top 10% of ESI 3-5
  * quick - chance the patient goes home without blood tests or advanced imaging (only for ESI 3-5)

Research prototype trained on US survey data (NHAMCS 2018-2021). NOT approved for clinical use.
"""
import json, os
import numpy as np
import pandas as pd
import joblib

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = os.path.join(HERE, "files")

# Valid ranges. A value outside its range is treated as "not measured", exactly as in training.
RANGES = {
    "temp": (90, 108),     # body temperature in degrees FAHRENHEIT (e.g. 98.6)
    "pulse": (20, 250),    # heart rate, beats per minute
    "resp": (4, 70),       # respiratory rate, breaths per minute
    "bpsys": (40, 260),    # systolic blood pressure, mmHg
    "bpdias": (20, 180),   # diastolic blood pressure, mmHg
    "popct": (50, 100),    # oxygen saturation, %
    "pain": (0, 10),       # pain score 0-10
}
_MISSING_FLAGS = ["temp", "pulse", "resp", "bpsys", "popct", "pain"]
_BASE = (["age", "female", "ambulance", "injury"] + list(RANGES) + [f"{c}_miss" for c in _MISSING_FLAGS]
         + ["hour", "weekend", "rfv_grp"])
_YES = ("1", "true", "yes", "on", "y")


def _num(v):
    if v in (None, ""):
        return np.nan
    try:
        return float(v)
    except (TypeError, ValueError):
        return np.nan


def _row(p, with_esi):
    """Turn a patient dict into the feature row the models were trained on."""
    row = {"age": _num(p.get("age")),
           "female": 1.0 if str(p.get("sex", "")).lower().startswith("f") else 0.0,
           "ambulance": 1.0 if str(p.get("ambulance", "")).lower() in _YES else 0.0,
           "injury": 1.0 if str(p.get("injury", "")).lower() in _YES else 0.0}
    for k, (lo, hi) in RANGES.items():
        v = _num(p.get(k))
        row[k] = v if (not np.isnan(v) and lo <= v <= hi) else np.nan
    for c in _MISSING_FLAGS:
        row[f"{c}_miss"] = 1.0 if np.isnan(row[c]) else 0.0
    row["hour"] = _num(p.get("hour"))
    row["weekend"] = 1.0 if str(p.get("weekend", "")).lower() in _YES else 0.0
    row["rfv_grp"] = _num(p.get("complaint_group", p.get("rfv_grp")))
    cols = _BASE + (["esi"] if with_esi else [])
    if with_esi:
        row["esi"] = _num(p.get("esi"))
    return pd.DataFrame([row])[cols]


class RapidQModel:
    def __init__(self, folder=FILES):
        try:
            self.rf_esi = joblib.load(os.path.join(folder, "rf_esi.joblib"))
            self.rf_noesi = joblib.load(os.path.join(folder, "rf_noesi.joblib"))
            self.rf_quick = joblib.load(os.path.join(folder, "rf_quick.joblib"))
        except Exception as e:
            raise RuntimeError("Could not load the model files. Install scikit-learn==1.9.1 "
                               "(see requirements.txt): the files only load with that version.") from e
        cfg = json.load(open(os.path.join(folder, "config.json")))
        qcfg = json.load(open(os.path.join(folder, "quick_config.json")))
        self.flag_cutoff = cfg["flag_cutoff"]
        self.quick_cutoff = qcfg["cutoff"]
        self.info = {"trained_on": "NHAMCS 2018-2021 (US)", "tested_on": "NHAMCS 2022",
                     "flag_cutoff": self.flag_cutoff, "quick_cutoff": self.quick_cutoff}

    def predict(self, patient: dict) -> dict:
        """Score one patient. Only 'age' is required; 'esi' (1-5) is needed for the flag and the QUICK label."""
        age = _num(patient.get("age"))
        if np.isnan(age) or not 0 <= age <= 120:
            raise ValueError("'age' is required and must be between 0 and 120")
        esi = _num(patient.get("esi"))
        if not np.isnan(esi) and esi not in (1, 2, 3, 4, 5):
            raise ValueError("'esi' must be 1, 2, 3, 4 or 5")
        out = {"risk_without_esi": float(self.rf_noesi.predict_proba(_row(patient, False))[0, 1]),
               "risk": None, "flag": False, "quick_probability": None, "quick": False}
        if not np.isnan(esi):
            p = dict(patient); p["esi"] = esi
            x = _row(p, True)
            out["risk"] = float(self.rf_esi.predict_proba(x)[0, 1])
            out["flag"] = bool(esi >= 3 and out["risk"] >= self.flag_cutoff)
            if esi >= 3:
                q = float(self.rf_quick.predict_proba(x)[0, 1])
                out["quick_probability"] = q
                out["quick"] = bool(q >= self.quick_cutoff)
        return out

    def predict_many(self, patients):
        return [self.predict(p) for p in patients]
