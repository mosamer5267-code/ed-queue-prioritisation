"""Train the app's two random forests on NHAMCS 2018-2021 (the thesis main model) and test once on 2022.

Same settings and fixed-cutoff rule as train.py (the earlier 2021-only version):
- with ESI: 400 trees, min leaf 20, sqrt features; without ESI: min leaf 30, 30% features; median imputation.
  (tune.py searched 55 other settings; none did better on 2022, so these settings were kept.)
- flag cutoff = 90th percentile of out-of-fold risk among ESI 3-5 visits of the training years
  (5-fold cross-validation grouped by hospital; a hospital in a different year counts as a separate group).
Input: the cleaned frames from multi/prep.py (identical cleaning rules for all five years).
Usage: python train4.py NHAMCS_ED_2018_2022_cleaned.csv   (or frames.pkl)
"""
import sys, os, json
import numpy as np, pandas as pd, joblib, sklearn
from sklearn.model_selection import GroupKFold
from sklearn.metrics import roc_auc_score, average_precision_score
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
from edml import FEATURES_WITH_ESI, FEATURES_NO_ESI
from train import make_rf, SEED

def make_model(k, s):
    return make_rf(s["leaf"], s["mf"])
OUT = os.path.join(HERE, "models")

def tr_cols(g):
    return FEATURES_WITH_ESI + ["critical", "hospcode", "patwt", "year"]


def main(frames_path):
    if frames_path.endswith(".csv"):      # NHAMCS_ED_2018_2022_cleaned.csv from the data package
        a = pd.read_csv(frames_path); F = {y: g.drop(columns=[c for c in g.columns if c not in tr_cols(g)]) for y, g in a.groupby("year")}
    else:
        F = pd.read_pickle(frames_path)
    tr = pd.concat([F[y] for y in (2018, 2019, 2020, 2021)]).reset_index(drop=True); te = F[2022].reset_index(drop=True)
    print("train", len(tr), "visits,", int(tr.critical.sum()), "critical | test", len(te), int(te.critical.sum()))
    cfg = {"sklearn_version": sklearn.__version__, "seed": SEED, "features_with_esi": FEATURES_WITH_ESI, "features_no_esi": FEATURES_NO_ESI,
           "train_years": "2018-2021", "train_visits": int(len(tr)), "train_critical": int(tr.critical.sum()), "test_visits": int(len(te))}
    settings = {"esi": dict(feats=FEATURES_WITH_ESI, leaf=20, mf="sqrt"), "noesi": dict(feats=FEATURES_NO_ESI, leaf=30, mf=0.3)}
    models, oofs = {}, {}
    for k, s in settings.items():
        X, y, g = tr[s["feats"]], tr.critical.values, tr.hospcode.values
        oof = np.zeros(len(tr))
        for a, b in GroupKFold(5).split(X, y, g):
            oof[b] = make_model(k, s).fit(X.iloc[a], y[a]).predict_proba(X.iloc[b])[:, 1]
        oofs[k] = oof
        models[k] = make_model(k, s).fit(X, y)
        joblib.dump(models[k], os.path.join(OUT, f"rf_{k}.joblib"), compress=3)
        cfg[f"cv_{k}"] = {"auprc": float(average_precision_score(y, oof)), "auroc": float(roc_auc_score(y, oof))}
    sub = (tr.esi >= 3).values; ref = np.sort(oofs["esi"][sub]); cut = float(np.quantile(ref, 0.90))
    cfg["flag_cutoff"] = cut
    np.save(os.path.join(OUT, "ref_scores_esi35.npy"), ref); np.save(os.path.join(OUT, "ref_scores_noesi_all.npy"), np.sort(oofs["noesi"]))
    p = models["esi"].predict_proba(te[FEATURES_WITH_ESI])[:, 1]; q = models["noesi"].predict_proba(te[FEATURES_NO_ESI])[:, 1]
    s22 = (te.esi >= 3).values; y = te.critical.values; flag = s22 & (p >= cut); c35 = s22 & (y == 1)
    rng = np.random.default_rng(SEED); h = te.hospcode.values; uh = np.unique(h); by = {k: np.where(h == k)[0] for k in uh}
    rates, shares = [], []
    for _ in range(300):
        ii = np.concatenate([by[k] for k in rng.choice(uh, len(uh))])
        if c35[ii].sum(): rates.append(flag[ii][c35[ii]].sum() / c35[ii].sum())
        shares.append(flag[ii].sum() / max(s22[ii].sum(), 1))
    lo = lambda a: [float(np.percentile(a, 2.5)), float(np.percentile(a, 97.5))]
    cfg["test_2022"] = {"auroc": float(roc_auc_score(y, p)), "auprc": float(average_precision_score(y, p)),
        "auroc_esi35": float(roc_auc_score(y[s22], p[s22])), "auroc_noesi": float(roc_auc_score(y, q)), "auprc_noesi": float(average_precision_score(y, q)),
        "esi_only_auroc_esi35": float(1 - roc_auc_score(y[s22], te.esi.values[s22])),
        "flagged_share_of_esi35": float(flag.sum() / s22.sum()), "flagged_share_ci": lo(shares),
        "critical_esi35_caught": float(flag[c35].sum() / c35.sum()), "caught_ci": lo(rates),
        "n_critical_esi35": int(c35.sum()), "n_flagged": int(flag.sum()), "precision_of_flag": float((flag & (y == 1)).sum() / flag.sum())}
    print(json.dumps({k: v for k, v in cfg.items() if k not in ("features_with_esi", "features_no_esi")}, indent=1))
    # demo patients: same rows as before, re-scored with the new models
    demo = pd.read_csv(os.path.join(OUT, "demo_patients.csv"))
    demo["risk"] = models["esi"].predict_proba(demo[FEATURES_WITH_ESI])[:, 1]; demo["risk_noesi"] = models["noesi"].predict_proba(demo[FEATURES_NO_ESI])[:, 1]
    demo.to_csv(os.path.join(OUT, "demo_patients.csv"), index=False)
    json.dump(cfg, open(os.path.join(OUT, "config.json"), "w"), indent=1)

if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "work/multi/out/frames.pkl")
