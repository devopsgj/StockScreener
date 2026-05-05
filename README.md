# Stock Screener — NSE Nifty 500 / NYSE

A Streamlit dashboard that screens stocks for a momentum + value setup:

- **P/E ratio < 20**
- **Today's volume > 2× the 20-day average volume**
- **RSI(14) > 50**

Pick **NSE (Nifty 500)** or **NYSE (US)** in the sidebar. The dashboard auto-refreshes every 60 seconds and ranks survivors by a composite score (low P/E + high volume ratio + high RSI).

## Setup

You need **Python 3.10 or newer**. From the project folder:

```powershell
# 1. (recommended) create a virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. install dependencies
pip install -r requirements.txt

# 3. launch the app
streamlit run app.py --server.port 8501
```

Then open **http://localhost:8501** in your browser.

> The first load takes 20–60 seconds because yfinance has to download ~3 months of history for every ticker in the universe (≈400 tickers per market). Subsequent refreshes are much faster thanks to caching.

## Port

By default the app runs on **port 8501**. To use a different port:

```powershell
streamlit run app.py --server.port 8600
```

## Files

| File | Purpose |
|---|---|
| `app.py` | Streamlit UI — sidebar, auto-refresh, results table, charts |
| `screener.py` | Core logic: data fetch, RSI/volume indicators, filtering, ranking |
| `data/nifty500.csv` | NSE Nifty 500 tickers (with `.NS` suffix for yfinance) |
| `data/nyse.csv` | Major NYSE-listed US tickers |
| `requirements.txt` | Python dependencies |
| `CLAUDE.md` | Architecture / design notes |

## Sidebar controls

- **Market** — NSE Nifty 500 or NYSE
- **Filters** — adjust P/E max, volume-ratio min, RSI min on the fly
- **Top N** — show 5–50 results (default 20)
- **Refresh mode** — Auto every 60 s (default), Auto every 5 min, or Manual
- **Refresh now** — clear the cache and re-fetch immediately

## Rate-limit notes

yfinance uses unofficial Yahoo Finance endpoints which throttle aggressive polling. The app mitigates this by:

- Doing **one** batch HTTP call for all OHLCV data (`yf.download` with multiple tickers).
- Fetching trailing P/E **only for survivors of the cheap filters**, not the whole universe.
- Caching screening results for **55 s** so duplicate widget renders share the same fetch.
- Capping default auto-refresh at **60 s**. (15 s polling will trigger HTTP 429 — avoid.)

## Troubleshooting

- **Empty results** — totally normal. The volume-spike + momentum + value combo is selective; on a quiet trading day the table can be empty. Loosen the filters in the sidebar to test.
- **HTTP 429 / "Too Many Requests"** — switch refresh mode to *Manual* or *Auto (5 min)* and wait a few minutes.
- **Some tickers missing** — yfinance occasionally returns no data for thinly-traded names; those are silently skipped.
- **First load slow** — expected on cold cache. Once the first refresh completes, subsequent updates are fast.

## Disclaimer

This tool is for screening and research only. It is **not investment advice**. Data is delayed and supplied by Yahoo Finance via the `yfinance` library; verify any actionable signal against an authoritative source before trading.
