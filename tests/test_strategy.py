"""Tests offline para indicadores, senal y gestion de posicion.

No requiere conexion a Kraken: usamos un cliente fake y datos sinteticos.
"""
from __future__ import annotations

import math
import os
import sys
from typing import List, Optional

import numpy as np
import pandas as pd

# Permitir ejecutar como script
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config import STRATEGY, RuntimeConfig  # noqa: E402
from position import Position  # noqa: E402
from strategy import (  # noqa: E402
    atr,
    bollinger,
    compute_indicators,
    ema,
    evaluate_last_closed,
    rsi,
)
import bot  # noqa: E402


# ----------------------------------------------------------- helpers test
def assert_close(a: float, b: float, tol: float = 1e-6, msg: str = "") -> None:
    if not math.isclose(a, b, rel_tol=tol, abs_tol=tol):
        raise AssertionError(f"{msg} esperado {b}, recibido {a}")


def make_uptrend_df(n: int = 300) -> pd.DataFrame:
    """Genera un dataframe con tendencia alcista clara."""
    np.random.seed(7)
    base = np.linspace(50, 200, n)
    noise = np.random.normal(0, 1.5, n)
    close = base + noise
    open_ = close - np.random.normal(0, 0.5, n)
    high = np.maximum(open_, close) + np.abs(np.random.normal(0.5, 0.5, n))
    low = np.minimum(open_, close) - np.abs(np.random.normal(0.5, 0.5, n))
    volume = np.random.normal(1000, 200, n).clip(min=10)
    times = np.arange(n) * 240 * 60  # 4h en segundos
    return pd.DataFrame({
        "time": times.astype(int),
        "open": open_, "high": high, "low": low, "close": close,
        "vwap": close, "volume": volume, "count": 100,
    })


# --------------------------------------------------------------- asserts
def test_indicators_basic():
    s = pd.Series([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], dtype=float)
    e = ema(s, 3).iloc[-1]
    assert e > 0, "EMA debe ser positiva"

    low, mid, up = bollinger(s, 5, 2.0)
    # En la ultima fila debe cumplirse low <= mid <= up
    assert low.iloc[-1] <= mid.iloc[-1] <= up.iloc[-1]

    r = rsi(s, 7).iloc[-1]
    # Serie monotonicamente creciente => RSI alto
    assert r > 90, f"RSI esperado >90 en serie creciente, fue {r}"

    df = pd.DataFrame({
        "high":  [10, 11, 12, 13, 14],
        "low":   [9, 10, 11, 12, 13],
        "close": [9.5, 10.5, 11.5, 12.5, 13.5],
    })
    a = atr(df, 3).iloc[-1]
    assert a > 0
    print("OK indicadores basicos")


def test_no_signal_in_random_uptrend():
    df = make_uptrend_df(300)
    sig = evaluate_last_closed(df, STRATEGY)
    assert sig is not None, "Debe poder evaluar la senal"
    # En tendencia alcista limpia rara vez se dispara la entrada.
    assert sig.long_entry is False, "No deberia haber senal en tendencia ruidosa sin pullback"
    print(f"OK senal=False en uptrend ruidoso (close={sig.close:.2f}, RSI={sig.rsi:.2f})")


def test_signal_triggers_on_engineered_pullback():
    """Construye una serie que cumple TODAS las condiciones de entrada.

    Usamos una rampa larga para que EMA200 quede muy abajo, y luego un pullback
    moderado pero rapido en las ultimas 7 velas para hundir RSI(7) y close
    debajo de la BB inferior, manteniendo close > EMA200.
    """
    n = 400
    np.random.seed(11)
    base = np.linspace(80, 260, n)  # tendencia muy clara
    noise = np.random.normal(0, 0.5, n)
    close = base + noise
    df = pd.DataFrame({
        "time": (np.arange(n) * 240 * 60).astype(int),
        "open": close - 0.2,
        "high": close + 0.5,
        "low": close - 0.5,
        "close": close,
        "vwap": close,
        "volume": np.full(n, 1000.0),
        "count": 100,
    })
    last_idx = len(df) - 1
    # Pullback suave en las ultimas 7 velas (~ -1.8% por vela => ~-12% acumulado)
    for i in range(7, 0, -1):
        idx = last_idx - i + 1
        prev = df.loc[idx - 1, "close"]
        new_close = prev * 0.982
        df.loc[idx, "open"] = prev
        df.loc[idx, "close"] = new_close
        df.loc[idx, "low"] = new_close - 0.3
        df.loc[idx, "high"] = prev
        df.loc[idx, "volume"] = 1000.0
    # Volumen alto SOLO en la ultima vela (la que evaluamos)
    df.loc[last_idx, "volume"] = 4000.0

    enriched = compute_indicators(df, STRATEGY)
    last = enriched.iloc[-1]
    print(
        f"diag close={last['close']:.2f} ema21={last['ema_fast']:.2f} "
        f"ema200={last['ema_slow']:.2f} bb_low={last['bb_lower']:.2f} "
        f"rsi={last['rsi']:.2f} vol={last['volume']:.0f} vol_ma={last['vol_ma']:.0f}"
    )
    sig = evaluate_last_closed(df, STRATEGY)
    assert sig is not None
    assert sig.long_entry is True, "La senal deberia activarse con pullback fuerte + volumen + sobreventa"
    assert sig.atr > 0
    assert sig.bb_mid > sig.bb_lower
    assert sig.bb_upper > sig.bb_mid
    print(f"OK senal activada: close={sig.close:.2f} BB[{sig.bb_lower:.2f}/{sig.bb_mid:.2f}/{sig.bb_upper:.2f}] RSI={sig.rsi:.2f}")


# ----------------------------------------------------------- gestion pos
class FakeClient:
    """Simula KrakenClient para los tests de gestion."""
    def __init__(self):
        self.orders: List[dict] = []

    def add_order(self, **kwargs):
        self.orders.append(kwargs)
        return {"txid": [f"FAKE-{len(self.orders)}"]}

    def balance(self):
        return {"USDT": 10_000.0}


def make_signal(close, ema_fast, ema_slow=None, atr_v=2.0, bb=None, rsi_v=50, vol=1.0, vol_ma=1.0, long_entry=False):
    from strategy import Signal
    bb = bb or (close - 4, close, close + 4)
    return Signal(
        long_entry=long_entry, close=close, bb_lower=bb[0], bb_mid=bb[1], bb_upper=bb[2],
        ema_fast=ema_fast, ema_slow=ema_slow if ema_slow is not None else ema_fast - 5,
        rsi=rsi_v, atr=atr_v, volume=vol, volume_ma=vol_ma,
    )


def fake_runtime():
    return RuntimeConfig(api_key="", api_secret="", dry_run=True, dry_run_equity=1000.0, log_level="INFO")


def fake_pair_meta():
    return {"_query": "SOLUSDT", "_canonical": "SOLUSDT", "lot_decimals": 4, "ordermin": 0.05}


def test_open_position_sizes_correctly(monkeypatch_save):
    client = FakeClient()
    pos = Position()
    sig = make_signal(close=100.0, ema_fast=110.0, atr_v=2.0, bb=(98, 105, 112), long_entry=True)
    bot.try_open_position(client, "SOLUSDT", fake_pair_meta(), pos, sig, bar_time=10_000, runtime=fake_runtime())

    # equity 1000 * 5% = 50, qty = 50/100 = 0.5 SOL
    assert pos.is_open is True
    assert_close(pos.initial_qty, 0.5, msg="qty inicial 5%")
    assert_close(pos.qty_remaining, 0.5, msg="qty remaining")
    assert_close(pos.entry_price, 100.0, msg="entry")
    assert_close(pos.stop_price, 100.0 - 2.0 * 2.0, msg="SL = entry - ATR*2")
    assert_close(pos.tp1_price, 105.0, msg="TP1 = BB Mid")
    assert_close(pos.tp2_price, 112.0, msg="TP2 = BB Upper")
    assert pos.tp1_done is False
    print(f"OK apertura: qty={pos.initial_qty} SL={pos.stop_price} TP1={pos.tp1_price} TP2={pos.tp2_price}")


def test_tp1_moves_stop_to_breakeven(monkeypatch_save):
    client = FakeClient()
    pos = Position(
        is_open=True, entry_price=100, initial_qty=1.0, qty_remaining=1.0,
        stop_price=96.0, tp1_price=105.0, tp2_price=112.0, tp1_done=False,
    )
    sig = make_signal(close=105.5, ema_fast=104.0, atr_v=2.0, bb=(98, 105, 112))
    bot.manage_open_position(client, "SOLUSDT", fake_pair_meta(), pos, sig, fake_runtime())
    assert pos.tp1_done is True, "TP1 debe marcarse"
    assert_close(pos.stop_price, 100.0, msg="Stop a breakeven")
    assert pos.qty_remaining < 1.0, "Debe reducirse qty"
    assert_close(pos.qty_remaining, 0.5, tol=1e-3, msg="50% restante")
    assert pos.is_open is True
    print(f"OK TP1: stop->BE={pos.stop_price}, qty restante={pos.qty_remaining}")


def test_tp2_closes_remainder(monkeypatch_save):
    client = FakeClient()
    pos = Position(
        is_open=True, entry_price=100, initial_qty=1.0, qty_remaining=0.5,
        stop_price=100.0, tp1_price=105.0, tp2_price=112.0, tp1_done=True,
    )
    sig = make_signal(close=112.5, ema_fast=110.0, atr_v=2.0, bb=(98, 105, 112))
    bot.manage_open_position(client, "SOLUSDT", fake_pair_meta(), pos, sig, fake_runtime())
    assert pos.is_open is False, "TP2 debe cerrar la posicion"
    assert pos.qty_remaining == 0.0
    print("OK TP2 cierra la posicion")


def test_stop_loss_closes_full(monkeypatch_save):
    client = FakeClient()
    pos = Position(
        is_open=True, entry_price=100, initial_qty=1.0, qty_remaining=1.0,
        stop_price=96.0, tp1_price=105.0, tp2_price=112.0, tp1_done=False,
    )
    sig = make_signal(close=95.5, ema_fast=99.0, atr_v=2.0, bb=(94, 100, 106))
    bot.manage_open_position(client, "SOLUSDT", fake_pair_meta(), pos, sig, fake_runtime())
    assert pos.is_open is False, "SL debe cerrar"
    assert pos.qty_remaining == 0.0
    print("OK Stop Loss cierra la posicion")


def test_exit_ema21_after_tp1(monkeypatch_save):
    client = FakeClient()
    pos = Position(
        is_open=True, entry_price=100, initial_qty=1.0, qty_remaining=0.5,
        stop_price=100.0, tp1_price=105.0, tp2_price=112.0, tp1_done=True,
    )
    # close < EMA21 con TP1 hecho => Exit
    sig = make_signal(close=107.0, ema_fast=108.0, atr_v=2.0, bb=(100, 106, 112))
    bot.manage_open_position(client, "SOLUSDT", fake_pair_meta(), pos, sig, fake_runtime())
    assert pos.is_open is False, "Exit EMA21 debe cerrar"
    assert pos.qty_remaining == 0.0
    print("OK Exit EMA21 (post TP1) cierra el restante")


def test_exit_ema21_does_not_trigger_before_tp1(monkeypatch_save):
    client = FakeClient()
    pos = Position(
        is_open=True, entry_price=100, initial_qty=1.0, qty_remaining=1.0,
        stop_price=96.0, tp1_price=105.0, tp2_price=112.0, tp1_done=False,
    )
    sig = make_signal(close=99.0, ema_fast=101.0, atr_v=2.0, bb=(98, 105, 112))
    bot.manage_open_position(client, "SOLUSDT", fake_pair_meta(), pos, sig, fake_runtime())
    assert pos.is_open is True, "Sin TP1 no se aplica salida por EMA21"
    print("OK Exit EMA21 NO se aplica antes de TP1")


def test_no_double_entry_same_bar(monkeypatch_save):
    client = FakeClient()
    pos = Position()
    sig = make_signal(close=100.0, ema_fast=110.0, atr_v=2.0, bb=(98, 105, 112), long_entry=True)
    bot.try_open_position(client, "SOLUSDT", fake_pair_meta(), pos, sig, bar_time=42, runtime=fake_runtime())
    assert pos.is_open is True
    qty1 = pos.initial_qty

    # Cerrar manualmente y reintentar entrada en MISMA vela => debe ignorarse
    pos.is_open = False
    pos.qty_remaining = 0.0
    bot.try_open_position(client, "SOLUSDT", fake_pair_meta(), pos, sig, bar_time=42, runtime=fake_runtime())
    assert pos.is_open is False, "No debe reabrir en la misma vela"
    print(f"OK anti-doble-entry en mismo bar (qty original {qty1})")


# -------------------------------------------------------------- runner
def run_all():
    # Patch save_position para no escribir disco durante los tests
    import position as position_mod
    original_save = position_mod.save_position
    position_mod.save_position = lambda pos, path=None: None
    bot.save_position = position_mod.save_position
    try:
        sentinel = object()
        test_indicators_basic()
        test_no_signal_in_random_uptrend()
        test_signal_triggers_on_engineered_pullback()
        test_open_position_sizes_correctly(sentinel)
        test_tp1_moves_stop_to_breakeven(sentinel)
        test_tp2_closes_remainder(sentinel)
        test_stop_loss_closes_full(sentinel)
        test_exit_ema21_after_tp1(sentinel)
        test_exit_ema21_does_not_trigger_before_tp1(sentinel)
        test_no_double_entry_same_bar(sentinel)
    finally:
        position_mod.save_position = original_save
    print("\n*** TODOS LOS TESTS PASARON ***")


if __name__ == "__main__":
    run_all()
