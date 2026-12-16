import os
"""Fast-track routing test. Staff fixed at 4 clinicians: 3 main-ED doctors + 1 fast-track clinician.

Routing rules (who is sent to the fast-track queue at triage; ESI 1-2 and ML-flagged patients never are):
  esi45  : ESI 4-5 (the usual rule)
  quick  : QUICK label from the model (ESI 3-5)
  true   : visits that really were quick (ceiling, not achievable)
Variants: strict (each queue served only by its own staff) and flex (a free clinician takes from the other queue
when their own is empty; the fast-track clinician never takes ESI 1-2).
Reference: pooled4 = the same 4 clinicians as ONE queue with protected promote.
Main queue order: protected promote. Fast-track order: first come first served.
Everything else as sim_quick.py (same arrivals, patients, service times, common random numbers, 30 paired reps).
"""
import sys, math, heapq, json, numpy as np, pandas as pd
from collections import deque
sys.argv = sys.argv[:1] + ["30"] if len(sys.argv) < 2 else sys.argv
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_quick as Q
from scipy import stats

REPS = int(sys.argv[1]); WARM, DAYS = Q.WARM, Q.DAYS
POL = ["pooled4", "ft_esi45_strict", "ft_quick_strict", "ft_true_strict", "ft_esi45_flex", "ft_quick_flex", "ft_true_flex"]


def run(R, pol):
    n, join, sv, arr = R["n"], R["join"], R["service"], R["arr"]
    e, fl, lq, qk = R["esi"], R["flag"], R["lq"], R["quick"]
    lvl = np.where(fl, 2.5, e.astype(float))
    if pol in ("pooled4", "pooled3"):
        M, F, route, flex = int(pol[-1]), 0, np.zeros(n, bool), False
    else:
        _, rule, var = pol.split("_")
        M, F, flex = 3, 1, var == "flex"
        base = (e >= 3) & ~fl
        route = base & {"esi45": e >= 4, "quick": lq, "true": qk == 1}[rule]
    start = np.empty(n); main, ft = [], deque()
    free_m, free_f = M, F; done = []           # heap of (finish time, server type)
    nx = 0; t = 0.0
    def dispatch(t):
        nonlocal free_m, free_f
        while True:
            moved = False
            if free_f and (ft or (flex and main and main[0][0][0] >= 3)):
                p = ft.popleft() if ft else heapq.heappop(main)[1]
                start[p] = t; free_f -= 1; heapq.heappush(done, (t + sv[p], "f")); moved = True
            if free_m and (main or (flex and ft)):
                p = heapq.heappop(main)[1] if main else ft.popleft()
                start[p] = t; free_m -= 1; heapq.heappush(done, (t + sv[p], "m")); moved = True
            if not moved: return
    while nx < n or main or ft:
        ta = join[nx] if nx < n else math.inf
        tc = done[0][0] if done else math.inf
        if tc <= ta:
            t, kind = heapq.heappop(done)
            if kind == "m": free_m += 1
            else: free_f += 1
        else:
            t = ta
        while nx < n and join[nx] <= t:            # queue everyone who has arrived by now before choosing
            if route[nx]: ft.append(nx)
            else: heapq.heappush(main, ((lvl[nx], nx), nx))
            nx += 1
        dispatch(t)
    return start, route


def metr(R, st, route, servers):
    wt = st - R["arr"]; m = R["arr"] >= WARM * 1440; e, c, qk = R["esi"], R["crit"], R["quick"]
    s = lambda k: wt[m & k]
    return {"wait_all": s(np.ones_like(m)).mean(), "wait_esi12": s(e <= 2).mean(), "wait_critical": s(c == 1).mean(),
            "wait_quick": s(qk == 1).mean(), "wait_nonquick35": s((qk == 0) & (e >= 3)).mean(),
            "p95_all": np.percentile(s(np.ones_like(m)), 95), "p95_nonquick_esi3": np.percentile(s((qk == 0) & (e == 3)), 95),
            "routed_share": route[m].mean(), "routed_not_quick": (route[m] & (qk[m] == 0)).sum() / max(route[m].sum(), 1),
            "quick_caught": (route[m] & (qk[m] == 1)).sum() / max((qk[m] == 1).sum(), 1),
            "util": R["service"][m].sum() / (servers * (DAYS - WARM) * 1440)}


def ci(x):
    x = np.asarray(x); return x.mean(), stats.t.ppf(.975, len(x) - 1) * x.std(ddof=1) / math.sqrt(len(x))


ADDED = len(sys.argv) > 2 and sys.argv[2] == "added"
if ADDED:   # the fast-track clinician is EXTRA staff: compare against the 3 doctors alone
    POL = ["pooled3", "ft_esi45_strict", "ft_quick_strict", "ft_true_strict", "ft_esi45_flex", "ft_quick_flex", "ft_true_flex"]
TAG = "_added" if ADDED else ""

if __name__ == "__main__":
    rows = []
    for rlabel, ratio in [("LOV ratio", Q.R_LOV), ("0.75", {k: 0.75 for k in range(1, 6)})]:
        for scn in ("A_assumed", "B_wrede"):
            for k, u in enumerate([0.50, 0.74, 0.82, 0.89]):
                Q.ND = 3 if ADDED else 4; load = Q.load_for_util(scn, ratio, u)
                for rep in range(REPS):
                    R = Q.make(7000 + 1000 * k + rep + (0 if scn[0] == "A" else 50000), load, scn, ratio)
                    for p in POL:
                        st, route = run(R, p); r = metr(R, st, route, 3 if ADDED else 4)
                        r.update(ratio=rlabel, scenario=scn, target_util=u, policy=p, rep=rep); rows.append(r)
        print("done", rlabel, flush=True)
    D = pd.DataFrame(rows); D.to_csv(f"work/quick/fasttrack{TAG}_runs.csv", index=False)
    out = []
    for (rl, scn, u), g in D.groupby(["ratio", "scenario", "target_util"]):
        b = g[g.policy == POL[0]].set_index("rep")
        for p in POL:
            x = g[g.policy == p].set_index("rep")
            sa, sah = ci(b.wait_all - x.wait_all); sc, sch = ci(b.wait_critical - x.wait_critical)
            e12, _ = ci(x.wait_esi12 - b.wait_esi12); nq, nqh = ci(x.p95_nonquick_esi3 - b.p95_nonquick_esi3)
            sq, _ = ci(b.wait_quick - x.wait_quick)
            out.append(dict(ratio=rl, scenario=scn, util=round(b.util.mean(), 2), policy=p,
                            wait_all=round(x.wait_all.mean(), 1), saved_vs_pooled=f"{sa:.1f} ±{sah:.1f}",
                            quick_wait=round(x.wait_quick.mean(), 1), quick_saved=round(sq, 1),
                            critical_saved=f"{sc:.1f} ±{sch:.1f}", esi12_extra=round(e12, 2),
                            nonquick_esi3_p95_extra=f"{nq:.0f} ±{nqh:.0f}", routed=round(x.routed_share.mean(), 3),
                            routed_not_quick=round(x.routed_not_quick.mean(), 3), quick_caught=round(x.quick_caught.mean(), 3),
                            safe_vs_pooled=bool(e12 <= 2 and nq <= 10 and sc >= -2)))
    O = pd.DataFrame(out); O.to_csv(f"work/quick/fasttrack{TAG}_summary.csv", index=False)
    pd.set_option("display.width", 260); pd.set_option("display.max_rows", 200)
    print(O.to_string(index=False))
