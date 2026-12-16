import os, sys, numpy as np, pandas as pd, json
RANGES = {"temp": (90, 108), "pulse": (20, 250), "resp": (4, 70), "bpsys": (40, 260), "bpdias": (20, 180), "popct": (50, 100), "pain": (0, 10)}
MISSING_FLAGS = ["temp", "pulse", "resp", "bpsys", "popct", "pain"]
NEEDED = ["IMMEDR","ARRTIME","HOSPCODE","PATWT","AGE","SEX","ARREMS","INJURY","TEMPF","PULSE","RESPR","BPSYS","BPDIAS","POPCT","PAINSCALE","VDAYR","RFV1","RFV13D","ADMIT","DIEDED"]
SRC = {2018:"work/nhamcs_new/z2018/ED2018-stata.dta", 2019:"work/nhamcs_new/z2019/ED2019-stata.dta", 2020:"work/nhamcs_new/z2020/ed2020-stata.dta"}
CACHE = {2021:"work/nb/full_out/_cache_ED_2021_Redownload.xlsx.pkl", 2022:"work/nb/full_out/_cache_ED_2022_Complete.xlsx.pkl"}
def load(y):
    if y in SRC:
        d = pd.read_stata(SRC[y], convert_categoricals=False)
        d = d[[c for c in NEEDED if c in d.columns]].copy()
        if "RFV13D" not in d.columns: d["RFV13D"] = d["RFV1"] // 10   # 2018 has only RFV1; relation checked on 2019/2020
        return d
    return pd.read_pickle(CACHE[y])
def rng_missing(s, lo, hi):
    s = pd.to_numeric(s, errors="coerce"); return s.where((s >= lo) & (s <= hi))
def clean(raw, year, log, vitlog):
    d = raw.copy(); n0 = len(d); row = {"year": year, "raw rows": n0}
    im = d["IMMEDR"]
    row["no triage level (0/7/unknown/blank)"] = int((~im.isin([1,2,3,4,5])).sum())
    for k, lab in [(0,"IMMEDR=0 no triage this visit"),(7,"IMMEDR=7 ESA does not triage"),(-8,"IMMEDR=-8 unknown"),(-9,"IMMEDR=-9 blank")]: row[lab] = int((im==k).sum())
    d = d[im.isin([1,2,3,4,5])]; row["after triage level 1-5"] = len(d)
    t = pd.to_numeric(d["ARRTIME"], errors="coerce"); ok = t.between(0,2359) & ((t % 100) < 60)
    row["invalid arrival time"] = int((~ok).sum()); d = d[ok]
    ok = d["HOSPCODE"].notna() & (d["HOSPCODE"] >= 0); row["missing hospital code"] = int((~ok).sum()); d = d[ok]
    ok = pd.to_numeric(d["PATWT"], errors="coerce") > 0; row["non-positive weight"] = int((~ok).sum()); d = d[ok]
    row["final rows"] = len(d); row["share of raw kept"] = len(d)/n0
    o = pd.DataFrame(index=d.index)
    o["age"] = pd.to_numeric(d["AGE"], errors="coerce").where(lambda s: s >= 0)
    o["female"] = (d["SEX"]==1).astype(float); o["ambulance"] = (d["ARREMS"]==1).astype(float); o["injury"] = (d["INJURY"]==1).astype(float)
    src = {"temp": pd.to_numeric(d["TEMPF"], errors="coerce")/10, "pulse": d["PULSE"], "resp": d["RESPR"], "bpsys": d["BPSYS"], "bpdias": d["BPDIAS"], "popct": d["POPCT"], "pain": d["PAINSCALE"]}
    for k,(lo,hi) in RANGES.items():
        s = pd.to_numeric(src[k], errors="coerce"); o[k] = s.where((s>=lo)&(s<=hi))
        vitlog.append({"year": year, "variable": k, "rows": len(d), "missing/out-of-range set to missing": int(o[k].isna().sum()), "share": float(o[k].isna().mean())})
    for c in MISSING_FLAGS: o[f"{c}_miss"] = o[c].isna().astype(float)
    tt = pd.to_numeric(d["ARRTIME"]).astype(int); o["hour"] = (tt//100).astype(float)
    o["weekend"] = d["VDAYR"].isin([1,7]).astype(float)
    rfv = pd.to_numeric(d["RFV13D"], errors="coerce"); o["rfv_grp"] = (rfv//100).where(rfv>=0)
    o["esi"] = d["IMMEDR"].astype(float)
    admit = pd.to_numeric(d["ADMIT"], errors="coerce"); died = pd.to_numeric(d["DIEDED"], errors="coerce")
    o["critical"] = (admit.isin([1,3,5]) | (died==1)).astype(int)
    o["hospcode"] = d["HOSPCODE"].astype("int64").values + year*10000; o["patwt"] = pd.to_numeric(d["PATWT"]).values; o["year"] = year
    row["critical visits"] = int(o.critical.sum()); row["critical share"] = float(o.critical.mean())
    row["critical among ESI 3-5"] = int(o[o.esi>=3].critical.sum()); row["visits ESI 3-5"] = int((o.esi>=3).sum())
    log.append(row); return o
if __name__ == "__main__":
    # check the 2018 RFV1->RFV13D rule on the years that have both
    for y in (2019, 2020):
        d = pd.read_stata(SRC[y], convert_categoricals=False); ok = (d.RFV1//10 == d.RFV13D)[d.RFV13D>=0].mean(); g=((d.RFV1//1000)==(d.RFV13D//100))[d.RFV13D>=0].mean(); print(y, "RFV13D==RFV1//10:", round(float(ok),4), "| model feature rfv_grp identical:", round(float(g),4))
    log, vit, frames = [], [], {}
    for y in (2018,2019,2020,2021,2022):
        frames[y] = clean(load(y), y, log, vit)
    L = pd.DataFrame(log).set_index("year").T; V = pd.DataFrame(vit)
    os.makedirs("work/multi/out", exist_ok=True)
    L.to_csv("work/multi/out/cleaning_log_by_year.csv"); V.to_csv("work/multi/out/cleaning_vitals_by_year.csv", index=False)
    pd.set_option("display.width",250); print(L.to_string()); print(V.pivot(index="variable",columns="year",values="share").round(3).to_string())
    pd.to_pickle(frames, "work/multi/out/frames.pkl")
