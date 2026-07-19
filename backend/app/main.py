from __future__ import annotations

import math
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .mock_data import FEATURE_NAMES, NIFTY_50, generate_history, latest_snapshot

app = FastAPI(title="Nifty Volatility Research Lab", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
app.mount(
    "/dashboard/vendor",
    StaticFiles(directory=PROJECT_ROOT / "frontend" / "node_modules"),
    name="dashboard-vendor",
)
app.mount(
    "/dashboard",
    StaticFiles(directory=PROJECT_ROOT / "frontend" / "public", html=True),
    name="dashboard",
)


class UniverseRequest(BaseModel):
    symbols: list[str] = Field(min_length=1, max_length=10)


class SimpleLogisticRegression:
    """A minimal dependency-free trainer for the synthetic local demonstration."""

    def fit(self, x: list[list[float]], y: list[int], epochs: int = 80, rate: float = 0.18):
        width = len(x[0])
        self.means = [sum(row[column] for row in x) / len(x) for column in range(width)]
        self.scales = [max(1e-6, math.sqrt(sum((row[column] - self.means[column]) ** 2 for row in x) / len(x))) for column in range(width)]
        normalized = [[(value - self.means[column]) / self.scales[column] for column, value in enumerate(row)] for row in x]
        self.weights = [0.0] * width
        self.bias = 0.0
        for _ in range(epochs):
            gradients = [0.0] * width
            bias_gradient = 0.0
            for row, label in zip(normalized, y):
                score = self.bias + sum(weight * value for weight, value in zip(self.weights, row))
                prediction = 1 / (1 + math.exp(-max(-30, min(30, score))))
                error = prediction - label
                bias_gradient += error
                for column, value in enumerate(row):
                    gradients[column] += error * value
            scale = rate / len(y)
            self.bias -= scale * bias_gradient
            self.weights = [weight - scale * gradient for weight, gradient in zip(self.weights, gradients)]
        return self

    def predict_probability(self, row: list[float]) -> float:
        normalized = [(value - self.means[column]) / self.scales[column] for column, value in enumerate(row)]
        score = self.bias + sum(weight * value for weight, value in zip(self.weights, normalized))
        return 1 / (1 + math.exp(-max(-30, min(30, score))))


def train_model():
    data = generate_history(NIFTY_50, days=180)
    model = SimpleLogisticRegression()
    model.fit(data.x, data.y)
    return model, data


MODEL, TRAINING_DATA = train_model()


@app.get("/", include_in_schema=False)
def dashboard_home():
    return RedirectResponse(url="/dashboard/")


def make_explanations(record: dict) -> list[str]:
    reasons = []
    if record["sentiment"] >= 0.10:
        reasons.append(f"positive mock news sentiment ({record['sentiment']:.2f})")
    if record["return_5d"] > 0:
        reasons.append(f"positive 5-day momentum ({record['return_5d'] * 100:.2f}%)")
    if record["relative_volume"] >= 1.3:
        reasons.append("unusually high relative volume")
    if record["volatility_20d"] >= 0.028:
        reasons.append("elevated 20-day volatility")
    if record["news_count"] >= 2:
        reasons.append("multiple mock news events")
    if record["event_severity"] >= 0.45:
        reasons.append("high mock event-severity score")
    if record["india_vix_change"] >= 0.025:
        reasons.append("rising mock India VIX, supporting a larger move")
    return reasons or ["positive-screen eligibility only"]


def rank(symbols: list[str]):
    records = latest_snapshot(symbols)
    probabilities = [MODEL.predict_probability([record[name] for name in FEATURE_NAMES]) for record in records]
    ranked = []
    for record, probability in zip(records, probabilities):
        # Deliberately exclude negative-news and negative-momentum candidates.
        if record["sentiment"] < 0.10 or record["return_5d"] <= 0:
            continue
        ranked.append({
            "symbol": record["symbol"],
            "probability_of_positive_1pct_move": round(float(probability) * 100, 1),
            "features": {
                "five_day_return_pct": round(record["return_5d"] * 100, 2),
                "twenty_day_volatility_pct": round(record["volatility_20d"] * 100, 2),
                "relative_volume": round(record["relative_volume"], 2),
                "news_sentiment": round(record["sentiment"], 2),
                "news_count": record["news_count"],
                "event_severity": round(record["event_severity"], 2),
                "india_vix_change_pct": round(record["india_vix_change"] * 100, 2),
            },
            "reasons": make_explanations(record),
        })
    return sorted(ranked, key=lambda item: item["probability_of_positive_1pct_move"], reverse=True)


@app.get("/api/health")
def health():
    return {"status": "ok", "data_mode": "mock", "training_rows": len(TRAINING_DATA.y)}


@app.get("/api/rankings")
def default_rankings(limit: Annotated[int, Query(ge=1, le=50)] = 10):
    return {
        "data_mode": "mock",
        "target": "Probability of a positive next-session move of at least 1%; negative-news and negative-momentum stocks are excluded.",
        "rankings": rank(NIFTY_50)[:limit],
    }


@app.post("/api/rankings")
def custom_rankings(payload: UniverseRequest):
    symbols = [symbol.upper().strip() for symbol in payload.symbols if symbol.strip()]
    if not symbols:
        raise HTTPException(status_code=422, detail="Provide at least one stock symbol.")
    return {
        "data_mode": "mock",
        "target": "Probability of a positive next-session move of at least 1%; negative-news and negative-momentum stocks are excluded.",
        "rankings": rank(symbols),
    }


@app.post("/api/train")
def retrain():
    global MODEL, TRAINING_DATA
    MODEL, TRAINING_DATA = train_model()
    return {
        "message": "Mock model retrained.",
        "training_rows": len(TRAINING_DATA.y),
        "positive_rate_pct": round(sum(TRAINING_DATA.y) / len(TRAINING_DATA.y) * 100, 1),
    }
