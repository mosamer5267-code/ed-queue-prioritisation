# %% [markdown]
# # ED triage queue simulation: protected promote with the deployed random forest
#
# **What this notebook does**
# 1. Cleans the NHAMCS 2021 and 2022 ED files (same rules as the thesis project).
# 2. Trains the *deployed* random forest on 2021 only (the same settings as the prototype app) and fixes the flag cutoff from out-of-fold 2021 scores.
# 3. Scores 2022 once and reports how the fixed-cutoff flag performs.
# 4. Runs a discrete-event queue simulation (1 triage nurse, 3 doctors) for 7 policies with paired replications, at four loads, under two doctor-time scenarios:
#    * **Scenario A (assumed times):** 40/30/22/14/10 minutes for ESI 1-5, critical patients take 1.5x as long.
#    * **Scenario B (published times):** mean physician time per patient from Wrede, Wrede and Behringer (J Clin Med 2020; 76 min for ESI 1+2, 48, 27 and 18 for ESI 3, 4, 5), with arrivals rescaled to the *same doctor utilisation* as Scenario A.
# 5. Adds sensitivity runs: flag rate, severity effect, hybrid threshold.
#
# **Important notes**
# * NHAMCS has no doctor-time field, so Scenario A times are assumptions and Scenario B times come from a single German university ED. Neither is measured on NHAMCS patients.
# * Every number the notebook prints is produced by the code below; none is typed in.
# * Run all cells top to bottom. Upload `ED_2021_Redownload.xlsx` and `ED_2022_Complete.xlsx` when asked (Colab) or place them next to the notebook.

# %%
import os, sys, json, time, heapq, math, warnings, zipfile
from collections import defaultdict
import numpy as np, pandas as pd
import matplotlib
matplotlib.use("Agg") if os.environ.get("NB_HEADLESS") else None
import matplotlib.pyplot as plt
from scipy import stats
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.pipeline import make_pipeline
from sklearn.model_selection import GroupKFold
from sklearn.metrics import roc_auc_score, average_precision_score
warnings.filterwarnings("ignore")

# ---- settings (change only here) ----
SEED = 2026
REPS = int(os.environ.get("NB_REPS", 30))        # paired replications per load
DAYS, WARM = 104, 14                              # simulated days; warm-up days excluded
N_DOCTORS = 3
LOADS_A = [100, 150, 165, 180]                    # arrivals per day, Scenario A
FLAG_QUANTILE = 0.90                              # cutoff = 90th percentile of out-of-fold 2021 risk among ESI 3-5
SAFE_ESI12_EXTRA = 2.0                            # minutes (safety limit, ESI 1-2)
SAFE_TAIL_EXTRA = 10.0                            # minutes (safety limit, 95th percentile non-critical ESI 3-5)
MEANINGFUL_SAVING = 1.0                           # minutes
HYBRID_HI, HYBRID_LO = 40, 20                     # hybrid: switch to risk ranking at >=40 waiting, back below 20
RUN_EXTRA = os.environ.get("NB_EXTRA", "1") == "1"
OUTDIR = os.environ.get("NB_OUT", "sim_outputs"); os.makedirs(OUTDIR, exist_ok=True)

SCENARIOS = {
    "A_assumed": {"mean": {1: 40, 2: 30, 3: 22, 4: 14, 5: 10}, "cv": 0.6, "severity": 1.5,
                  "label": "Assumed times (40/30/22/14/10 min, critical x1.5)"},
    "B_wrede":   {"mean": {1: 76, 2: 76, 3: 48, 4: 27, 5: 18}, "cv": 0.6, "severity": 1.0,
                  "label": "Published times (Wrede 2020: 76/76/48/27/18 min), no extra severity factor"},
}
TRIAGE_MEAN, TRIAGE_CV = 4.0, 0.5
POLICIES = ["baseline", "promote", "protected_promote", "esi_ml_tiebreak", "esi1_then_risk", "hybrid", "oracle"]
print("settings ok | REPS =", REPS, "| outputs ->", OUTDIR)

# %% [markdown]
# ## 1. Load and clean the data

# %%
F21, F22 = "ED_2021_Redownload.xlsx", "ED_2022_Complete.xlsx"
F21 = os.environ.get("NB_F21", F21); F22 = os.environ.get("NB_F22", F22)
if not (os.path.exists(F21) and os.path.exists(F22)):
    try:
        from google.colab import files
        print("Upload the two NHAMCS Excel files:"); files.upload()
    except ImportError:
        raise SystemExit("Place ED_2021_Redownload.xlsx and ED_2022_Complete.xlsx next to this notebook.")

NEEDED = ["IMMEDR", "ARRTIME", "HOSPCODE", "PATWT", "AGE", "SEX", "ARREMS", "INJURY", "TEMPF", "PULSE", "RESPR",
          "BPSYS", "BPDIAS", "POPCT", "PAINSCALE", "VDAYR", "RFV13D", "ADMIT", "DIEDED"]

def load(path):
    cache = os.path.join(OUTDIR, "_cache_" + os.path.basename(path) + ".pkl")
    if os.path.exists(cache) and os.environ.get("NB_CACHE"):
        return pd.read_pickle(cache)
    d = pd.read_excel(path, sheet_name=0, usecols=lambda c: c in NEEDED)
    if os.environ.get("NB_CACHE"): d.to_pickle(cache)
    return d

RANGES = {"temp": (90, 108), "pulse": (20, 250), "resp": (4, 70), "bpsys": (40, 260), "bpdias": (20, 180),
          "popct": (50, 100), "pain": (0, 10)}
MISSING_FLAGS = ["temp", "pulse", "resp", "bpsys", "popct", "pain"]
FEATURES = (["age", "female", "ambulance", "injury"] + list(RANGES) + [f"{c}_miss" for c in MISSING_FLAGS]
            + ["hour", "weekend", "rfv_grp", "esi"])

def _rng_missing(s, lo, hi):
    s = pd.to_numeric(s, errors="coerce"); return s.where((s >= lo) & (s <= hi))

def clean(raw, log):
    d = raw.copy(); log.append(("raw rows", len(d)))
    d = d[d["IMMEDR"].isin([1, 2, 3, 4, 5])]; log.append(("valid ESI 1-5", len(d)))
    t = pd.to_numeric(d["ARRTIME"], errors="coerce"); d = d[t.between(0, 2359) & ((t % 100) < 60)]
    log.append(("valid arrival time", len(d)))
    d = d[d["HOSPCODE"].notna() & (d["HOSPCODE"] >= 0)]; log.append(("hospital code present", len(d)))
    d = d[pd.to_numeric(d["PATWT"], errors="coerce") > 0]; log.append(("positive survey weight", len(d)))
    o = pd.DataFrame(index=d.index)
    o["age"] = pd.to_numeric(d["AGE"], errors="coerce").where(lambda s: s >= 0)
    o["female"] = (d["SEX"] == 1).astype(float); o["ambulance"] = (d["ARREMS"] == 1).astype(float)
    o["injury"] = (d["INJURY"] == 1).astype(float)
    o["temp"] = _rng_missing(pd.to_numeric(d["TEMPF"], errors="coerce") / 10, *RANGES["temp"])
    o["pulse"] = _rng_missing(d["PULSE"], *RANGES["pulse"]); o["resp"] = _rng_missing(d["RESPR"], *RANGES["resp"])
    o["bpsys"] = _rng_missing(d["BPSYS"], *RANGES["bpsys"]); o["bpdias"] = _rng_missing(d["BPDIAS"], *RANGES["bpdias"])
    o["popct"] = _rng_missing(d["POPCT"], *RANGES["popct"]); o["pain"] = _rng_missing(d["PAINSCALE"], *RANGES["pain"])
    for c in MISSING_FLAGS: o[f"{c}_miss"] = o[c].isna().astype(float)
    t = pd.to_numeric(d["ARRTIME"]).astype(int); o["hour"] = (t // 100).astype(float)
    o["weekend"] = d["VDAYR"].isin([1, 7]).astype(float)
    rfv = pd.to_numeric(d["RFV13D"], errors="coerce"); o["rfv_grp"] = (rfv // 100).where(rfv >= 0)
    o["esi"] = d["IMMEDR"].astype(float)
    admit = pd.to_numeric(d["ADMIT"], errors="coerce"); died = pd.to_numeric(d["DIEDED"], errors="coerce")
    o["critical"] = (admit.isin([1, 3, 5]) | (died == 1)).astype(int)   # ICU, OR, cath lab, or death in the ED
    o["hospcode"] = d["HOSPCODE"].values; o["patwt"] = pd.to_numeric(d["PATWT"]).values
    return o

t0 = time.time(); log21, log22 = [], []
d21 = clean(load(F21), log21); d22 = clean(load(F22), log22)
if os.environ.get("NB_MULTI"):   # train on 2018-2021 (cleaned by work/multi/prep.py with identical rules)
    _F = pd.read_pickle("work/multi/out/frames.pkl")
    d21 = pd.concat([_F[y] for y in (2018, 2019, 2020, 2021)]).reset_index(drop=True)
    d22 = _F[2022].reset_index(drop=True); print("MULTI-YEAR training rows:", len(d21))
print(f"loaded in {time.time()-t0:.0f}s")
cl = pd.DataFrame({"step": [s for s, _ in log21], "2021 rows": [n for _, n in log21], "2022 rows": [n for _, n in log22]})
print(cl.to_string(index=False))
print(f"\n2021: {len(d21)} visits, {d21.critical.sum()} critical ({d21.critical.mean():.1%})")
print(f"2022: {len(d22)} visits, {d22.critical.sum()} critical ({d22.critical.mean():.1%})")
cl.to_csv(f"{OUTDIR}/cleaning_log.csv", index=False)

# %% [markdown]
# ## 2. Train the deployed random forest (2021) and fix the flag cutoff
# Settings equal those of the prototype app: 400 trees, minimum leaf 20, square-root features, median imputation. The flag cutoff is the 90th percentile of **out-of-fold** 2021 risk among ESI 3-5 patients (5-fold, grouped by hospital). It is then applied unchanged to 2022.

# %%
def make_rf():
    return make_pipeline(SimpleImputer(strategy="median"),
                         RandomForestClassifier(n_estimators=400, min_samples_leaf=20, max_features="sqrt",
                                                n_jobs=-1, random_state=SEED))
t0 = time.time()
X21, y21, g21 = d21[FEATURES], d21.critical.values, d21.hospcode.values
oof = np.zeros(len(d21))
for tr, va in GroupKFold(5).split(X21, y21, g21):
    m = make_rf().fit(X21.iloc[tr], y21[tr]); oof[va] = m.predict_proba(X21.iloc[va])[:, 1]
rf = make_rf().fit(X21, y21)
sub21 = (d21.esi >= 3).values
cutoff = float(np.quantile(oof[sub21], FLAG_QUANTILE))
p22 = rf.predict_proba(d22[FEATURES])[:, 1]
d22 = d22.assign(risk=p22)
y22 = d22.critical.values; sub22 = (d22.esi >= 3).values
flag22 = sub22 & (p22 >= cutoff); crit35 = sub22 & (y22 == 1)
perf = {
    "cv2021_auroc": roc_auc_score(y21, oof), "cv2021_auprc": average_precision_score(y21, oof),
    "flag_cutoff": cutoff,
    "test2022_auroc": roc_auc_score(y22, p22), "test2022_auprc": average_precision_score(y22, p22),
    "test2022_auroc_esi35": roc_auc_score(y22[sub22], p22[sub22]),
    "esi_only_auroc_esi35": 1 - roc_auc_score(y22[sub22], d22.esi.values[sub22]),
    "flagged_share_esi35": flag22.sum() / sub22.sum(), "n_flagged": int(flag22.sum()),
    "n_critical_esi35": int(crit35.sum()), "critical_esi35_caught": flag22[crit35].sum() / crit35.sum(),
    "precision_of_flag": (flag22 & (y22 == 1)).sum() / flag22.sum(),
}
for k, v in perf.items(): print(f"{k:28s} {v:.4f}" if isinstance(v, float) else f"{k:28s} {v}")
print(f"(training took {time.time()-t0:.0f}s)")
json.dump({k: float(v) for k, v in perf.items()}, open(f"{OUTDIR}/model_performance_2022.json", "w"), indent=1)

# %% [markdown]
# ## 3. The simulation
# One triage nurse (first come, first served) then three doctors who take the next patient from a priority queue; a doctor is never interrupted. Patients are drawn with replacement from 2022 weighted by `PATWT`, each carrying the 2021-trained model's score. Arrivals follow the weighted hourly pattern of `ARRTIME` (Poisson counts per hour, no weekday pattern). In each replication every policy sees the same patients, arrival times and service times, so differences are caused only by the policy.
#
# | Policy | Rule |
# |---|---|
# | baseline | ESI order, then first come first served |
# | promote | flagged ESI 3-5 treated as ESI 2 |
# | protected_promote | flagged ESI 3-5 go ahead of ordinary ESI 3 but behind all ESI 1-2 |
# | esi_ml_tiebreak | ESI order; model risk decides inside a level |
# | esi1_then_risk | ESI 1 first, everyone else by model risk |
# | hybrid | promote normally; when 40 or more wait, rank by model risk after ESI 1; return below 20 |
# | oracle | truly critical patients first, then ESI order (perfect foresight; ceiling, not usable) |

# %%
w22 = d22.patwt.values / d22.patwt.sum()
hour_share = np.array([d22.patwt[d22.hour == h].sum() for h in range(24)]); hour_share = hour_share / hour_share.sum()
ESI_ARR, RISK_ARR, CRIT_ARR = d22.esi.values.astype(int), d22.risk.values, d22.critical.values
HOSP_FLAG_CUT = cutoff

def lognorm(rng, mean, cv, size):
    s2 = math.log(1 + cv ** 2); mu = np.log(mean) - s2 / 2
    return rng.lognormal(mu, math.sqrt(s2), size)

def mean_service(scn):
    m = np.array([SCENARIOS[scn]["mean"][e] for e in ESI_ARR], float)
    m = m * np.where(CRIT_ARR == 1, SCENARIOS[scn]["severity"], 1.0)
    return float((m * w22).sum())

def load_for_utilisation(scn, util):
    return util * N_DOCTORS * 1440 / mean_service(scn)

def make_replication(seed, load, scn, cutoff_value):
    rng = np.random.default_rng(seed)
    counts = rng.poisson(load * hour_share[None, :].repeat(DAYS, 0))          # days x 24
    arr = []
    for day in range(DAYS):
        for h in range(24):
            c = counts[day, h]
            if c: arr.append(day * 1440 + h * 60 + rng.random(c) * 60)
    arr = np.sort(np.concatenate(arr)); n = len(arr)
    idx = rng.choice(len(d22), n, p=w22)
    esi, risk, crit = ESI_ARR[idx], RISK_ARR[idx], CRIT_ARR[idx]
    S = SCENARIOS[scn]
    mean = np.array([S["mean"][e] for e in range(1, 6)])[esi - 1] * np.where(crit == 1, S["severity"], 1.0)
    s2 = math.log(1 + S["cv"] ** 2); service = np.exp(np.log(mean) - s2 / 2 + math.sqrt(s2) * rng.standard_normal(n))
    tri = lognorm(rng, TRIAGE_MEAN, TRIAGE_CV, n)
    te = np.empty(n); free = 0.0
    for i in range(n):
        free = max(arr[i], free) + tri[i]; te[i] = free
    return {"arr": arr, "esi": esi, "risk": risk, "crit": crit, "service": service, "join": te,
            "flag": (esi >= 3) & (risk >= cutoff_value), "n": n}

def keys_for(policy, R):
    n, esi, flag, risk, crit = R["n"], R["esi"], R["flag"], R["risk"], R["crit"]
    i = np.arange(n)
    if policy == "baseline":          return list(zip(esi, i))
    if policy == "promote":           return list(zip(np.where(flag, 2, esi), i))
    if policy == "protected_promote": return list(zip(np.where(flag, 2.5, esi), i))
    if policy == "esi_ml_tiebreak":   return list(zip(esi, -risk, i))
    if policy == "esi1_then_risk":    return list(zip(np.where(esi == 1, 0, 1), -risk, i))
    if policy == "oracle":            return list(zip(np.where(crit == 1, 0, 1), esi, i))
    raise ValueError(policy)

def run_queue(R, policy, hi=HYBRID_HI, lo=HYBRID_LO):
    n, join, service = R["n"], R["join"], R["service"]
    start = np.empty(n); docs = [0.0] * N_DOCTORS; heapq.heapify(docs); nxt = 0; surge_decisions = 0; decisions = 0
    if policy == "hybrid":
        K1 = keys_for("promote", R); K2 = keys_for("esi1_then_risk", R)
        h1, h2, taken, nq, surge = [], [], set(), 0, False
        while nxt < n or nq:
            t = heapq.heappop(docs)
            if not nq: t = max(t, join[nxt])
            while nxt < n and join[nxt] <= t:
                heapq.heappush(h1, (K1[nxt], nxt)); heapq.heappush(h2, (K2[nxt], nxt)); nxt += 1; nq += 1
            if not surge and nq >= hi: surge = True
            elif surge and nq < lo: surge = False
            h = h2 if surge else h1
            while True:
                _, p = heapq.heappop(h)
                if p not in taken: break
            taken.add(p); nq -= 1; start[p] = t; heapq.heappush(docs, t + service[p])
            decisions += 1; surge_decisions += surge
        return start, (surge_decisions / decisions if decisions else 0.0)
    K = keys_for(policy, R); q = []
    while nxt < n or q:
        t = heapq.heappop(docs)
        if not q: t = max(t, join[nxt])
        while nxt < n and join[nxt] <= t:
            heapq.heappush(q, (K[nxt], nxt)); nxt += 1
        _, p = heapq.heappop(q); start[p] = t; heapq.heappush(docs, t + service[p])
    return start, 0.0

def metrics(R, start):
    wait = start - R["arr"]; m = R["arr"] >= WARM * 1440
    esi, crit = R["esi"], R["crit"]
    sel = lambda mask: wait[m & mask]
    out = {
        "wait_critical": sel(crit == 1).mean(),
        "wait_critical_undertriaged": sel((crit == 1) & (esi >= 3)).mean(),
        "wait_esi12": sel(esi <= 2).mean(),
        "wait_noncrit35_mean": sel((crit == 0) & (esi >= 3)).mean(),
        "wait_noncrit35_p95": np.percentile(sel((crit == 0) & (esi >= 3)), 95),
        "wait_all": wait[m].mean(),
        "util": R["service"][m].sum() / (N_DOCTORS * (DAYS - WARM) * 1440),
        "n_measured": int(m.sum()), "n_critical": int((m & (crit == 1)).sum()),
    }
    return out

# quick self-check of the queue logic on a tiny hand-made case
def _selfcheck():
    R = {"n": 4, "arr": np.zeros(4), "join": np.array([0., 0., 0., 0.]), "service": np.array([10., 10., 10., 10.]),
         "esi": np.array([3, 3, 3, 2]), "risk": np.array([.1, .9, .5, .1]), "crit": np.array([0, 1, 0, 0]),
         "flag": np.array([False, True, False, False])}
    global N_DOCTORS
    old = N_DOCTORS; N_DOCTORS = 1
    s_base, _ = run_queue(R, "baseline"); s_pp, _ = run_queue(R, "protected_promote"); s_or, _ = run_queue(R, "oracle")
    N_DOCTORS = old
    # baseline: ESI 2 first (t=0), then patients 0,1,2 in arrival order
    assert list(s_base) == [10, 20, 30, 0], s_base
    # protected promote: ESI 2 first, then the flagged patient 1, then 0, 2
    assert list(s_pp) == [20, 10, 30, 0], s_pp
    # oracle: critical patient 1 first, then ESI order (ESI 2 patient, then the two ESI 3 patients)
    assert list(s_or) == [20, 0, 30, 10], s_or
    print("queue logic self-check passed")
_selfcheck()

# %%
def run_cell(scn, load, seed_base, policies=POLICIES, cutoff_value=None, hybrid=(HYBRID_HI, HYBRID_LO), reps=REPS):
    cutoff_value = HOSP_FLAG_CUT if cutoff_value is None else cutoff_value
    rows = []
    for rep in range(reps):
        R = make_replication(seed_base + rep, load, scn, cutoff_value)
        flagged = R["flag"][R["arr"] >= WARM * 1440].mean()
        for pol in policies:
            start, surge = run_queue(R, pol, *hybrid) if pol == "hybrid" else run_queue(R, pol)
            mt = metrics(R, start); mt.update(scenario=scn, load=load, policy=pol, rep=rep, surge_share=surge, flag_rate_all=flagged)
            rows.append(mt)
    return pd.DataFrame(rows)

def summarize(df):
    """Paired differences against the baseline with 95% t-intervals; positive 'saved' = shorter wait."""
    out = []
    base = df[df.policy == "baseline"].set_index("rep")
    for (scn, load, pol), g in df.groupby(["scenario", "load", "policy"]):
        if pol == "baseline": continue
        g = g.set_index("rep"); b = base[(base.scenario == scn) & (base.load == load)]
        def pair(col, sign):
            diff = sign * (g[col] - b[col].reindex(g.index))
            half = stats.t.ppf(0.975, len(diff) - 1) * diff.std(ddof=1) / math.sqrt(len(diff)) if len(diff) > 1 else np.nan
            return diff.mean(), half
        sav, sav_h = pair("wait_critical", -1); sav_u, _ = pair("wait_critical_undertriaged", -1)
        e12, e12_h = pair("wait_esi12", 1); tail, tail_h = pair("wait_noncrit35_p95", 1)
        safe = (e12 <= SAFE_ESI12_EXTRA) and (tail <= SAFE_TAIL_EXTRA)
        out.append(dict(scenario=scn, load=load, util=b.util.mean(), policy=pol, baseline_wait_critical=b.wait_critical.mean(),
                        saved_critical=sav, saved_critical_ci=sav_h, saved_undertriaged=sav_u,
                        esi12_extra=e12, esi12_extra_ci=e12_h, tail_extra=tail, tail_extra_ci=tail_h,
                        surge_share=g.surge_share.mean(), safe=bool(safe and pol != "oracle"),
                        meaningful=bool(sav >= MEANINGFUL_SAVING)))
    return pd.DataFrame(out)

# %% [markdown]
# ## 4. Scenario A: assumed doctor times, four loads

# %%
t0 = time.time(); runs = []
for k, load in enumerate(LOADS_A):
    r = run_cell("A_assumed", load, 1000 * (k + 1)); runs.append(r)
    print(f"A load {load}: nominal util {load*mean_service('A_assumed')/(N_DOCTORS*1440):.0%}, measured {r.util.mean():.0%}, "
          f"baseline critical wait {r[r.policy=='baseline'].wait_critical.mean():.1f} min  [{time.time()-t0:.0f}s]")
runs_A = pd.concat(runs); sum_A = summarize(runs_A)

# %% [markdown]
# ## 5. Scenario B: published (Wrede) doctor times at the same doctor utilisation
# Arrivals per day are chosen so that average doctor utilisation matches Scenario A's four loads (the published times are longer, so fewer arrivals are needed).

# %%
t0 = time.time(); runs = []; targets = [0.5, 0.75, 0.81, 0.89]
utilA = [L * mean_service("A_assumed") / (N_DOCTORS * 1440) for L in LOADS_A]
LOADS_B = [round(load_for_utilisation("B_wrede", u), 1) for u in utilA]
print("Scenario B arrivals/day for the same utilisation as A:", LOADS_B, "(mean doctor time per patient:", round(mean_service("B_wrede"), 1), "min)")
for k, load in enumerate(LOADS_B):
    r = run_cell("B_wrede", load, 5000 * (k + 1)); runs.append(r)
    print(f"B load {load}: measured util {r.util.mean():.0%}, baseline critical wait {r[r.policy=='baseline'].wait_critical.mean():.1f} min  [{time.time()-t0:.0f}s]")
runs_B = pd.concat(runs); sum_B = summarize(runs_B)

# %% [markdown]
# ## 6. Results tables

# %%
pd.set_option("display.width", 220); pd.set_option("display.max_columns", 30)
summary = pd.concat([sum_A, sum_B]); runs_all = pd.concat([runs_A, runs_B])
def show(df, scn):
    t = df[df.scenario == scn].copy()
    t["saved (min, 95% CI)"] = t.apply(lambda r: f"{r.saved_critical:.1f} ± {r.saved_critical_ci:.1f}", axis=1)
    t["ESI1-2 extra"] = t.apply(lambda r: f"{r.esi12_extra:+.1f}", axis=1)
    t["non-crit p95 extra"] = t.apply(lambda r: f"{r.tail_extra:+.1f}", axis=1)
    return t[["load", "util", "policy", "baseline_wait_critical", "saved (min, 95% CI)", "saved_undertriaged", "ESI1-2 extra", "non-crit p95 extra", "safe"]].round(2)
for scn in SCENARIOS:
    print("\n=== ", scn, SCENARIOS[scn]["label"], f"({REPS} paired replications) ===")
    print(show(summary, scn).to_string(index=False))
summary.to_csv(f"{OUTDIR}/policy_summary.csv", index=False); runs_all.to_csv(f"{OUTDIR}/policy_runs.csv", index=False)

# %% [markdown]
# ## 7. Figures

# %%
fig, axes = plt.subplots(1, 2, figsize=(12, 4.3), sharey=True)
for ax, scn in zip(axes, SCENARIOS):
    t = summary[summary.scenario == scn]
    for pol in POLICIES[1:]:
        g = t[t.policy == pol].sort_values("util")
        ax.errorbar(g.util * 100, g.saved_critical, yerr=g.saved_critical_ci, marker="o", capsize=2, label=pol)
    ax.set_title(SCENARIOS[scn]["label"], fontsize=9); ax.set_xlabel("average doctor utilisation (%)"); ax.grid(alpha=.3)
axes[0].set_ylabel("minutes saved for patients who turn out critical"); axes[1].legend(fontsize=7)
plt.tight_layout(); plt.savefig(f"{OUTDIR}/fig_saving_vs_load.png", dpi=160); plt.show()

fig, axes = plt.subplots(1, 2, figsize=(12, 4.3))
for ax, scn in zip(axes, SCENARIOS):
    t = summary[(summary.scenario == scn) & (summary["load"] == (LOADS_A[2] if scn == "A_assumed" else LOADS_B[2]))]
    for _, r in t.iterrows():
        ax.scatter(r.saved_critical, r.esi12_extra, s=60, marker="s" if r.safe else "o")
        ax.annotate(r.policy, (r.saved_critical, r.esi12_extra), fontsize=7, xytext=(4, 4), textcoords="offset points")
    ax.axhline(SAFE_ESI12_EXTRA, ls="--", c="grey"); ax.set_xlabel("minutes saved, critical patients"); ax.set_ylabel("extra minutes, ESI 1-2")
    ax.set_title(f"{scn} at ~81% utilisation (squares = meet both safety limits)", fontsize=9); ax.grid(alpha=.3)
plt.tight_layout(); plt.savefig(f"{OUTDIR}/fig_benefit_vs_cost.png", dpi=160); plt.show()

# %% [markdown]
# ## 8. Sensitivity runs (flag rate, severity effect, hybrid threshold)
# Run at Scenario A, 165 arrivals per day (about 81% utilisation).

# %%
extra = {}
if RUN_EXTRA:
    t0 = time.time(); L = 165
    # (a) flag rate: cutoff set at other percentiles of the 2021 out-of-fold scores
    rows = []
    for q in [0.80, 0.90, 0.95]:
        cv_ = float(np.quantile(oof[sub21], q))
        r = run_cell("A_assumed", L, 9000, policies=["baseline", "protected_promote"], cutoff_value=cv_, reps=min(REPS, 15))
        s = summarize(r).iloc[0]
        fl = (d22.risk[sub22] >= cv_).mean()
        rows.append(dict(flag_percentile=q, cutoff=cv_, flagged_share_esi35_2022=fl,
                         critical_esi35_caught=((d22.risk >= cv_) & crit35).sum() / crit35.sum(),
                         saved_critical=s.saved_critical, esi12_extra=s.esi12_extra, tail_extra=s.tail_extra))
    extra["flag_rate"] = pd.DataFrame(rows); print("\nFlag-rate trade-off (protected promote, 165/day)"); print(extra["flag_rate"].round(3).to_string(index=False))
    # (b) severity effect
    rows = []
    for sev in [1.0, 1.5, 2.0]:
        SCENARIOS["A_sev"] = dict(SCENARIOS["A_assumed"], severity=sev)
        r = run_cell("A_sev", L, 9500, policies=["baseline", "promote", "protected_promote"], reps=min(REPS, 15))
        for _, s in summarize(r).iterrows():
            rows.append(dict(severity=sev, policy=s.policy, saved_critical=s.saved_critical, esi12_extra=s.esi12_extra, tail_extra=s.tail_extra))
    del SCENARIOS["A_sev"]; extra["severity"] = pd.DataFrame(rows); print("\nSeverity sensitivity"); print(extra["severity"].round(2).to_string(index=False))
    # (c) hybrid threshold
    rows = []
    for hi in [10, 20, 40, 80]:
        r = run_cell("A_assumed", L, 9800, policies=["baseline", "hybrid"], hybrid=(hi, max(hi // 2, 1)), reps=min(REPS, 15))
        s = summarize(r).iloc[0]; rows.append(dict(switch_at=hi, saved_critical=s.saved_critical, esi12_extra=s.esi12_extra, tail_extra=s.tail_extra, surge_share=s.surge_share))
    extra["hybrid_threshold"] = pd.DataFrame(rows); print("\nHybrid threshold (return below half the switch-on level)"); print(extra["hybrid_threshold"].round(2).to_string(index=False))
    for k, v in extra.items(): v.to_csv(f"{OUTDIR}/sensitivity_{k}.csv", index=False)
    print(f"[{time.time()-t0:.0f}s]")

# %% [markdown]
# ## 9. Checks and package the outputs

# %%
chk = []
chk.append(("queue self-check passed", True))
chk.append(("all replications finished with identical patients across policies", runs_all.groupby(["scenario", "load", "rep"]).n_measured.nunique().max() == 1))
chk.append(("baseline ESI 1-2 wait <= baseline non-critical ESI 3-5 mean wait at every load",
            all(g[g.policy == "baseline"].wait_esi12.mean() <= g[g.policy == "baseline"].wait_noncrit35_mean.mean() + 1e-9 for _, g in runs_all.groupby(["scenario", "load"]))))
chk.append(("oracle saves at least as much as every usable policy at every load",
            all(g[g.policy == "oracle"].saved_critical.iloc[0] >= g[g.policy != "oracle"].saved_critical.max() - 1e-9 for _, g in summary.groupby(["scenario", "load"]))))
chk.append(("protected promote never delays ESI 1-2 by more than 0.5 min",
            bool((summary[summary.policy == "protected_promote"].esi12_extra.abs() < 0.5).all())))
for name, ok in chk: print(("PASS " if ok else "CHECK"), name)
with zipfile.ZipFile("sim_outputs.zip", "w", zipfile.ZIP_DEFLATED) as z:
    for f in os.listdir(OUTDIR):
        if not f.startswith("_cache"): z.write(os.path.join(OUTDIR, f), f)
print("saved sim_outputs.zip")
try:
    from google.colab import files; files.download("sim_outputs.zip")
except ImportError:
    pass
