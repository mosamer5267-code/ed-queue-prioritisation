import os
"""Quick-visit model: random forest, same features and settings as the critical-risk model.
Trained on ESI 3-5 visits 2018-2021, cutoff fixed from out-of-fold training scores, tested once on 2022.
Cutoff rule (fixed before looking at 2022): the lowest probability at which out-of-fold precision reaches 80%,
i.e. at least 4 in 5 patients labelled 'quick' really were quick.
"""
import sys, json, numpy as np, pandas as pd, joblib
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "app"))
from edml import FEATURES_WITH_ESI as FEAT
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.pipeline import make_pipeline
from sklearn.model_selection import GroupKFold
from sklearn.metrics import roc_auc_score, average_precision_score, precision_recall_curve
SEED, PREC = 2026, 0.80
Q = pd.read_pickle("work/quick/frames_quick.pkl")
tr = pd.concat([Q[y] for y in (2018, 2019, 2020, 2021)]); tr = tr[tr.esi >= 3].reset_index(drop=True)
te = Q[2022]; te35 = te[te.esi >= 3]
mk = lambda: make_pipeline(SimpleImputer(strategy="median"), RandomForestClassifier(n_estimators=400, min_samples_leaf=20,
                           max_features="sqrt", n_jobs=-1, random_state=SEED))
X, y, g = tr[FEAT], tr.quick.values, tr.hospcode.values
oof = np.zeros(len(tr))
for a, b in GroupKFold(5).split(X, y, g):
    oof[b] = mk().fit(X.iloc[a], y[a]).predict_proba(X.iloc[b])[:, 1]
p, r, t = precision_recall_curve(y, oof)
cut = float(t[np.argmax(p[:-1] >= PREC)])
m = mk().fit(X, y)
pt = m.predict_proba(te35[FEAT])[:, 1]; yt = te35.quick.values; et = te35.esi.values; pred = pt >= cut

def boot(fn, B=500):
    rng = np.random.default_rng(SEED); hs = te35.hospcode.values; uh = np.unique(hs); idx = {h: np.where(hs == h)[0] for h in uh}; out = []
    for _ in range(B):
        ii = np.concatenate([idx[h] for h in rng.choice(uh, len(uh))]); 
        try: out.append(fn(ii))
        except ValueError: pass
    return [float(np.percentile(out, 2.5)), float(np.percentile(out, 97.5))]

e3 = et == 3
res = {
 "train rows (ESI 3-5, 2018-2021)": len(tr), "train quick share": float(y.mean()), "cutoff": cut,
 "oof AUROC (train)": roc_auc_score(y, oof), "oof precision at cutoff": float((y[oof >= cut]).mean()), "oof share labelled quick": float((oof >= cut).mean()),
 "test rows (ESI 3-5, 2022)": len(te35), "test quick share": float(yt.mean()),
 "test AUROC ESI 3-5": roc_auc_score(yt, pt), "test AUROC ESI 3-5 CI": boot(lambda i: roc_auc_score(yt[i], pt[i])),
 "ESI-only AUROC ESI 3-5": roc_auc_score(yt, et),
 "test AUROC within ESI 3": roc_auc_score(yt[e3], pt[e3]), "test AUROC within ESI 3 CI": boot(lambda i: roc_auc_score(yt[i][e3[i]], pt[i][e3[i]])),
 "test AUPRC ESI 3-5": average_precision_score(yt, pt),
 "share labelled quick ESI 3-5": float(pred.mean()), "share labelled quick ESI 3": float(pred[e3].mean()),
 "precision of label (ESI 3-5)": float(yt[pred].mean()), "precision of label (ESI 3)": float(yt[pred & e3].mean()),
 "recall of label (ESI 3-5)": float(pred[yt == 1].mean()), "recall of label (ESI 3)": float(pred[e3 & (yt == 1)].mean()),
 "critical patients labelled quick": int((pred & (te35.critical.values == 1)).sum()), "critical patients ESI 3-5": int(te35.critical.sum()),
 "labelled quick by ESI": {int(e): float(pred[et == e].mean()) for e in (3, 4, 5)},
}
for k, v in res.items(): print(f"{k:38s} {v}")
imp = pd.Series(m[-1].feature_importances_, FEAT).sort_values(ascending=False).head(8).round(3); print(imp.to_string())
json.dump(res, open("work/quick/quick_model_results.json", "w"), indent=1, default=float)
pd.DataFrame({"pquick": pt}, index=te35.index).to_pickle("work/quick/pquick_2022.pkl")
joblib.dump(m, "work/quick/rf_quick.joblib", compress=3)
np.save("work/quick/ref_pquick_esi35.npy", np.sort(oof))
