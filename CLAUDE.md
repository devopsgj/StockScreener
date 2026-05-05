# Stock Screener — NSE Nifty 500 / NYSE

A Python + Streamlit dashboard that screens stocks for a momentum-value setup:

- **P/E ratio < 20** (value filter)
- **Volume > 2× the 20-day average volume** (volume spike / unusual activity)
- **RSI(14) > 50** (positive momentum)

The user picks a market (Indian NSE Nifty 500 **or** US NYSE-listed) from a sidebar and the dashboard auto-refreshes every 60 seconds. Results are ranked by a composite score (low P/E + high volume ratio + high RSI).

## Architecture

```
Stock Screener/
├── CLAUDE.md              # this file
├── README.md              # user-facing run instructions
├── requirements.txt       # Python deps
├── app.py                 # Streamlit UI (entry point)
├── screener.py            # Core logic: data fetch, indicators, filtering, ranking
└── data/
    ├── nifty500.csv       # NSE Nifty 500 tickers (with .NS suffix for yfinance)
    └── nyse.csv           # Major NYSE-listed US tickers
```

### Module responsibilities

- **`screener.py`**
  - `load_universe(market)` — reads the ticker list CSV.
  - `fetch_history(tickers, period='3mo')` — batch download price/volume history via `yf.download(...)` (one call, all tickers, much faster + rate-limit friendly).
  - `fetch_fundamentals(tickers)` — pulls `trailingPE` per ticker via `yf.Ticker().fast_info` / `.info`. Done in parallel with a thread pool, throttled.
  - `compute_rsi(close, period=14)` — Wilder's RSI on the close series.
  - `screen(market)` — orchestrates: load → history → fundamentals → compute indicators → apply 3 filters → composite-rank → return DataFrame.

- **`app.py`**
  - Sidebar: market selector, refresh toggle, "Refresh now" button.
  - Auto-rerun every 60 s using `st.autorefresh` (or fallback to `time.sleep + st.rerun`).
  - Uses `@st.cache_data(ttl=55)` so multiple widgets in one render share the same fetch.
  - Renders: status header (last updated, count of matches), top-20 table with columns `Ticker | Price | P/E | Vol Ratio | RSI | Score`.

## Filters and indicators

- **P/E**: `trailingPE` from yfinance fundamentals. Stocks with missing or non-positive P/E are excluded.
- **Volume ratio**: `today_volume / mean(volume[-21:-1])` — i.e. today vs the prior 20 trading days. Threshold > 2.0.
- **RSI(14)**: standard Wilder's smoothing on daily closes. Threshold > 50.

## Ranking — composite score

Each metric is min-max normalized across the candidate set, then combined:

```
score = 0.34 * (1 - pe_norm)        # lower P/E is better
      + 0.33 * vol_ratio_norm       # higher volume ratio is better
      + 0.33 * rsi_norm             # higher RSI is better
```

Top 20 by `score` are shown.

## Rate-limit considerations

yfinance hits Yahoo Finance's public endpoints; there's no published quota but aggressive polling triggers HTTP 429. Mitigations in this project:

- **Batch download**: one `yf.download(tickers=...)` call for all 500 tickers gives history in a single request stream.
- **Cache TTL = 55 s** (Streamlit `@st.cache_data`) — even if the page reloads or multiple users hit it, Yahoo is queried at most once a minute.
- **Fundamentals throttled**: `ThreadPoolExecutor(max_workers=8)` plus a small per-call sleep, and results cached for 1 hour (P/E doesn't change intra-day for a screener).
- **Default refresh = 60 s**. Users can switch to manual / 5-minute mode in the sidebar.

## Running

```bash
pip install -r requirements.txt
streamlit run app.py --server.port 8501
```

Then open `http://localhost:8501`.
