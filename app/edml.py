"""Shared cleaning + feature code for the ED triage prototype.

The same functions are used for training (raw NHAMCS rows) and for the live app
(one patient typed into the form), so the model always sees identical features.
"""
import numpy as np
import pandas as pd

# Plausible ranges (values outside, or coded -7/-8/-9, become missing)
RANGES = {
    "temp": (90, 108),     # degrees F (NHAMCS stores TEMPF x10)
    "pulse": (20, 250),
    "resp": (4, 70),
    "bpsys": (40, 260),
    "bpdias": (20, 180),
    "popct": (50, 100),    # oxygen saturation %
    "pain": (0, 10),
}
MISSING_FLAGS = ["temp", "pulse", "resp", "bpsys", "popct", "pain"]

BASE_FEATURES = (
    ["age", "female", "ambulance", "injury"]
    + list(RANGES.keys())
    + [f"{c}_miss" for c in MISSING_FLAGS]
    + ["hour", "weekend", "rfv_grp"]
)
FEATURES_WITH_ESI = BASE_FEATURES + ["esi"]
FEATURES_NO_ESI = BASE_FEATURES


def _clip_missing(s, lo, hi):
    s = pd.to_numeric(s, errors="coerce")
    return s.where((s >= lo) & (s <= hi))


def clean_nhamcs(raw: pd.DataFrame, log=None):
    """Apply the thesis cleaning rules to a raw NHAMCS ED dataframe.

    Keeps visits with a valid ESI (1-5), valid arrival time, hospital code and
    positive survey weight. Returns a feature dataframe plus metadata columns.
    """
    d = raw.copy()
    steps = [("raw rows", len(d))]
    d = d[d["IMMEDR"].isin([1, 2, 3, 4, 5])]
    steps.append(("valid ESI 1-5", len(d)))
    t = pd.to_numeric(d["ARRTIME"], errors="coerce")
    ok = t.between(0, 2359) & ((t % 100) < 60)
    d = d[ok]
    steps.append(("valid arrival time", len(d)))
    d = d[d["HOSPCODE"].notna() & (d["HOSPCODE"] >= 0)]
    steps.append(("hospital code present", len(d)))
    d = d[pd.to_numeric(d["PATWT"], errors="coerce") > 0]
    steps.append(("positive survey weight", len(d)))
    if log is not None:
        log.extend(steps)

    out = pd.DataFrame(index=d.index)
    out["age"] = pd.to_numeric(d["AGE"], errors="coerce").where(lambda s: s >= 0)
    out["female"] = (d["SEX"] == 1).astype(float)
    out["ambulance"] = (d["ARREMS"] == 1).astype(float)
    out["injury"] = (d["INJURY"] == 1).astype(float)
    out["temp"] = _clip_missing(pd.to_numeric(d["TEMPF"], errors="coerce") / 10, *RANGES["temp"])
    out["pulse"] = _clip_missing(d["PULSE"], *RANGES["pulse"])
    out["resp"] = _clip_missing(d["RESPR"], *RANGES["resp"])
    out["bpsys"] = _clip_missing(d["BPSYS"], *RANGES["bpsys"])
    out["bpdias"] = _clip_missing(d["BPDIAS"], *RANGES["bpdias"])
    out["popct"] = _clip_missing(d["POPCT"], *RANGES["popct"])
    out["pain"] = _clip_missing(d["PAINSCALE"], *RANGES["pain"])
    for c in MISSING_FLAGS:
        out[f"{c}_miss"] = out[c].isna().astype(float)
    t = pd.to_numeric(d["ARRTIME"]).astype(int)
    out["hour"] = (t // 100).astype(float)
    out["weekend"] = d["VDAYR"].isin([1, 7]).astype(float)
    rfv = pd.to_numeric(d["RFV13D"], errors="coerce")
    out["rfv_grp"] = (rfv // 100).where(rfv >= 0)
    out["esi"] = d["IMMEDR"].astype(float)

    # target + metadata (not model inputs)
    admit = pd.to_numeric(d["ADMIT"], errors="coerce")
    died = pd.to_numeric(d["DIEDED"], errors="coerce")
    out["critical"] = (admit.isin([1, 3, 5]) | (died == 1)).astype(int)
    out["hospcode"] = d["HOSPCODE"].values
    out["patwt"] = pd.to_numeric(d["PATWT"]).values
    return out


def form_to_row(f: dict, with_esi: bool = True) -> pd.DataFrame:
    """Turn one patient typed into the app into a model-ready row.

    Blank / out-of-range vitals become NaN (the model has median imputation and
    missing flags, same as in training).
    """
    def num(key):
        v = f.get(key)
        if v in (None, ""):
            return np.nan
        try:
            return float(v)
        except (TypeError, ValueError):
            return np.nan

    row = {
        "age": num("age"),
        "female": 1.0 if str(f.get("sex", "")).lower().startswith("f") else 0.0,
        "ambulance": 1.0 if str(f.get("ambulance", "")).lower() in ("1", "true", "yes", "on") else 0.0,
        "injury": 1.0 if str(f.get("injury", "")).lower() in ("1", "true", "yes", "on") else 0.0,
    }
    for k, (lo, hi) in RANGES.items():
        v = num(k)
        row[k] = v if (not np.isnan(v) and lo <= v <= hi) else np.nan
    for c in MISSING_FLAGS:
        row[f"{c}_miss"] = 1.0 if np.isnan(row[c]) else 0.0
    row["hour"] = num("hour")
    row["weekend"] = 1.0 if str(f.get("weekend", "")).lower() in ("1", "true", "yes", "on") else 0.0
    row["rfv_grp"] = num("rfv_grp")
    cols = FEATURES_WITH_ESI if with_esi else FEATURES_NO_ESI
    if with_esi:
        row["esi"] = num("esi")
    return pd.DataFrame([row])[cols]
