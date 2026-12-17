# Machine Learning-Based Prediction of Emergency Department Admission Surges: Risk-Aware Queue Prioritisation of Under-Triaged Patients (RAPID-Q)

Bachelor thesis project by **Moustafa Amer** (13001482), Business Informatics, German International University (GIU).
Supervisors: **Dr. Mona Ali** and **Dr. Mohamed Gabr**.

## What is this?

In an emergency department, a nurse gives every patient a triage level (ESI 1 to 5) and patients are seen in that order.
Sometimes a patient gets a level that is too low and waits too long. This project uses machine learning to spot those
patients and move them up the queue safely.

It has three parts:

| Folder | What is inside |
|---|---|
| `app/` | The web app (nurse, doctor and head-of-ED screens) with the trained models |
| `analysis/` | The scripts that clean the data, train the models and run the queue simulations |
| `model/` | **The trained model on its own, ready to use in your own app** (see `model/README.md`) |
| `results/` | The result files used in the thesis tables |

## How to run the web app

You need Python 3.10 or newer.

```
cd app
pip install -r requirements.txt
python app.py
```

Then open **http://127.0.0.1:5000** in your browser. On Windows you can also just double-click `run.bat`.
The first time, the app asks you to create a hospital and an account.

## The data

The models were trained on the **National Hospital Ambulatory Medical Care Survey (NHAMCS)**, emergency department
files 2018 to 2022.

- **Owner:** the National Center for Health Statistics (NCHS), part of the US Centers for Disease Control and
  Prevention (CDC).
- **About the survey:** https://www.cdc.gov/nchs/nhamcs/
- **Documentation by year:** https://www.cdc.gov/nchs/nhamcs/documentation/index.html
- **Download the data files (Stata format, used here):** https://ftp.cdc.gov/pub/Health_Statistics/NCHS/dataset_documentation/nhamcs/stata/
- **Other formats:** https://ftp.cdc.gov/pub/Health_Statistics/NCHS/Datasets/NHAMCS/

The data are free and public, but they are **not included in this repository**. NCHS asks every user to use the data
only for statistical analysis and never to try to identify a person or a hospital. See `data/README.md` for which files
to download and where to put them.

## How to repeat the analysis (optional)

1. Download the five data files and put them in `data/` (see `data/README.md`).
2. Run the scripts from this main folder, in this order:
   - `python analysis/data_prep/prep.py` - cleans the data
   - `python app/train4.py` - trains the risk model
   - `python analysis/simulation/ed_sim_multi.py` - tests the queue rules
   - `python analysis/simulation/sim_oos.py` - checks the queue rule on 2018-2020 patients not used to choose it
   - the scripts in `analysis/quick_fasttrack/` - the QUICK model and fast track

## Important

This is a student research prototype. It is **not approved for clinical use** and must not be used for real patients.
