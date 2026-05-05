"""
Core stock-screening logic.

Filters:
  * trailing P/E < 20
  * latest volume > 2 x mean(prior 20-day volume)
  * RSI(14) > 50

Ranking:
  composite = 0.34 * (1 - pe_norm) + 0.33 * vol_ratio_norm + 0.33 * rsi_norm

Trade levels (technical, NOT investment advice):
  entry  = latest close
  stop   = entry - 2 * ATR(14)
  target = entry + 4 * ATR(14)        # 2:1 reward:risk
"""

from __future__ import annotations

import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

import numpy as np
import pandas as pd
import yfinance as yf

logger = logging.getLogger(__name__)

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")

PE_MAX = 20.0
VOL_RATIO_MIN = 2.0
RSI_MIN = 50.0
RSI_PERIOD = 14
VOL_LOOKBACK = 20
HISTORY_PERIOD = "3mo"

ATR_PERIOD = 14
ATR_STOP_MULT = 2.0
ATR_TARGET_MULT = 4.0

NSE_NIFTY500_URL = "https://archives.nseindia.com/content/indices/ind_nifty500list.csv"
LIVE_CACHE_HOURS = 24


def _fetch_live_nifty500():
    try:
        import urllib.request
        from io import StringIO
        req = urllib.request.Request(
            NSE_NIFTY500_URL,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
                "Accept": "text/csv,*/*;q=0.9",
            },
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        df = pd.read_csv(StringIO(raw))
        if "Symbol" not in df.columns or "Company Name" not in df.columns:
            return None
        out = pd.DataFrame({
            "Symbol": df["Symbol"].astype(str).str.strip() + ".NS",
            "Name": df["Company Name"].astype(str).str.strip(),
        })
        out = out.drop_duplicates(subset="Symbol").reset_index(drop=True)
        if len(out) < 100:
            return None
        return out
    except Exception as e:
        logger.debug("Live Nifty 500 fetch failed: %s", e)
        return None


def _maybe_refresh_nifty500_cache():
    path = os.path.join(DATA_DIR, "nifty500.csv")
    try:
        age_hours = (time.time() - os.path.getmtime(path)) / 3600.0
    except OSError:
        age_hours = float("inf")
    if age_hours < LIVE_CACHE_HOURS:
        return
    live = _fetch_live_nifty500()
    if live is not None and len(live) >= 100:
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            live.to_csv(path, index=False)
            logger.info("Refreshed Nifty 500 list (%d tickers)", len(live))
        except OSError as e:
            logger.debug("Could not write refreshed Nifty 500 list: %s", e)


def load_universe(market):
    market = market.upper()
    if market == "NSE":
        _maybe_refresh_nifty500_cache()
        path = os.path.join(DATA_DIR, "nifty500.csv")
    elif market == "NYSE":
        path = os.path.join(DATA_DIR, "nyse.csv")
    else:
        raise ValueError("Unknown market %r, expected 'NSE' or 'NYSE'" % market)
    df = pd.read_csv(path)
    df = df.drop_duplicates(subset="Symbol").reset_index(drop=True)
    return df


def compute_atr(high, low, close, period=ATR_PERIOD):
    """Wilder's Average True Range."""
    prev_close = close.shift(1)
    tr = pd.concat(
        [(high - low), (high - prev_close).abs(), (low - prev_close).abs()],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()


def compute_rsi(close, period=RSI_PERIOD):
    """Wilder's RSI; handles no-loss edge case → 100."""
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1.0/period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1.0/period, adjust=False, min_periods=period).mean()
    rsi = pd.Series(np.nan, index=close.index)
    valid = avg_gain.notna() & avg_loss.notna()
    nonzero_loss = valid & (avg_loss > 0)
    rs = avg_gain[nonzero_loss] / avg_loss[nonzero_loss]
    rsi.loc[nonzero_loss] = 100.0 - (100.0 / (1.0 + rs))
    no_loss = valid & (avg_loss == 0)
    rsi.loc[no_loss & (avg_gain > 0)] = 100.0
    rsi.loc[no_loss & (avg_gain == 0)] = 50.0
    return rsi


def latest_metrics(close, volume, high=None, low=None):
    close = close.dropna()
    volume = volume.dropna()
    if len(close) < max(VOL_LOOKBACK + 1, RSI_PERIOD + 1):
        return None
    if len(volume) < VOL_LOOKBACK + 1:
        return None

    last_close = float(close.iloc[-1])
    last_vol = float(volume.iloc[-1])
    avg_vol_20 = float(volume.iloc[-(VOL_LOOKBACK + 1):-1].mean())
    if not avg_vol_20 or np.isnan(avg_vol_20):
        return None
    vol_ratio = last_vol / avg_vol_20

    rsi_series = compute_rsi(close, RSI_PERIOD)
    if rsi_series.empty or pd.isna(rsi_series.iloc[-1]):
        return None
    rsi = float(rsi_series.iloc[-1])

    out = {"price": last_close, "vol_ratio": vol_ratio, "rsi": rsi}

    if high is not None and low is not None:
        h = high.dropna()
        l = low.dropna()
        if len(h) >= ATR_PERIOD + 1 and len(l) >= ATR_PERIOD + 1:
            atr_series = compute_atr(h, l, close, ATR_PERIOD)
            if not atr_series.empty and not pd.isna(atr_series.iloc[-1]):
                atr = float(atr_series.iloc[-1])
                if atr > 0:
                    entry = last_close
                    stop = entry - ATR_STOP_MULT * atr
                    target = entry + ATR_TARGET_MULT * atr
                    out.update({"atr": atr, "entry": entry, "stop": stop, "target": target})
    return out


def fetch_history(tickers, period=HISTORY_PERIOD):
    if not tickers:
        return {}
    raw = yf.download(
        tickers=" ".join(tickers),
        period=period,
        interval="1d",
        group_by="ticker",
        auto_adjust=False,
        progress=False,
        threads=True,
    )
    out = {}
    if raw is None or raw.empty:
        return out
    if isinstance(raw.columns, pd.MultiIndex):
        for sym in tickers:
            if sym in raw.columns.get_level_values(0):
                df = raw[sym].dropna(how="all")
                if not df.empty:
                    out[sym] = df
    else:
        out[tickers[0]] = raw
    return out


def _fetch_pe_one(symbol, retries=2, sleep_between=0.05):
    for attempt in range(retries + 1):
        try:
            t = yf.Ticker(symbol)
            pe = None
            try:
                fi = t.fast_info
                pe = getattr(fi, "trailing_pe", None)
                if pe is None and isinstance(fi, dict):
                    pe = fi.get("trailingPE") or fi.get("trailing_pe")
            except Exception:
                pe = None
            if pe is None:
                info = t.info or {}
                pe = info.get("trailingPE")
            if pe is None or (isinstance(pe, float) and (np.isnan(pe) or pe <= 0)):
                return symbol, None
            return symbol, float(pe)
        except Exception as e:
            if attempt < retries:
                time.sleep(0.5 * (attempt + 1))
                continue
            logger.debug("PE fetch failed for %s: %s", symbol, e)
            return symbol, None
        finally:
            time.sleep(sleep_between)
    return symbol, None


def fetch_pe_ratios(tickers, max_workers=8):
    out = {}
    if not tickers:
        return out
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futures = {ex.submit(_fetch_pe_one, sym): sym for sym in tickers}
        for fut in as_completed(futures):
            sym, pe = fut.result()
            out[sym] = pe
    return out


@dataclass
class ScreenResult:
    df: pd.DataFrame
    universe_size: int
    history_count: int
    candidates_after_indicators: int
    final_count: int


def _normalize(s):
    s = s.astype(float)
    lo, hi = s.min(), s.max()
    if not np.isfinite(lo) or not np.isfinite(hi) or hi == lo:
        return pd.Series([0.5] * len(s), index=s.index)
    return (s - lo) / (hi - lo)


COLS = ["Symbol", "Name", "Price", "PE", "VolRatio", "RSI", "Score",
        "Entry", "Stop", "Target", "ATR", "RR"]


def screen(market, pe_max=PE_MAX, vol_ratio_min=VOL_RATIO_MIN, rsi_min=RSI_MIN):
    universe = load_universe(market)
    tickers = universe["Symbol"].tolist()
    name_map = dict(zip(universe["Symbol"], universe["Name"]))

    hist = fetch_history(tickers)

    rows = []
    for sym, df in hist.items():
        if "Close" not in df.columns or "Volume" not in df.columns:
            continue
        h = df["High"] if "High" in df.columns else None
        l = df["Low"] if "Low" in df.columns else None
        m = latest_metrics(df["Close"], df["Volume"], high=h, low=l)
        if m is None:
            continue
        rows.append({"Symbol": sym, **m})
    indicators_df = pd.DataFrame(rows)
    cand = len(indicators_df)

    if indicators_df.empty:
        return ScreenResult(pd.DataFrame(columns=COLS), len(tickers), len(hist), 0, 0)

    pre_pe = indicators_df[
        (indicators_df["vol_ratio"] >= vol_ratio_min) & (indicators_df["rsi"] >= rsi_min)
    ].copy()
    if pre_pe.empty:
        return ScreenResult(pd.DataFrame(columns=COLS), len(tickers), len(hist), cand, 0)

    pe_map = fetch_pe_ratios(pre_pe["Symbol"].tolist())
    pre_pe["pe"] = pre_pe["Symbol"].map(pe_map)
    final = pre_pe[(pre_pe["pe"].notna()) & (pre_pe["pe"] > 0) & (pre_pe["pe"] < pe_max)].copy()
    if final.empty:
        return ScreenResult(pd.DataFrame(columns=COLS), len(tickers), len(hist), cand, 0)

    pe_norm = _normalize(final["pe"])
    vol_norm = _normalize(final["vol_ratio"])
    rsi_norm = _normalize(final["rsi"])
    final["score"] = 0.34 * (1.0 - pe_norm) + 0.33 * vol_norm + 0.33 * rsi_norm
    final["Name"] = final["Symbol"].map(name_map).fillna("")

    out = final.sort_values("score", ascending=False).reset_index(drop=True)
    out = out.rename(columns={
        "price": "Price", "pe": "PE", "vol_ratio": "VolRatio", "rsi": "RSI",
        "score": "Score", "atr": "ATR", "entry": "Entry", "stop": "Stop", "target": "Target",
    })
    for col in ("ATR", "Entry", "Stop", "Target"):
        if col not in out.columns:
            out[col] = np.nan
    out["RR"] = (out["Target"] - out["Entry"]) / (out["Entry"] - out["Stop"])
    out = out[COLS]

    return ScreenResult(
        df=out,
        universe_size=len(tickers),
        history_count=len(hist),
        candidates_after_indicators=cand,
        final_count=len(out),
    )


__all__ = ["screen", "load_universe", "fetch_history", "fetch_pe_ratios",
           "compute_rsi", "compute_atr", "latest_metrics", "ScreenResult",
           "PE_MAX", "VOL_RATIO_MIN", "RSI_MIN",
           "ATR_PERIOD", "ATR_STOP_MULT", "ATR_TARGET_MULT"]
