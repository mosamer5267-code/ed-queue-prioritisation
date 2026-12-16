# Machine Learning-Based Prediction of Emergency Department Admission Surges

Code for the bachelor thesis of **Moustafa Amer** (13001482), Business Informatics, German International University (GIU),
supervised by Dr. Mona Ali and Dr. Mohamed Gabr.

The project builds **RAPID-Q (Risk-Aware Prioritisation with Intelligent Dispatch)**: machine-learning models that use
data available at triage to change the order of the ED waiting room, tested in a discrete-event simulation and built into
a working web prototype.

| Contribution | What it is | Code |
|---|---|---|
| C1 | Random-forest risk flag for ESI 3-5 patients at high risk of a critical outcome | `app/train4.py`, `app/edml.py`, `analysis/risk_model/` |
| C2 | Protected-promote queue rule (flagged patients move up, never ahead of ESI 1-2) | `app/queue_logic.py`, `analysis/simulation/` |
| C3 | QUICK model (home without tests), quick-first with a 30-minute guard, fast-track routing | `analysis/quick_fasttrack/`, `app/queue_logic.py` |
| C4 | Flask web prototype: areas and shifts, automatic call-next, head-of-ED overview, AI assistant | `app/` |

## Run the prototype

```
cd app
pip install -r requirements.txt
python app.py
```

Then open http://127.0.0.1:5000. On Windows you can also double-click `run.bat`. The trained models are included in
`app/models/`; they load only with the scikit-learn version pinned in `requirements.txt`. The tests run with
`python tests_app.py` (143 checks). See `app/README.md` for accounts, settings and the optional assistant
(set the environment variable `ANTHROPIC_API_KEY`; never commit a key).

## Reproduce the analysis

The data are the public-use ED files of the National Hospital Ambulatory Medical Care Survey (NHAMCS) 2018-2022 from the
US National Center for Health Statistics. They are not included here; download them from the NCHS website and put them
in `work/`. Run the scripts from the repository root in this order:

1. `analysis/data_prep/prep.py` - clean the five years with the same rules (writes `work/multi/out/frames.pkl`)
2. `analysis/risk_model/compare.py` and `app/train4.py` - compare models and train the risk model (C1)
3. `analysis/simulation/ed_sim_multi.py` - queue-rule simulation (C2)
4. `analysis/quick_fasttrack/` - `prep_quick.py`, `train_quick.py`, `sim_quick.py`, `sim_fasttrack.py` (C3)
5. `analysis/tuning/` - fine-tuning check (`tune.py`, `sim_tuned.py`) and the comparison with the AnyLogic test (`cmp_anylogic.py`)

Every script uses the random seed 2026. The result files used in the thesis tables are in `results/`.

## Disclaimer

This is a research prototype. It is **not validated for clinical use** and must not be used to make decisions about real
patients. The data are US survey data; results show whether the idea is worth testing locally, not what it will achieve
in a given hospital.
