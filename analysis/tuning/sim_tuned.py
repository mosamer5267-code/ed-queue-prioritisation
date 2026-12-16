import os
"""Paired simulation: protected promote with the current four-year model vs the tuned model.

Same queue model as the thesis (1 triage nurse, 3 doctors, priority queue, 104 days, 14 warm-up, Poisson arrivals with the
weighted 2022 hourly pattern, all 10,125 usable 2022 visits drawn by survey weight, lognormal doctor times CV 0.6,
scenario A: 40/30/22/14/10 min and critical x1.5; scenario B: 76/76/48/27/18 min, arrivals rescaled to the same
utilisation). Both models see identical patients, arrivals and service times (common random numbers).
"""
import sys, json, math, heapq, numpy as np, pandas as pd
from scipy import stats
REPS = int(sys.argv[1]) if len(sys.argv) > 1 else 30
F = pd.read_pickle("work/multi/out/frames.pkl"); d = F[2022].reset_index(drop=True)
S = pd.read_pickle("work/multi/out/scores.pkl")
OLD = np.asarray(S["scores"]["2018-2021 (all four years)"]); OLD_CUT = json.load(open("work/multi/simout/model_performance_2022.json"))["flag_cutoff"]
NEW = pd.read_pickle("work/tuning/tuned_scores_2022.pkl").risk.values; NEW_CUT = json.load(open("work/tuning/tuning_selected.json"))["cutoff"]
ESI, CRIT = d.esi.values.astype(int), d.critical.values.astype(int)
w = d.patwt.values / d.patwt.sum()
hour = np.array([d.patwt[d.hour == h].sum() for h in range(24)]); hour /= hour.sum()
SCN = {"A": ({1: 40, 2: 30, 3: 22, 4: 14, 5: 10}, 1.5, [100, 150, 165, 180]), "B": ({1: 76, 2: 76, 3: 48, 4: 27, 5: 18}, 1.0, [46.7, 70.1, 77.1, 84.1])}
DAYS, WARM, ND, CV = 104, 14, 3, 0.6

def make(seed, load, scn):
    mean, sev, _ = SCN[scn]; rng = np.random.default_rng(seed)
    c = rng.poisson(load * np.tile(hour, (DAYS, 1))); arr = []
    for dy in range(DAYS):
        for h in range(24):
            if c[dy, h]: arr.append(dy * 1440 + h * 60 + rng.random(c[dy, h]) * 60)
    arr = np.sort(np.concatenate(arr)); n = len(arr); idx = rng.choice(len(d), n, p=w)
    e, cr = ESI[idx], CRIT[idx]; m = np.array([mean[k] for k in range(1, 6)])[e - 1] * np.where(cr == 1, sev, 1.0)
    s2 = math.log(1 + CV ** 2); sv = np.exp(np.log(m) - s2 / 2 + math.sqrt(s2) * rng.standard_normal(n))
    t2 = math.log(1 + 0.25); tri = np.exp(np.log(4.0) - t2 / 2 + math.sqrt(t2) * rng.standard_normal(n))
    join = np.empty(n); f = 0.0
    for i in range(n): f = max(arr[i], f) + tri[i]; join[i] = f
    return dict(arr=arr, join=join, sv=sv, esi=e, crit=cr, old=(e >= 3) & (OLD[idx] >= OLD_CUT), new=(e >= 3) & (NEW[idx] >= NEW_CUT), n=n)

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
    x = np.asarray(x); return x.mean(), stats.t.ppf(.975, len(x) - 1) * x.std(ddof=1) / math.sqrt(len(x))

rows = []
for scn, (_, _, loads) in SCN.items():
    for k, ld in enumerate(loads):
        for rep in range(REPS):
            R = make(90000 + 1000 * k + rep + (0 if scn == "A" else 50000), ld, scn)
            b, o, nw = metr(R, run(R, None)), metr(R, run(R, R["old"])), metr(R, run(R, R["new"]))
            rows.append(dict(scn=scn, load=ld, rep=rep, util=b["util"], base=b["crit"],
                             save_old=b["crit"] - o["crit"], save_new=b["crit"] - nw["crit"], diff=o["crit"] - nw["crit"],
                             e12_old=o["esi12"] - b["esi12"], e12_new=nw["esi12"] - b["esi12"], p95_old=o["p95"] - b["p95"], p95_new=nw["p95"] - b["p95"]))
D = pd.DataFrame(rows); D.to_csv("work/tuning/sim_tuned_runs.csv", index=False)
out = []
for (scn, ld), g in D.groupby(["scn", "load"]):
    r = {"scenario": scn, "load": ld, "util": round(g.util.mean(), 3), "baseline_crit_wait": round(g.base.mean(), 1)}
    for k in ("save_old", "save_new", "diff"):
        m, h = ci(g[k]); r[k] = f"{m:.1f} ± {h:.1f}"
    for k in ("e12_old", "e12_new", "p95_old", "p95_new"):
        r[k] = round(g[k].mean(), 2)
    out.append(r)
O = pd.DataFrame(out); O.to_csv("work/tuning/sim_tuned_summary.csv", index=False)
pd.set_option("display.width", 220); print(O.to_string(index=False))
