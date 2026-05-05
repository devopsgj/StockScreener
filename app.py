"""
Streamlit dashboard for the Stock Screener.

Run:  streamlit run app.py --server.port 8501
"""

from __future__ import annotations

import time
from datetime import datetime

import pandas as pd
import streamlit as st

from screener import screen, PE_MAX, VOL_RATIO_MIN, RSI_MIN

try:
    from streamlit_autorefresh import st_autorefresh
    HAS_AUTOREFRESH = True
except Exception:  # noqa: BLE001
    HAS_AUTOREFRESH = False


st.set_page_config(
    page_title="Stock Screener — NSE / NYSE",
    page_icon="📈",
    layout="wide",
)

# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------

with st.sidebar:
    st.title("Stock Screener")
    market = st.radio(
        "Market",
        options=["NSE (Nifty 500)", "NYSE (US)"],
        index=0,
        help="Pick the universe of stocks to screen.",
    )
    market_code = "NSE" if market.startswith("NSE") else "NYSE"

    st.divider()
    st.subheader("Filters")
    pe_max = st.number_input("Max P/E", value=float(PE_MAX), min_value=1.0, max_value=200.0, step=1.0)
    vol_min = st.number_input("Min volume ratio", value=float(VOL_RATIO_MIN), min_value=1.0, max_value=20.0, step=0.5)
    rsi_min = st.number_input("Min RSI", value=float(RSI_MIN), min_value=0.0, max_value=100.0, step=5.0)
    top_n = st.slider("Top N", min_value=5, max_value=50, value=20, step=5)

    st.divider()
    st.subheader("Refresh")
    refresh_mode = st.radio(
        "Mode",
        options=["Auto (60s)", "Auto (5min)", "Manual"],
        index=0,
        help="yfinance has soft rate limits — 60s is the floor we recommend.",
    )

    refresh_now = st.button("🔄 Refresh now", use_container_width=True)


# Map refresh-mode → seconds (None = manual only)
_INTERVAL_MAP = {"Auto (60s)": 60, "Auto (5min)": 300, "Manual": None}
interval_s = _INTERVAL_MAP[refresh_mode]

# Auto-refresh (only when not in manual mode)
if interval_s is not None and HAS_AUTOREFRESH:
    st_autorefresh(interval=interval_s * 1000, key="screener-autorefresh")


# ---------------------------------------------------------------------------
# Cached screener call (TTL slightly under refresh interval, so each rerun
# triggers exactly one fresh fetch and inner widgets share the result).
# ---------------------------------------------------------------------------


@st.cache_data(ttl=55, show_spinner=False)
def _cached_screen(market_code: str, pe_max: float, vol_min: float, rsi_min: float):
    return screen(market_code, pe_max=pe_max, vol_ratio_min=vol_min, rsi_min=rsi_min)


if refresh_now:
    _cached_screen.clear()


# ---------------------------------------------------------------------------
# Header
# ---------------------------------------------------------------------------

st.title("📈 Stock Screener")
st.caption(
    f"Filters: **P/E < {pe_max:g}** · **Volume > {vol_min:g}× 20-day avg** · **RSI(14) > {rsi_min:g}** · "
    f"Ranked by composite score (lower P/E + higher volume ratio + higher RSI)"
)

with st.spinner(f"Fetching {market_code} data — please wait, this can take 20–60 s on first load…"):
    t0 = time.time()
    result = _cached_screen(market_code, float(pe_max), float(vol_min), float(rsi_min))
    elapsed = time.time() - t0

# ---------------------------------------------------------------------------
# Status row
# ---------------------------------------------------------------------------

c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("Universe", result.universe_size)
c2.metric("History fetched", result.history_count)
c3.metric("Passed indicators", result.candidates_after_indicators)
c4.metric("Final matches", result.final_count)
c5.metric("Last update", datetime.now().strftime("%H:%M:%S"))

if interval_s:
    st.caption(f"Auto-refreshing every {interval_s}s · last fetch took {elapsed:.1f}s")
else:
    st.caption(f"Manual refresh mode · last fetch took {elapsed:.1f}s")

st.divider()

# ---------------------------------------------------------------------------
# Results table
# ---------------------------------------------------------------------------

if result.df.empty:
    st.info(
        "No stocks currently pass all three filters. This is normal — "
        "the volume-spike + RSI + P/E combination is intentionally selective. "
        "Try loosening the filters in the sidebar, or wait for the next refresh."
    )
else:
    df = result.df.head(top_n).copy()
    df.index = df.index + 1
    df.index.name = "Rank"

    # Format columns
    df_display = df.copy()
    price_fmt = "{:,.2f}" if market_code == "NSE" else "${:,.2f}"
    for col in ("Price", "Entry", "Stop", "Target"):
        if col in df_display.columns:
            df_display[col] = df_display[col].map(lambda v: price_fmt.format(v) if pd.notna(v) else "—")
    df_display["PE"] = df_display["PE"].map("{:.2f}".format)
    df_display["VolRatio"] = df_display["VolRatio"].map("{:.2f}×".format)
    df_display["RSI"] = df_display["RSI"].map("{:.1f}".format)
    df_display["Score"] = df_display["Score"].map("{:.3f}".format)
    if "ATR" in df_display.columns:
        df_display["ATR"] = df_display["ATR"].map(lambda v: price_fmt.format(v) if pd.notna(v) else "—")
    if "RR" in df_display.columns:
        df_display["RR"] = df_display["RR"].map(lambda v: f"{v:.1f}:1" if pd.notna(v) else "—")

    st.subheader(f"Top {min(top_n, len(df))} matches — {market_code}")
    st.warning(
        "**Entry / Stop / Target are computed technical levels, not investment advice.** "
        "Stop = Entry − 2×ATR(14); Target = Entry + 4×ATR(14) (2:1 reward:risk). "
        "Always do your own analysis — past patterns don't guarantee future moves.",
        icon="⚠️",
    )
    st.dataframe(
        df_display,
        use_container_width=True,
        column_config={
            "Symbol": st.column_config.TextColumn("Ticker", width="small"),
            "Name": st.column_config.TextColumn("Company"),
            "Price": st.column_config.TextColumn("Price"),
            "PE": st.column_config.TextColumn("P/E"),
            "VolRatio": st.column_config.TextColumn("Vol×"),
            "RSI": st.column_config.TextColumn("RSI(14)"),
            "Score": st.column_config.TextColumn("Score"),
            "Entry": st.column_config.TextColumn("Entry"),
            "Stop": st.column_config.TextColumn("Stop ↓"),
            "Target": st.column_config.TextColumn("Target ↑"),
            "ATR": st.column_config.TextColumn("ATR(14)"),
            "RR": st.column_config.TextColumn("R:R"),
        },
    )

    # Mini bar charts for quick visual scanning
    st.divider()
    st.subheader("Visual snapshot")
    col_a, col_b, col_c = st.columns(3)
    with col_a:
        st.caption("Volume ratio (×)")
        st.bar_chart(df.set_index("Symbol")["VolRatio"], height=240)
    with col_b:
        st.caption("RSI(14)")
        st.bar_chart(df.set_index("Symbol")["RSI"], height=240)
    with col_c:
        st.caption("P/E (lower is better)")
        st.bar_chart(df.set_index("Symbol")["PE"], height=240)

# ---------------------------------------------------------------------------
# Footer
# ---------------------------------------------------------------------------

with st.expander("ℹ️  About / methodology"):
    st.markdown(
        """
**Pipeline**

1. Load the ticker universe (Nifty 500 or major NYSE-listed) from a bundled CSV.
2. Batch-download ~3 months of daily OHLCV via `yfinance` (one HTTP call for all tickers).
3. Compute per-ticker:
   * latest close price
   * volume ratio = today's volume ÷ mean(prior 20-day volume)
   * RSI(14) using Wilder's smoothing
   * ATR(14) — Average True Range, a volatility measure
4. Apply cheap filters first (volume ratio, RSI), then fetch trailing P/E only
   for survivors (saves API calls).
5. Drop any ticker with missing or non-positive P/E.
6. Apply the P/E filter, then rank by a composite score:

   `score = 0.34 · (1 − P/E_norm) + 0.33 · VolRatio_norm + 0.33 · RSI_norm`

   (each metric min-max normalized within the candidate set)

**Trade-level math (technical, not advice)**
* **Entry** = current close
* **Stop loss** = Entry − 2 × ATR(14)  (volatility-adjusted)
* **Target** = Entry + 4 × ATR(14)  (gives a 2:1 reward-to-risk ratio)

ATR adapts the stop and target to each stock's volatility — a calm large-cap
gets a tighter absolute stop than a noisy small-cap. These are well-known
levels (Wilder, 1978; Chuck LeBeau "ATR trailing stop") used as a starting
point — they don't predict where a stock will actually go.

**Rate limits.** yfinance hits unofficial Yahoo endpoints. We mitigate by
batching the price download, throttling fundamentals fetches with a thread
pool of 8, caching results for 55 s, and capping the auto-refresh at 60 s.

**Data caveats.** This tool is for screening / research only, not investment
advice. P/E, RSI, ATR, and volume figures are pulled from public delayed
feeds. The author is not a financial advisor; verify any signal before
acting on it.
        """
    )
