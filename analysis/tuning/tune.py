"""Hyperparameter tuning of the critical-outcome model on NHAMCS 2018-2021 (training years only).

Pre-registered rule (written before 2022 was scored):
  * every candidate is scored by 5-fold cross-validation grouped by hospital (same folds for all), metric = AUPRC;
  * the candidate with the highest mean AUPRC is selected; if that is the current model (random forest, 400 trees,
    min leaf 20, sqrt features) it stays;
  * the selected model is refitted on all training years, its flag cutoff is the 90th percentile of its out-of-fold
    scores among ESI 3-5 (same rule as before), and it is tested ONCE on 2022.
Because the selection uses the same CV, the winning CV score is slightly optimistic; the 2022 test is the honest check.
Usage: python tune.py frames.pkl out_dir
"""
import sys, os, json, time
import numpy as np, pandas as pd
from sklearn.model_selection import GroupKFold, ParameterSampler
from sklearn.metrics import roc_auc_score, average_precision_score
from sklearn.ensemble import RandomForestClassifier, HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.impute import SimpleImputer
from sklearn.preprocessing import StandardScaler, OneHotEncoder
from sklearn.compose import ColumnTransformer
from sklearn.pipeline import make_pipeline
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
from edml import FEATURES_WITH_ESI as FEAT
SEED = 2026

def rf(p):
    return make_pipeline(SimpleImputer(strategy="median"), RandomForestClassifier(
        n_estimators=p["n_estimators"], min_samples_leaf=p["min_samples_leaf"], max_features=p["max_features"],
        max_depth=p["max_depth"], class_weight=p["class_weight"], n_jobs=-1, random_state=SEED))

def hgb(p):
    return HistGradientBoostingClassifier(learning_rate=p["learning_rate"], max_iter=p["max_iter"], max_leaf_nodes=p["max_leaf_nodes"],
                                          min_samples_leaf=p["min_samples_leaf"], l2_regularization=p["l2_regularization"],
                                          random_state=SEED)

def lr(p):
    cat = [c for c in FEAT if c in ("rfv_grp",)]
    num = [c for c in FEAT if c not in cat]
    pre = ColumnTransformer([("num", make_pipeline(SimpleImputer(strategy="median"), StandardScaler()), num),
                             ("cat", make_pipeline(SimpleImputer(strategy="most_frequent"), OneHotEncoder(handle_unknown="ignore")), cat)])
    return make_pipeline(pre, LogisticRegression(C=p["C"], max_iter=3000))

SPACES = {
    "random forest": (rf, list(ParameterSampler({"n_estimators": [300, 500], "min_samples_leaf": [5, 10, 20, 30, 50, 80],
        "max_features": ["sqrt", 0.2, 0.33, 0.5], "max_depth": [None, 10, 16], "class_weight": [None, "balanced_subsample"]}, 30, random_state=SEED))),
    "gradient boosting (hist)": (hgb, list(ParameterSampler({"learning_rate": [0.02, 0.05, 0.1], "max_iter": [200, 400, 700],
        "max_leaf_nodes": [7, 15, 31], "min_samples_leaf": [20, 50, 100], "l2_regularization": [0.0, 1.0, 5.0]}, 20, random_state=SEED))),
    "logistic regression": (lr, [{"C": c} for c in (0.03, 0.1, 0.3, 1.0)]),
}
CURRENT = {"n_estimators": 400, "min_samples_leaf": 20, "max_features": "sqrt", "max_depth": None, "class_weight": None}

def cv(make, p, X, y, g, esi):
    oof = np.zeros(len(y))
    for a, b in GroupKFold(5).split(X, y, g):
        oof[b] = make(p).fit(X.iloc[a], y[a]).predict_proba(X.iloc[b])[:, 1]
    s = esi >= 3
    return oof, {"auprc": average_precision_score(y, oof), "auroc": roc_auc_score(y, oof), "auroc_esi35": roc_auc_score(y[s], oof[s])}

def main(frames, out):
    os.makedirs(out, exist_ok=True)
    F = pd.read_pickle(frames)
    tr = pd.concat([F[y] for y in (2018, 2019, 2020, 2021)]).reset_index(drop=True)
    X, y, g, esi = tr[FEAT], tr.critical.values, tr.hospcode.values, tr.esi.values
    rows, oofs = [], {}
    t0 = time.time()
    _, m = cv(rf, CURRENT, X, y, g, esi); rows.append({"family": "random forest", "params": CURRENT, "current": True, **m})
    print("current", {k: round(v, 4) for k, v in m.items()}, flush=True)
    for fam, (make, space) in SPACES.items():
        for i, p in enumerate(space):
            _, m = cv(make, p, X, y, g, esi)
            rows.append({"family": fam, "params": p, "current": False, **m})
            print(f"{fam:26s} {i:2d} auprc {m['auprc']:.4f} auroc {m['auroc']:.4f} esi35 {m['auroc_esi35']:.4f}  {time.time()-t0:5.0f}s", flush=True)
    R = pd.DataFrame(rows); R["params"] = R.params.apply(json.dumps)
    R.sort_values("auprc", ascending=False).to_csv(os.path.join(out, "tuning_cv_results.csv"), index=False)
    best = R.sort_values("auprc", ascending=False).iloc[0]
    print("\nBEST", best.family, best.params, round(best.auprc, 4), "current?", best.current, flush=True)
    # refit selected model, fixed cutoff from OOF, single test on 2022
    make = {"random forest": rf, "gradient boosting (hist)": hgb, "logistic regression": lr}[best.family]; p = json.loads(best.params)
    oof, _ = cv(make, p, X, y, g, esi); cut = float(np.quantile(oof[esi >= 3], 0.90))
    model = make(p).fit(X, y)
    te = F[2022].reset_index(drop=True); pt = model.predict_proba(te[FEAT])[:, 1]; yt = te.critical.values; s = (te.esi >= 3).values
    flag = s & (pt >= cut); c35 = s & (yt == 1)
    rng = np.random.default_rng(SEED); h = te.hospcode.values; uh = np.unique(h); by = {k: np.where(h == k)[0] for k in uh}
    bs = {"auroc_esi35": [], "caught": [], "share": []}
    for _ in range(500):
        ii = np.concatenate([by[k] for k in rng.choice(uh, len(uh))]); si = s[ii]
        try: bs["auroc_esi35"].append(roc_auc_score(yt[ii][si], pt[ii][si]))
        except ValueError: pass
        if c35[ii].sum(): bs["caught"].append(flag[ii][c35[ii]].mean())
        bs["share"].append(flag[ii].sum() / max(si.sum(), 1))
    ci = lambda a: [float(np.percentile(a, 2.5)), float(np.percentile(a, 97.5))]
    res = {"selected_family": best.family, "selected_params": p, "selected_is_current": bool(best.current),
           "cv": {"auprc": float(best.auprc), "auroc": float(best.auroc), "auroc_esi35": float(best.auroc_esi35)},
           "cutoff": cut, "test_2022": {"auroc": float(roc_auc_score(yt, pt)), "auprc": float(average_precision_score(yt, pt)),
           "auroc_esi35": float(roc_auc_score(yt[s], pt[s])), "auroc_esi35_ci": ci(bs["auroc_esi35"]),
           "flagged_share": float(flag.sum() / s.sum()), "flagged_share_ci": ci(bs["share"]),
           "caught": float(flag[c35].mean()), "caught_ci": ci(bs["caught"]), "precision": float(yt[flag].mean()), "n_flagged": int(flag.sum())}}
    json.dump(res, open(os.path.join(out, "tuning_selected.json"), "w"), indent=1)
    pd.DataFrame({"risk": pt}).to_pickle(os.path.join(out, "tuned_scores_2022.pkl"))
    import joblib; joblib.dump(model, os.path.join(out, "tuned_model.joblib"), compress=3)
    print(json.dumps(res, indent=1))

if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
