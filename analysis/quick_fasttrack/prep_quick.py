import os
"""Builds the 'quick visit' outcome for NHAMCS 2018-2022 and joins it to the cleaned triage features.

quick = sent home (not admitted, observed, transferred, died, LWBS or left AMA)
        AND no blood test AND no CT / MRI / ultrasound / other imaging.
X-ray, urine dipstick, pregnancy, flu or HIV test, swab cultures and ECG are allowed (typical fast-track work).
Visits with no disposition answer, or with the diagnostic item left blank, are excluded.
"""
import sys, json, numpy as np, pandas as pd
sys.path.insert(0, "work/multi")
from prep import clean, SRC
from openpyxl import load_workbook

BLOOD = ["ABG","BAC","BMP","BNP","BUNCREAT","CARDENZ","CBC","CMP","BLOODCX","DDIMER","ELECTROL","GLUCOSE","LACTATE","LFT","PTTINR","OTHERBLD"]
BIGIMG = ["CATSCAN","MRI","ULTRASND","OTHIMAGE"]
NOTHOME = ["ADMITHOS","OBSHOS","OBSDIS","TRANNH","TRANPSYC","TRANOTH","DIEDED","DOA","LWBS","LEFTAMA"]
EXTRA = BLOOD + BIGIMG + NOTHOME + ["DIAGSCRN","NODISP","LOV","WAITTIME","XRAY","TOTDIAG","TOTPROC","CARDMON"]
BASE = ["IMMEDR","ARRTIME","HOSPCODE","PATWT","AGE","SEX","ARREMS","INJURY","TEMPF","PULSE","RESPR","BPSYS","BPDIAS","POPCT","PAINSCALE","VDAYR","RFV1","RFV13D","ADMIT","DIEDED"]
XL = {2021: "work/nb/ED_2021_Redownload.xlsx", 2022: "work/nb/ED_2022_Complete.xlsx"}

def load(y):
    cols = list(dict.fromkeys(BASE + EXTRA))
    if y in SRC:
        d = pd.read_stata(SRC[y], convert_categoricals=False)
        d = d[[c for c in cols if c in d.columns]].copy()
        if "RFV13D" not in d.columns: d["RFV13D"] = d["RFV1"] // 10
        return d
    ws = load_workbook(XL[y], read_only=True).worksheets[0]
    it = ws.iter_rows(values_only=True); h = list(next(it)); idx = [h.index(c) for c in cols if c in h]
    rows = [[r[i] for i in idx] for r in it if r and r[0] is not None]
    d = pd.DataFrame(rows, columns=[h[i] for i in idx])
    return d.apply(pd.to_numeric, errors="coerce")

if __name__ == "__main__":
    frames, log, summ = {}, [], []
    for y in (2018, 2019, 2020, 2021, 2022):
        raw = load(y)
        o = clean(raw, y, [], [])                     # identical cleaning to the main model
        r = raw.loc[o.index]
        yes = lambda c: pd.to_numeric(r[c], errors="coerce") == 1
        blood = np.column_stack([yes(c) for c in BLOOD]).any(1)
        big = np.column_stack([yes(c) for c in BIGIMG]).any(1)
        nothome = np.column_stack([yes(c) for c in NOTHOME if c in r]).any(1)
        diag_known = pd.to_numeric(r["DIAGSCRN"], errors="coerce").isin([0, 1]) | pd.to_numeric(r["TOTDIAG"], errors="coerce").ge(0)
        disp_known = pd.to_numeric(r["NODISP"], errors="coerce") != 1
        left = yes("LWBS") | yes("LEFTAMA")
        keep = (diag_known & disp_known & ~left).values
        o["quick"] = ((~blood) & (~big) & (~nothome)).astype(int)
        o["lov"] = pd.to_numeric(r["LOV"], errors="coerce").where(lambda s: s >= 0).values
        o["waittime"] = pd.to_numeric(r["WAITTIME"], errors="coerce").where(lambda s: s >= 0).values
        n0 = len(o); o = o[keep]
        summ.append({"year": y, "cleaned rows": n0, "excluded: diagnostics blank": int((~diag_known.values).sum()),
                     "excluded: disposition blank": int((~disp_known.values).sum()), "excluded: LWBS or left AMA": int(left.values.sum()),
                     "rows used": len(o), "quick share (all)": round(o.quick.mean(), 3),
                     "quick share ESI 3-5": round(o[o.esi >= 3].quick.mean(), 3),
                     "quick and critical (should be 0)": int((o.quick & o.critical).sum())})
        frames[y] = o
    S = pd.DataFrame(summ).set_index("year").T; print(S.to_string())
    a = pd.concat(frames.values())
    print("\nquick share by ESI (all years, unweighted):"); print(a.groupby("esi").quick.mean().round(3).to_string())
    print("\nmedian length of visit (min) by ESI and quick:"); print(a.groupby(["esi","quick"]).lov.median().unstack().round(0).to_string())
    print("\nmedian wait to provider (min) by ESI and quick:"); print(a.groupby(["esi","quick"]).waittime.median().unstack().round(0).to_string())
    pd.to_pickle(frames, "work/quick/frames_quick.pkl"); S.to_csv("work/quick/quick_outcome_log.csv")
