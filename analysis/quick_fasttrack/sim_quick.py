import os
"""Does serving predicted-quick patients sooner lower the average wait, within the thesis safety limits?

Same queue model as the thesis (1 triage nurse, 3 doctors, priority queue, 104 days, 14 warm-up, Poisson arrivals with the
weighted 2022 hourly pattern, patients drawn by PATWT, lognormal service CV 0.6, common random numbers, 30 paired reps).
New: doctor time depends on whether the visit really was quick. Within each ESI level, quick visits take
r_e x the time of non-quick visits, with the ESI mean kept at the scenario value (so utilisation is unchanged).
r_e = median length-of-visit ratio quick / non-quick in 2018-2021 (main run) and 0.75 (sensitivity: much smaller gap,
because length of visit also includes time waiting for tests, so it overstates the doctor-time difference).
Patient pool: 2022 visits with a known quick outcome (LWBS, left AMA and blank items excluded).
"""
import json, math, heapq, sys, numpy as np, pandas as pd
from scipy import stats
SEED, REPS = 2026, int(sys.argv[1]) if len(sys.argv) > 1 else 30
DAYS, WARM, ND = 104, 14, 3
LOADS_A, UTILS_B = [100, 150, 165, 180], None
SCN = {"A_assumed": {"mean": {1: 40, 2: 30, 3: 22, 4: 14, 5: 10}, "sev": 1.5},
       "B_wrede": {"mean": {1: 76, 2: 76, 3: 48, 4: 27, 5: 18}, "sev": 1.0}}
TRI_M, TRI_CV, CV = 4.0, 0.5, 0.6
POL = ["baseline", "protected_promote", "pp_quick_within_esi", "pp_quick_ahead", "quick_ahead_guard60", "quick_ahead_guard30",
       "fast_track_doctor", "quick_ahead_true"]
# Safety limits. The first two are the thesis limits. The last two were ADDED after a 2-replication smoke test showed that
# quick-first can starve complex ESI 3 patients while the thesis tail measure (all non-critical ESI 3-5) still improves:
# they apply the same 10-minute and 2-minute ideas to the group that pays for quick-first.
SAFE_ESI12, SAFE_TAIL, SAFE_NONQUICK3, SAFE_CRIT = 2.0, 10.0, 10.0, 2.0

Q = pd.read_pickle("work/quick/frames_quick.pkl")
F = pd.read_pickle("work/multi/out/frames.pkl"); S = pd.read_pickle("work/multi/out/scores.pkl")
cut_crit = json.load(open("work/multi/simout/model_performance_2022.json"))["flag_cutoff"]
risk_all = pd.Series(S["scores"]["2018-2021 (all four years)"], index=F[2022].index)
qres = json.load(open("work/quick/quick_model_results.json")); cut_q = qres["cutoff"]
pq = pd.read_pickle("work/quick/pquick_2022.pkl").pquick
d = Q[2022].copy(); d["risk"] = risk_all.loc[d.index].values; d["pquick"] = pq.reindex(d.index).fillna(0).values
tr = pd.concat([Q[y] for y in (2018, 2019, 2020, 2021)])
med = tr.groupby(["esi", "quick"]).lov.median().unstack()
R_LOV = {int(e): float(med.loc[e, 1] / med.loc[e, 0]) for e in med.index}
w = d.patwt.values / d.patwt.sum()
hour = np.array([d.patwt[d.hour == h].sum() for h in range(24)]); hour /= hour.sum()
ESI, RISK, CRIT, QK, PQ = d.esi.values.astype(int), d.risk.values, d.critical.values, d.quick.values, d.pquick.values
QSHARE = {e: float((w * (QK == 1) * (ESI == e)).sum() / (w * (ESI == e)).sum()) for e in range(1, 6)}

def svc_mean(scn, ratio, esi, quick, crit):
    s = SCN[scn]; T = np.array([s["mean"][e] for e in range(1, 6)])[esi - 1]
    r = np.array([ratio[e] for e in range(1, 6)])[esi - 1]; q = np.array([QSHARE[e] for e in range(1, 6)])[esi - 1]
    tn = T / (q * r + 1 - q)
    return np.where(quick == 1, r * tn, tn) * np.where(crit == 1, s["sev"], 1.0)

def load_for_util(scn, ratio, util):
    return util * ND * 1440 / float((svc_mean(scn, ratio, ESI, QK, CRIT) * w).sum())

def make(seed, load, scn, ratio):
    rng = np.random.default_rng(seed)
    c = rng.poisson(load * hour[None, :].repeat(DAYS, 0)); arr = []
    for dy in range(DAYS):
        for h in range(24):
            if c[dy, h]: arr.append(dy * 1440 + h * 60 + rng.random(c[dy, h]) * 60)
    arr = np.sort(np.concatenate(arr)); n = len(arr); idx = rng.choice(len(d), n, p=w)
    esi, risk, crit, qk, pqk = ESI[idx], RISK[idx], CRIT[idx], QK[idx], PQ[idx]
    m = svc_mean(scn, ratio, esi, qk, crit); s2 = math.log(1 + CV ** 2)
    service = np.exp(np.log(m) - s2 / 2 + math.sqrt(s2) * rng.standard_normal(n))
    tri = np.exp(np.log(TRI_M) - math.log(1 + TRI_CV ** 2) / 2 + math.sqrt(math.log(1 + TRI_CV ** 2)) * rng.standard_normal(n))
    te = np.empty(n); f = 0.0
    for i in range(n): f = max(arr[i], f) + tri[i]; te[i] = f
    return dict(arr=arr, join=te, service=service, esi=esi, crit=crit, quick=qk, n=n,
                flag=(esi >= 3) & (risk >= cut_crit), lq=(esi >= 3) & (pqk >= cut_q))

def keys(pol, R):
    e, fl, lq, qk, i = R["esi"].astype(float), R["flag"], R["lq"], R["quick"], np.arange(R["n"])
    lvl = np.where(fl, 2.5, e)
    if pol == "baseline": return list(zip(e, i))
    if pol == "protected_promote": return list(zip(lvl, i))
    if pol == "pp_quick_within_esi": return list(zip(lvl, np.where(lq & ~fl, 0, 1), i))
    if pol == "pp_quick_ahead": return list(zip(np.where(fl, 2.5, np.where(lq, 2.75, e)), i))
    if pol == "quick_ahead_true": return list(zip(np.where(fl, 2.5, np.where((qk == 1) & (e >= 3), 2.75, e)), i))
    raise ValueError(pol)

def run_dyn(R, pol):
    """Time-dependent rules.
    quick_ahead_guardG: like pp_quick_ahead, but a non-quick, unflagged ESI 3-5 patient who has waited G minutes or more
        is served before any quick-labelled patient (aging guard against starvation).
    fast_track_doctor: doctor 1 of 3 serves ESI 1-2 or flagged patients if any wait, else the longest-waiting quick-labelled patient, else the
        main queue; doctors 2-3 follow protected promote.
    """
    n, join, sv, arr = R["n"], R["join"], R["service"], R["arr"]
    e, fl, lq = R["esi"].astype(float), R["flag"], R["lq"]
    lvl = np.where(fl, 2.5, e)
    if pol.startswith("quick_ahead_guard"):
        G = float(pol.replace("quick_ahead_guard", "")); K = keys("pp_quick_ahead", R)
    else:
        G = None; K = list(zip(lvl, np.arange(n)))
    from collections import deque
    start = np.empty(n); taken = np.zeros(n, bool); docs = [(0.0, k) for k in range(ND)]; heapq.heapify(docs)
    main, quickq, old = [], deque(), deque(); nx = 0; nq = 0
    def top(h):
        while h and taken[h[0][1]]: heapq.heappop(h)
        return h[0] if h else None
    def front(dq):
        while dq and taken[dq[0]]: dq.popleft()
        return dq[0] if dq else None
    while nx < n or nq:
        t, dk = heapq.heappop(docs)
        if not nq: t = max(t, join[nx])
        while nx < n and join[nx] <= t:
            heapq.heappush(main, (K[nx], nx))
            if lq[nx] and not fl[nx]: quickq.append(nx)
            elif e[nx] >= 3 and not fl[nx]: old.append(nx)
            nx += 1; nq += 1
        m = top(main); p = m[1]
        if G is not None and m[0][0] >= 2.75:
            o = front(old)
            if o is not None and t - arr[o] >= G: p = o
        elif G is None and dk == 0 and m[0][0] > 2.5:
            qf = front(quickq)
            if qf is not None: p = qf
        taken[p] = True; nq -= 1; start[p] = t; heapq.heappush(docs, (t + sv[p], dk))
    return start

def run(R, pol):
    if pol.startswith("quick_ahead_guard") or pol == "fast_track_doctor": return run_dyn(R, pol)
    K = keys(pol, R); n, join, sv = R["n"], R["join"], R["service"]
    start = np.empty(n); docs = [0.0] * ND; q = []; nx = 0
    while nx < n or q:
        t = heapq.heappop(docs)
        if not q: t = max(t, join[nx])
        while nx < n and join[nx] <= t: heapq.heappush(q, (K[nx], nx)); nx += 1
        _, p = heapq.heappop(q); start[p] = t; heapq.heappush(docs, t + sv[p])
    return start

def metr(R, st):
    wt = st - R["arr"]; m = R["arr"] >= WARM * 1440; e, c, qk = R["esi"], R["crit"], R["quick"]
    s = lambda k: wt[m & k]
    return {"wait_all": s(np.ones_like(m)).mean(), "wait_esi35": s(e >= 3).mean(), "wait_critical": s(c == 1).mean(),
            "wait_esi12": s(e <= 2).mean(), "p95_noncrit35": np.percentile(s((c == 0) & (e >= 3)), 95),
            "wait_nonquick35": s((qk == 0) & (e >= 3)).mean(), "p95_nonquick_esi3": np.percentile(s((qk == 0) & (e == 3)), 95),
            "util": R["service"][m].sum() / (ND * (DAYS - WARM) * 1440)}

def cell(scn, load, ratio, base_seed, rlabel):
    rows = []
    for rep in range(REPS):
        R = make(base_seed + rep, load, scn, ratio)
        for p in POL:
            r = metr(R, run(R, p)); r.update(scenario=scn, load=round(load, 1), policy=p, rep=rep, ratio=rlabel); rows.append(r)
    return rows

def ci(x):
    x = np.asarray(x); h = stats.t.ppf(.975, len(x) - 1) * x.std(ddof=1) / math.sqrt(len(x)); return x.mean(), h

if __name__ == "__main__":
    print("quick share by ESI (2022, weighted):", {k: round(v, 3) for k, v in QSHARE.items()})
    print("doctor-time ratio quick/non-quick from length of visit:", {k: round(v, 2) for k, v in R_LOV.items()})
    rows = []
    for rlabel, ratio in [("LOV ratio", R_LOV), ("0.75", {e: 0.75 for e in range(1, 6)})]:
        for k, ld in enumerate(LOADS_A):
            rows += cell("A_assumed", ld, ratio, 1000 * (k + 1), rlabel)
        uA = pd.DataFrame([r for r in rows if r["scenario"] == "A_assumed" and r["ratio"] == rlabel and r["policy"] == "baseline"]).groupby("load").util.mean()
        for k, (ld, u) in enumerate(uA.items()):
            rows += cell("B_wrede", load_for_util("B_wrede", ratio, u), ratio, 5000 + 1000 * k, rlabel)
        print("done", rlabel, flush=True)
    df = pd.DataFrame(rows); df.to_csv("work/quick/quick_sim_runs.csv", index=False)
    out = []
    for (rl, scn, ld), g in df.groupby(["ratio", "scenario", "load"]):
        b = g[g.policy == "baseline"].set_index("rep"); pp = g[g.policy == "protected_promote"].set_index("rep")
        for p in POL[1:]:
            x = g[g.policy == p].set_index("rep")
            sa, sah = ci(b.wait_all - x.wait_all); s35, _ = ci(b.wait_esi35 - x.wait_esi35)
            sc, sch = ci(b.wait_critical - x.wait_critical); e12, _ = ci(x.wait_esi12 - b.wait_esi12)
            tl, tlh = ci(x.p95_noncrit35 - b.p95_noncrit35); vpp, vpph = ci(pp.wait_all - x.wait_all)
            nq3, nq3h = ci(x.p95_nonquick_esi3 - b.p95_nonquick_esi3)
            out.append(dict(ratio=rl, scenario=scn, load=ld, util=round(b.util.mean(), 3), policy=p,
                            base_wait_all=round(b.wait_all.mean(), 1), saved_all=round(sa, 2), saved_all_ci=round(sah, 2),
                            saved_vs_pp=round(vpp, 2), saved_vs_pp_ci=round(vpph, 2), saved_esi35=round(s35, 2),
                            saved_critical=round(sc, 2), saved_critical_ci=round(sch, 2), esi12_extra=round(e12, 2),
                            tail_extra=round(tl, 2), tail_extra_ci=round(tlh, 2), p95_nonquick_esi3_extra=round(nq3, 1),
                            p95_nonquick_esi3_extra_ci=round(nq3h, 1),
                            safe_thesis=bool(e12 <= SAFE_ESI12 and tl <= SAFE_TAIL),
                            safe=bool(e12 <= SAFE_ESI12 and tl <= SAFE_TAIL and nq3 <= SAFE_NONQUICK3 and -sc <= SAFE_CRIT)))
    O = pd.DataFrame(out); O.to_csv("work/quick/quick_sim_summary.csv", index=False)
    pd.set_option("display.width", 250); pd.set_option("display.max_rows", 200)
    print(O.drop(columns=["saved_all_ci", "saved_vs_pp_ci", "saved_critical_ci", "tail_extra_ci", "p95_nonquick_esi3_extra_ci", "saved_esi35"]).to_string(index=False))
    json.dump({"R_LOV": R_LOV, "QSHARE": QSHARE, "cut_crit": cut_crit, "cut_quick": cut_q, "reps": REPS}, open("work/quick/quick_sim_settings.json", "w"), indent=1)
