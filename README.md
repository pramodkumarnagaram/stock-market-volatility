# Nifty Volatility Research Lab

A local, mock-data starter for ranking stocks by their estimated probability of a **next-session move of at least 1% in either direction**. It is a research dashboard, not a trading system or a return guarantee.

## What it does now

- Creates reproducible synthetic OHLCV/news-style features for a Nifty-style universe.
- Trains a logistic-regression classifier on synthetic past sessions.
- Ranks the default universe or a comma-separated custom list of up to 10 symbols.
- Explains the inputs that raised each stock's score.

## Run it

### Backend

Install Python 3.11+ first if `py -3 --version` does not return a version. On this machine the Python launcher is present, but no Python runtime is currently installed.

```powershell
cd backend
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
py -3 -m pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

### Frontend

In a second PowerShell window:

```powershell
cd frontend
npm install
npm run dev
```

Open the local URL Vite prints (normally `http://localhost:5173`).

## API documentation

While the backend is running, browse `http://localhost:8000/docs`.

## Moving from mock data to live data

Replace `backend/app/mock_data.py` with an Upstox/news-provider ingestion layer. Keep tokens in a `.env` file, cache raw API responses, and only retrain/backtest with data that was available at prediction time. No paid API/data provider has been selected or purchased by this project.

## Important limitation

The 1% metric is a configurable research target (`abs(next-day return) >= 1%`). It is **not** a promise that any selected stock will earn 1%, and the app deliberately has no order-placement capability.
