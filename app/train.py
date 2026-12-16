"""Train the two random forests (with / without ESI) on NHAMCS 2021, test on 2022,
and save everything the app needs into models/.

Usage:  python train.py <ED_2021.xlsx> <ED_2022.xlsx>
"""
import sys, json, os
import numpy as np, pandas as pd, joblib
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.pipeline import make_pipeline
from sklearn.model_selection import GroupKFold
from sklearn.metrics import roc_auc_score, average_precision_score
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from edml import clean_nhamcs, FEATURES_WITH_ESI, FEATURES_NO_ESI

SEED = 2026
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "models"); os.makedirs(OUT, exist_ok=True)

def load(path):
    return pd.read_excel(path, sheet_name=0)

def make_rf(leaf, mf, n=400):
    return make_pipeline(SimpleImputer(strategy="median"),
        RandomForestClassifier(n_estimators=n, min_samples_leaf=leaf, max_features=mf,
                               n_jobs=-1, random_state=SEED))

def oof_scores(d, feats, leaf, mf):
    X, y, g = d[feats], d.critical.values, d.hospcode.values
    oof = np.zeros(len(d))
    for tr, va in GroupKFold(5).split(X, y, g):
        m = make_rf(leaf, mf); m.fit(X.iloc[tr], y[tr]); oof[va] = m.predict_proba(X.iloc[va])[:, 1]
    return oof

def main(f21, f22):
    d21 = clean_nhamcs(load(f21)); d22 = clean_nhamcs(load(f22))
    print("2021:", len(d21), "visits,", d21.critical.sum(), "critical | 2022:", len(d22), d22.critical.sum())
    import sklearn
    cfg = {"sklearn_version": sklearn.__version__, "seed": SEED, "features_with_esi": FEATURES_WITH_ESI, "features_no_esi": FEATURES_NO_ESI,
           "train_visits": int(len(d21)), "test_visits": int(len(d22))}

    # settings chosen by 5-fold hospital-grouped CV AUPRC on 2021 (see explore step)
    settings = {"esi": dict(feats=FEATURES_WITH_ESI, leaf=20, mf="sqrt"),
                "noesi": dict(feats=FEATURES_NO_ESI, leaf=30, mf=0.3)}
    models, oofs = {}, {}
    for k, s in settings.items():
        oofs[k] = oof_scores(d21, s["feats"], s["leaf"], s["mf"])
        models[k] = make_rf(s["leaf"], s["mf"]).fit(d21[s["feats"]], d21.critical)
        joblib.dump(models[k], os.path.join(OUT, f"rf_{k}.joblib"), compress=3)
        cfg[f"cv_{k}"] = {"auprc": float(average_precision_score(d21.critical, oofs[k])),
                          "auroc": float(roc_auc_score(d21.critical, oofs[k]))}

    # fixed flag cutoff: 90th percentile of out-of-fold risk among ESI 3-5 patients (2021)
    sub21 = (d21.esi >= 3).values
    ref = np.sort(oofs["esi"][sub21])
    cutoff = float(np.quantile(ref, 0.90))
    cfg["flag_cutoff"] = cutoff
    np.save(os.path.join(OUT, "ref_scores_esi35.npy"), ref)
    np.save(os.path.join(OUT, "ref_scores_noesi_all.npy"), np.sort(oofs["noesi"]))

    # ---- 2022 held-out test with the FIXED cutoff
    p22 = models["esi"].predict_proba(d22[FEATURES_WITH_ESI])[:, 1]
    q22 = models["noesi"].predict_proba(d22[FEATURES_NO_ESI])[:, 1]
    sub22 = (d22.esi >= 3).values; y = d22.critical.values
    flag = sub22 & (p22 >= cutoff)
    crit35 = sub22 & (y == 1)
    # hospital cluster bootstrap for the catch rate
    rng = np.random.default_rng(SEED); hosp = d22.hospcode.values; uh = np.unique(hosp)
    idx_by = {h: np.where(hosp == h)[0] for h in uh}
    rates, shares = [], []
    for _ in range(300):
        ii = np.concatenate([idx_by[h] for h in rng.choice(uh, len(uh))])
        c35 = crit35[ii].sum()
        if c35: rates.append(flag[ii][crit35[ii]].sum() / c35)
        shares.append(flag[ii].sum() / max(sub22[ii].sum(), 1))
    lo = lambda a: [float(np.percentile(a, 2.5)), float(np.percentile(a, 97.5))]
    cfg["test_2022"] = {
        "auroc": float(roc_auc_score(y, p22)), "auprc": float(average_precision_score(y, p22)),
        "auroc_esi35": float(roc_auc_score(y[sub22], p22[sub22])),
        "auroc_noesi": float(roc_auc_score(y, q22)), "auprc_noesi": float(average_precision_score(y, q22)),
        "esi_only_auroc_esi35": float(1 - roc_auc_score(y[sub22], d22.esi.values[sub22])),  # higher ESI number = lower risk
        "flagged_share_of_esi35": float(flag.sum() / sub22.sum()), "flagged_share_ci": lo(shares),
        "critical_esi35_caught": float(flag[crit35].sum() / crit35.sum()), "caught_ci": lo(rates),
        "n_critical_esi35": int(crit35.sum()), "n_flagged": int(flag.sum()),
        "precision_of_flag": float((flag & (y == 1)).sum() / flag.sum()),
    }
    print(json.dumps(cfg["test_2022"], indent=1))

    # ---- demo patients: random 80 from 2022 (scored by the 2021 model), outcome kept hidden in the UI
    rng2 = np.random.default_rng(7)
    pick = rng2.choice(len(d22), 400, replace=False)
    demo = d22.iloc[pick].copy()
    demo["risk"] = p22[pick]; demo["risk_noesi"] = q22[pick]
    # make sure the demo contains some critical and some flagged patients for a meaningful show
    crit_pool = np.where((d22.critical == 1).values & sub22)[0]
    extra = rng2.choice(crit_pool, 6, replace=False)
    demo = pd.concat([demo.head(74), d22.iloc[extra].assign(risk=p22[extra], risk_noesi=q22[extra])]).sample(frac=1, random_state=3)
    demo = demo.drop(columns=["patwt", "hospcode"]).reset_index(drop=True)
    demo.to_csv(os.path.join(OUT, "demo_patients.csv"), index=False)

    json.dump(cfg, open(os.path.join(OUT, "config.json"), "w"), indent=1)
    print("saved to", OUT)

if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
