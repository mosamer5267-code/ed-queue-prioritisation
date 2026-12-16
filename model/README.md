# The RAPID-Q model: use it in your own app

This folder has the trained machine-learning models from the thesis, ready to use. Copy the whole `model/` folder
into your project.

## What it predicts

For a patient in the emergency department, at triage, it gives:

| Output | Meaning |
|---|---|
| `risk` | Chance (0 to 1) that the visit ends in intensive care, the operating room, the cardiac cath lab or death in the ED |
| `flag` | `true` if the patient is ESI 3, 4 or 5 and their risk is in the top 10%; these patients should be seen sooner |
| `quick_probability` | Chance (0 to 1) that the patient goes home without blood tests or scans (ESI 3-5 only) |
| `quick` | `true` if the patient is likely a quick case, for example for a fast track |
| `risk_without_esi` | The risk estimated without the triage level, for before triage |

The scores are good for **ranking** patients (who is more at risk), not as exact probabilities.

## Install

```
pip install -r requirements.txt
```

Use **scikit-learn 1.9.1** exactly; the model files do not load with other versions.

## Option 1: use it in Python

```python
from rapidq_model import RapidQModel

model = RapidQModel()
result = model.predict({"age": 71, "sex": "female", "esi": 3, "pulse": 118, "popct": 91})
print(result)
# {'risk_without_esi': 0.1, 'risk': 0.08, 'flag': True, 'quick_probability': 0.24, 'quick': False}  (rounded)
```

See `example.py` for a full patient.

## Option 2: use it from any web app (JavaScript, PHP, ...)

Start the small API:

```
python api.py
```

Then send the patient as JSON to `http://127.0.0.1:8000/predict`. In JavaScript:

```javascript
const res = await fetch("http://127.0.0.1:8000/predict", {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ age: 71, sex: "female", esi: 3, pulse: 118, popct: 91 })
});
const result = await res.json();   // { risk: ..., flag: true, quick: false, ... }
```

You can also send a list of patients. `GET /info` returns the cutoffs and the list of complaint groups.

## Patient inputs

Only `age` is required. Leave out anything you do not know; the model handles missing values the same way it did in
training.

| Field | Meaning | Unit / values |
|---|---|---|
| `age` | Age (required) | years, 0-120 |
| `sex` | Sex | `"female"` or `"male"` |
| `esi` | Triage level from the nurse | 1 (most urgent) to 5; needed for `risk`, `flag` and `quick` |
| `ambulance` | Arrived by ambulance | `true` / `false` |
| `injury` | Visit is because of an injury | `true` / `false` |
| `temp` | Temperature | **degrees Fahrenheit** (98.6 = normal) |
| `pulse` | Heart rate | beats per minute |
| `resp` | Breathing rate | breaths per minute |
| `bpsys`, `bpdias` | Blood pressure | mmHg |
| `popct` | Oxygen saturation | % |
| `pain` | Pain score | 0-10 |
| `hour` | Hour of arrival | 0-23 |
| `weekend` | Arrived on Saturday or Sunday | `true` / `false` |
| `complaint_group` | Main complaint group | number, see `complaint_groups.py` (e.g. 10 = general symptoms, 14 = respiratory) |

## How good is it?

Trained on 46,988 US emergency visits (NHAMCS 2018-2021) and tested on 10,125 visits from 2022:

- Among ESI 3-5 patients, it ranks the critical ones better than the triage level alone (AUROC 0.777 against 0.648).
- The flag marks about 10.8% of ESI 3-5 patients and catches about 35% of the critical ones among them; most flagged
  patients (about 93%) are not critical.
- The quick model reaches an AUROC of 0.858, and about 79% of the patients it labels quick really are.

## Important

- Research prototype, **not approved for clinical use**. Do not use it to make decisions about real patients.
- Trained on US data; it may work differently in other countries and hospitals and should be checked on local data first.
- The flag should support the nurse, never replace the triage decision.
