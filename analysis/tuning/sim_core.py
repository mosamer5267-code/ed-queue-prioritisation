import os
"""Paired simulation: protected promote with the current four-year model vs the tuned model.

Same queue model as the thesis (1 triage nurse, 3 doctors, priority queue, 104 days, 14 warm-up, Poisson arrivals with the
weighted 2022 hourly pattern, all 10,125 usable 2022 visits drawn by survey weight, lognormal doctor times CV 0.6,
scenario A: 40/30/22/14/10 min and critical x1.5; scenario B: 76/76/48/27/18 min, arrivals rescaled to the same
utilisation). Both models see identical patients, arrivals and service times (common random numbers).
"""
import sys, json, math, heapq, numpy as np, pandas as pd
from scipy import stats
REPS = 30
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

