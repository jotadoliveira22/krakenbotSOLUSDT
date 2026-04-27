"""Indicadores tecnicos y logica de la Estrategia v2 (reversion a la media)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np
import pandas as pd

from config import StrategyConfig


# --------------------------------------------------------------- indicadores
def ema(series: pd.Series, length: int) -> pd.Series:
    return series.ewm(span=length, adjust=False).mean()


def sma(series: pd.Series, length: int) -> pd.Series:
    return series.rolling(window=length, min_periods=length).mean()


def bollinger(series: pd.Series, length: int, mult: float):
    mid = sma(series, length)
    std = series.rolling(window=length, min_periods=length).std(ddof=0)
    upper = mid + mult * std
    lower = mid - mult * std
    return lower, mid, upper


def rsi(series: pd.Series, length: int) -> pd.Series:
    """RSI tipo Wilder (igual al de TradingView)."""
    delta = series.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1.0 / length, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / length, adjust=False).mean()
    out = pd.Series(np.nan, index=series.index)
    # Si no hay perdidas: RSI = 100. Si no hay ganancias: RSI = 0.
    no_loss = avg_loss == 0
    no_gain = avg_gain == 0
    out[no_loss & ~no_gain] = 100.0
    out[no_gain & ~no_loss] = 0.0
    both_zero = no_loss & no_gain
    out[both_zero] = 50.0
    valid = ~(no_loss | no_gain)
    rs = avg_gain[valid] / avg_loss[valid]
    out[valid] = 100 - (100 / (1 + rs))
    return out.fillna(50.0)


def atr(df: pd.DataFrame, length: int) -> pd.Series:
    high = df["high"]
    low = df["low"]
    close_prev = df["close"].shift(1)
    tr = pd.concat(
        [(high - low), (high - close_prev).abs(), (low - close_prev).abs()], axis=1
    ).max(axis=1)
    return tr.ewm(alpha=1.0 / length, adjust=False).mean()


# ----------------------------------------------------------------- senales
@dataclass
class Signal:
    long_entry: bool
    close: float
    bb_lower: float
    bb_mid: float
    bb_upper: float
    ema_fast: float
    ema_slow: float
    rsi: float
    atr: float
    volume: float
    volume_ma: float


def compute_indicators(df: pd.DataFrame, cfg: StrategyConfig) -> pd.DataFrame:
    out = df.copy()
    out["ema_fast"] = ema(out["close"], cfg.ema_fast)
    out["ema_slow"] = ema(out["close"], cfg.ema_slow)
    bb_low, bb_mid, bb_up = bollinger(out["close"], cfg.bb_length, cfg.bb_mult)
    out["bb_lower"] = bb_low
    out["bb_mid"] = bb_mid
    out["bb_upper"] = bb_up
    out["rsi"] = rsi(out["close"], cfg.rsi_length)
    out["atr"] = atr(out, cfg.atr_length)
    out["vol_ma"] = sma(out["volume"], cfg.volume_ma)
    return out


def evaluate_last_closed(df: pd.DataFrame, cfg: StrategyConfig) -> Optional[Signal]:
    """Evalua la ultima vela CERRADA del dataframe."""
    if len(df) < max(cfg.ema_slow, cfg.bb_length, cfg.atr_length) + 5:
        return None
    enriched = compute_indicators(df, cfg)
    row = enriched.iloc[-1]
    if row[["ema_fast", "ema_slow", "bb_lower", "rsi", "atr", "vol_ma"]].isna().any():
        return None

    long_entry = bool(
        (row["close"] > row["ema_slow"])
        and (row["ema_fast"] > row["ema_slow"])
        and (row["close"] <= row["bb_lower"])
        and (row["rsi"] < cfg.rsi_oversold)
        and (row["volume"] > row["vol_ma"])
    )
    return Signal(
        long_entry=long_entry,
        close=float(row["close"]),
        bb_lower=float(row["bb_lower"]),
        bb_mid=float(row["bb_mid"]),
        bb_upper=float(row["bb_upper"]),
        ema_fast=float(row["ema_fast"]),
        ema_slow=float(row["ema_slow"]),
        rsi=float(row["rsi"]),
        atr=float(row["atr"]),
        volume=float(row["volume"]),
        volume_ma=float(row["vol_ma"]),
    )
