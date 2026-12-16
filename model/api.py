"""Tiny web API around the model, so any web app (JavaScript, PHP, Java, ...) can use it.

Run:   python api.py          then send a POST request to http://127.0.0.1:8000/predict with the patient as JSON.
"""
from flask import Flask, jsonify, request
from rapidq_model import RapidQModel
from complaint_groups import LABELS

app = Flask(__name__)
model = RapidQModel()


@app.post("/predict")
def predict():
    data = request.get_json(silent=True)
    if data is None:
        return jsonify(error="Send the patient as JSON"), 400
    try:
        if isinstance(data, list):
            return jsonify(model.predict_many(data))
        return jsonify(model.predict(data))
    except ValueError as e:
        return jsonify(error=str(e)), 400


@app.get("/info")
def info():
    return jsonify(model=model.info, complaint_groups=LABELS)


if __name__ == "__main__":
    app.run(port=8000)
