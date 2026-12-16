"""Same per-acuity measures as the AnyLogic test run (Table 5.1), from the thesis Python simulation:
baseline ESI order vs protected promote with the main (2018-2021) model. Scenario A doctor times, 30 replications.
Loads: 99/day (same arrivals as the AnyLogic run) and 165/day (about 82% doctor utilisation)."""
import numpy as np, pandas as pd
from sim_core import *
TGT = {1: 0, 2: 15, 3: 30, 4: 60, 5: 120}
rows = []
for ld in (99, 165):
    for rep in range(30):
        R = make(70000 + rep + (0 if ld == 99 else 5000), ld, "A"); m = R["arr"] >= WARM * 1440
        for rule, flag in (("ESI order", None), ("Protected promote (our model)", R["old"])):
            st = run(R, flag); wt = st - R["arr"]
            util = R["sv"][m].sum() / (ND * (DAYS - WARM) * 1440)
            for k in list(range(1, 6)) + [0]:
                sel = m & ((R["esi"] == k) if k else True)
                over = np.mean(wt[sel] > (np.array([TGT[e] for e in R["esi"][sel]])))
                rows.append(dict(load=ld, rule=rule, rep=rep, esi=k, n_day=sel.sum() / (DAYS - WARM), util=util,
                                 med=np.median(wt[sel]), mean=wt[sel].mean(), p90=np.percentile(wt[sel], 90), over=over,
                                 crit=wt[m & (R["crit"] == 1)].mean()))
D = pd.DataFrame(rows); D.to_csv("cmp_anylogic_runs.csv", index=False)
S = D.groupby(["load", "rule", "esi"]).mean(numeric_only=True).round(3); S.to_csv("cmp_anylogic_summary.csv")
pd.set_option("display.width", 200); print(S.drop(columns="rep"))
