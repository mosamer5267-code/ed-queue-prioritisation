"""Out-of-sample check for RQ2 (defense fix).

The queue rule (protected promote) and the main model were chosen on simulations of 2022 visits. Here the same
simulation is run on 2018-2020 visits, scored OUT-OF-FOLD by the main model's own hospital-grouped 5-fold CV
(each visit scored by a forest that never saw its hospital), with the main model's fixed cutoff. 2022 is re-run
alongside with the same random numbers. 30 paired replications, scenarios A and B, four loads.
"""
import os, sys, json, math, heapq, numpy as np, pandas as pd
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "app"))
from sklearn.model_selection import GroupKFold
from train import make_rf
from edml import FEATURES_WITH_ESI
from scipy import stats

F = pd.read_pickle("work/multi/out/frames.pkl")
CFG = json.load(open("app/models/config.json")); CUT = CFG["flag_cutoff"]
# --- out-of-fold scores, identical procedure to train4.py ---------------------------------------------
tr = pd.concat([F[y] for y in (2018, 2019, 2020, 2021)], ignore_index=True)
g = tr.year.astype(str) + "_" + tr.hospcode.astype(str)
X, y = tr[FEATURES_WITH_ESI], tr.critical.values.astype(int)
oof = np.zeros(len(tr))
for a, b in GroupKFold(5).split(X, y, g):
    oof[b] = make_rf(20, "sqrt").fit(X.iloc[a], y[a]).predict_proba(X.iloc[b])[:, 1]
sub = (tr.esi >= 3).values
cut_check = float(np.quantile(oof[sub], 0.90))
print("cutoff from this OOF:", round(cut_check, 5), "| saved main-model cutoff:", round(CUT, 5))
tr["score"] = oof
pool_oos = tr[tr.year.isin([2018, 2019, 2020])].reset_index(drop=True)
S = pd.read_pickle("work/multi/out/scores.pkl")
pool_22 = F[2022].reset_index(drop=True).copy(); pool_22["score"] = np.asarray(S["scores"]["2018-2021 (all four years)"])

def stats_of(p):
    e = p.esi >= 3; c = p.critical == 1
    fl = e & (p.score >= CUT)
    return dict(visits=len(p), crit_esi35=int((e & c).sum()), flagged=float(fl[e].mean()),
                caught=float(fl[e & c].sum() / (e & c).sum()), precision=float(c[fl].mean()))
INFO = {"oos": stats_of(pool_oos), "2022": stats_of(pool_22), "cutoff": CUT, "cutoff_recomputed": cut_check}
print(INFO)

SCN = {"A": ({1: 40, 2: 30, 3: 22, 4: 14, 5: 10}, 1.5, [100, 150, 165, 180]), "B": ({1: 76, 2: 76, 3: 48, 4: 27, 5: 18}, 1.0, [46.7, 70.1, 77.1, 84.1])}
DAYS, WARM, ND, CV = 104, 14, 3, 0.6

def make(seed, load, scn, d):
    mean, sev, _ = SCN[scn]; rng = np.random.default_rng(seed)
    w = d.patwt.values / d.patwt.sum()
    hour = np.array([d.patwt[d.hour == h].sum() for h in range(24)]); hour /= hour.sum()
    c = rng.poisson(load * np.tile(hour, (DAYS, 1))); arr = []
    for dy in range(DAYS):
        for h in range(24):
            if c[dy, h]: arr.append(dy * 1440 + h * 60 + rng.random(c[dy, h]) * 60)
    arr = np.sort(np.concatenate(arr)); n = len(arr); idx = rng.choice(len(d), n, p=w)
    e = d.esi.values.astype(int)[idx]; cr = d.critical.values.astype(int)[idx]
    m = np.array([mean[k] for k in range(1, 6)])[e - 1] * np.where(cr == 1, sev, 1.0)
    s2 = math.log(1 + CV ** 2); sv = np.exp(np.log(m) - s2 / 2 + math.sqrt(s2) * rng.standard_normal(n))
    t2 = math.log(1 + 0.25); tri = np.exp(np.log(4.0) - t2 / 2 + math.sqrt(t2) * rng.standard_normal(n))
    join = np.empty(n); f = 0.0
    for i in range(n): f = max(arr[i], f) + tri[i]; join[i] = f
    return dict(arr=arr, join=join, sv=sv, esi=e, crit=cr, flag=(e >= 3) & (d.score.values[idx] >= CUT), n=n)

def run(R, flag):
    lvl = R["esi"].astype(float) if flag is None else np.where(flag, 2.5, R["esi"].astype(float))
    n, join, sv = R["n"], R["join"], R["sv"]; start = np.empty(n); docs = [0.0] * ND; q = []; nx = 0
    while nx < n or q:
        t = heapq.heappop(docs)
        if not q: t = max(t, join[nx])
        while nx < n and join[nx] <= t: heapq.heappush(q, (lvl[nx], nx)); nx += 1
        _, p = heapq.heappop(q); start[p] = t; heapq.heappush(docs, t + sv[p])
    return start

def metr(R, st):
    wt = st - R["arr"]; m = R["arr"] >= WARM * 1440; e, c = R["esi"], R["crit"]
    return {"crit": wt[m & (c == 1)].mean(), "esi12": wt[m & (e <= 2)].mean(), "p95": np.percentile(wt[m & (c == 0) & (e >= 3)], 95),
            "util": R["sv"][m].sum() / (ND * (DAYS - WARM) * 1440)}

def ci(x):
    x = np.asarray(x); return float(x.mean()), float(stats.t.ppf(.975, len(x) - 1) * x.std(ddof=1) / math.sqrt(len(x)))

rows = []
for pool_name, d in (("2018-2020 out-of-fold", pool_oos), ("2022 test year", pool_22)):
    for scn in ("A", "B"):
        for load in SCN[scn][2]:
            sv_, e12, p95, ut, base = [], [], [], [], []
            for r in range(30):
                R = make(9000 + r, load, scn, d)
                b = metr(R, run(R, None)); p = metr(R, run(R, R["flag"]))
                sv_.append(b["crit"] - p["crit"]); e12.append(p["esi12"] - b["esi12"]); p95.append(p["p95"] - b["p95"]); ut.append(b["util"]); base.append(b["crit"])
            m, h = ci(sv_)
            rows.append(dict(pool=pool_name, scenario=scn, load=load, util=float(np.mean(ut)), base_crit=float(np.mean(base)),
                             saved=m, saved_ci=h, esi12_extra=float(np.mean(e12)), esi12_extra_max=float(np.max(e12)),
                             p95_extra=float(np.mean(p95))))
            print(rows[-1], flush=True)
D = pd.DataFrame(rows); D.to_csv("results/out_of_sample/sim_oos_summary.csv", index=False)
json.dump(INFO, open("results/out_of_sample/oos_info.json", "w"), indent=1)
