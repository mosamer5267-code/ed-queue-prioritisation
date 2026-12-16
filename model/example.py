"""Run:  python example.py"""
from rapidq_model import RapidQModel

model = RapidQModel()

patient = {
    "age": 71, "sex": "female", "esi": 3,          # triage level from the nurse
    "ambulance": True, "injury": False,
    "temp": 99.1, "pulse": 118, "resp": 24, "bpsys": 92, "bpdias": 60, "popct": 91, "pain": 6,
    "hour": 14, "weekend": False,
    "complaint_group": 10,                          # see complaint_groups.py
}
print(model.predict(patient))
