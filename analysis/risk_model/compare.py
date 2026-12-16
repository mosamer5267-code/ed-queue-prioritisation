import numpy as np, pandas as pd, json, time, warnings
warnings.filterwarnings("ignore")
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.pipeline import make_pipeline
from sklearn.model_selection import GroupKFold
from sklearn.metrics import roc_auc_score, average_precision_score
SEED=2026
F = pd.read_pickle("out/frames.pkl")
RANGES = ["temp","pulse","resp","bpsys","bpdias","popct","pain"]; MF=["temp","pulse","resp","bpsys","popct","pain"]
FEATURES = ["age","female","ambulance","injury"]+RANGES+[f"{c}_miss" for c in MF]+["hour","weekend","rfv_grp","esi"]
def rf(): return make_pipeline(SimpleImputer(strategy="median"), RandomForestClassifier(n_estimators=400,min_samples_leaf=20,max_features="sqrt",n_jobs=-1,random_state=SEED))
test = F[2022].reset_index(drop=True); y22=test.critical.values; s22=(test.esi>=3).values
SETS = {"2021 only (deployed)":[2021], "2018+2019+2021 (no COVID year)":[2018,2019,2021], "2018-2021 (all four years)":[2018,2019,2020,2021]}
res, scores = {}, {}
for name, yrs in SETS.items():
    t0=time.time(); tr=pd.concat([F[y] for y in yrs]).reset_index(drop=True)
    X,y,g=tr[FEATURES],tr.critical.values,tr.hospcode.values; oof=np.zeros(len(tr))
    for a,b in GroupKFold(5).split(X,y,g): oof[b]=rf().fit(X.iloc[a],y[a]).predict_proba(X.iloc[b])[:,1]
    sub=(tr.esi>=3).values; cut=float(np.quantile(oof[sub],0.90)); m=rf().fit(X,y); p=m.predict_proba(test[FEATURES])[:,1]
    flag=s22&(p>=cut); c35=s22&(y22==1)
    res[name]=dict(train_visits=len(tr), train_critical=int(y.sum()), cv_auroc=roc_auc_score(y,oof), cutoff=cut,
      test_auroc=roc_auc_score(y22,p), test_auprc=average_precision_score(y22,p), test_auroc_esi35=roc_auc_score(y22[s22],p[s22]),
      flagged=int(flag.sum()), flagged_share=float(flag.sum()/s22.sum()), crit_caught=float(flag[c35].sum()/c35.sum()), precision=float((flag&(y22==1)).sum()/flag.sum()), secs=time.time()-t0)
    scores[name]=p; print(name, json.dumps({k:round(v,4) if isinstance(v,float) else v for k,v in res[name].items()}), flush=True)
esi_auc = 1-roc_auc_score(y22[s22], test.esi.values[s22]); print("ESI-only AUROC in ESI 3-5:", round(esi_auc,4))
# hospital-cluster bootstrap of AUROC(ESI 3-5) difference vs deployed
rng=np.random.default_rng(SEED); hosp=test.hospcode.values; uh=np.unique(hosp); idx={h:np.where((hosp==h)&s22)[0] for h in uh}
base=scores["2021 only (deployed)"]; boot={k:[] for k in scores if k!="2021 only (deployed)"}
for _ in range(400):
    ii=np.concatenate([idx[h] for h in rng.choice(uh,len(uh))])
    if y22[ii].sum()==0: continue
    b0=roc_auc_score(y22[ii],base[ii])
    for k in boot: boot[k].append(roc_auc_score(y22[ii],scores[k][ii])-b0)
for k,v in boot.items():
    v=np.array(v); res[k]["auroc_esi35_diff_vs_deployed"]=float(res[k]["test_auroc_esi35"]-res["2021 only (deployed)"]["test_auroc_esi35"]); res[k]["diff_ci95"]=[float(np.percentile(v,2.5)),float(np.percentile(v,97.5))]
    print(k,"diff",round(res[k]["auroc_esi35_diff_vs_deployed"],4),"95% CI",np.round(res[k]["diff_ci95"],4))
res["_esi_only_auroc_esi35"]=esi_auc
json.dump(res,open("out/model_comparison.json","w"),indent=1)
pd.DataFrame({k:v for k,v in res.items() if not k.startswith("_")}).T.to_csv("out/model_comparison.csv")
pd.to_pickle({"scores":scores,"test":test},"out/scores.pkl")
