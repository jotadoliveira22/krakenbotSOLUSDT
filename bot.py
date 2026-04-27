"""Bot Kraken SOLUSDT - Estrategia v2 (reversion a la media en tendencia alcista)."""
from __future__ import annotations

import logging
import math
import os
import signal
import sys
import time
from typing import Optional

import pandas as pd
from dotenv import load_dotenv

from config import STRATEGY, RuntimeConfig
from kraken_client import KrakenClient, KrakenError
from position import Position, load_position, save_position
from strategy import Signal, evaluate_last_closed

log = logging.getLogger("krakenbot")


# ------------------------------------------------------------ utilidades
def setup_logging(level: str) -> None:
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def fetch_ohlc_df(client: KrakenClient, pair: str, interval: int, bars: int) -> pd.DataFrame:
    raw = client.ohlc(pair, interval)
    if not raw:
        raise KrakenError("OHLC vacio")
    df = pd.DataFrame(
        raw, columns=["time", "open", "high", "low", "close", "vwap", "volume", "count"]
    )
    for col in ("open", "high", "low", "close", "vwap", "volume"):
        df[col] = df[col].astype(float)
    df["time"] = df["time"].astype(int)
    # La ultima fila puede ser una vela en formacion. La descartamos para evaluar
    # solamente velas cerradas.
    if len(df) > 1:
        df = df.iloc[:-1]
    if bars and len(df) > bars:
        df = df.iloc[-bars:].reset_index(drop=True)
    return df


def get_pair_meta(client: KrakenClient, preferred: str, fallback: str) -> dict:
    """Devuelve la metadata del par + la clave canonica usada por la API."""
    last_err: Optional[Exception] = None
    for candidate in (preferred, fallback):
        try:
            data = client.asset_pairs(candidate)
            for canonical_name, meta in data.items():
                meta = dict(meta)
                meta["_canonical"] = canonical_name
                meta["_query"] = candidate
                return meta
        except Exception as exc:  # pragma: no cover (pasamos al fallback)
            last_err = exc
            log.warning("AssetPairs %s fallo: %s", candidate, exc)
    raise KrakenError(f"No pude obtener metadata del par: {last_err}")


def round_qty(qty: float, lot_decimals: int) -> float:
    factor = 10 ** lot_decimals
    return math.floor(qty * factor) / factor


def get_equity_usdt(client: KrakenClient, runtime: RuntimeConfig) -> float:
    if runtime.dry_run or not runtime.api_key:
        return runtime.dry_run_equity
    try:
        balances = client.balance()
    except KrakenError as exc:
        log.warning("No se pudo leer balance, uso DRY_RUN_EQUITY: %s", exc)
        return runtime.dry_run_equity
    # Kraken usa "USDT" para Tether; algunas cuentas tienen "ZUSD" para USD.
    for key in ("USDT", "ZUSD", "USD"):
        if key in balances:
            return float(balances[key])
    return runtime.dry_run_equity


# ----------------------------------------------------------------- ordenes
def place_order(
    client: KrakenClient,
    pair_query: str,
    side: str,
    qty: float,
    runtime: RuntimeConfig,
    *,
    ordertype: str = "market",
    price: Optional[float] = None,
    label: str = "",
    reduce_only: bool = False,
) -> dict:
    log.info(
        "ORDEN %s %s %s qty=%.6f%s%s",
        label or ordertype.upper(),
        side.upper(),
        pair_query,
        qty,
        f" @ {price}" if price else "",
        " [DRY-RUN]" if runtime.dry_run else "",
    )
    if runtime.dry_run:
        return {"dry_run": True, "side": side, "qty": qty, "price": price}
    return client.add_order(
        pair=pair_query,
        side=side,
        ordertype=ordertype,
        volume=qty,
        price=price,
        reduce_only=reduce_only,
    )


# ----------------------------------------------------------------- ciclo
def manage_open_position(
    client: KrakenClient,
    pair_query: str,
    pair_meta: dict,
    pos: Position,
    sig: Signal,
    runtime: RuntimeConfig,
) -> None:
    """Aplica la logica de salida: SL, TP1, TP2, trailing por EMA21."""
    lot_decimals = int(pair_meta.get("lot_decimals", 4))
    price = sig.close

    # 1) Stop loss
    if price <= pos.stop_price:
        qty = round_qty(pos.qty_remaining, lot_decimals)
        if qty > 0:
            place_order(
                client, pair_query, "sell", qty, runtime,
                label="STOP-LOSS", reduce_only=True,
            )
        log.warning("STOP LOSS ejecutado a %.4f (stop=%.4f)", price, pos.stop_price)
        pos.is_open = False
        pos.qty_remaining = 0.0
        return

    # 2) TP2 (cierre total del restante)
    if pos.tp1_done and price >= pos.tp2_price:
        qty = round_qty(pos.qty_remaining, lot_decimals)
        if qty > 0:
            place_order(
                client, pair_query, "sell", qty, runtime,
                label="TP2", reduce_only=True,
            )
        log.info("TP2 alcanzado a %.4f (objetivo=%.4f)", price, pos.tp2_price)
        pos.is_open = False
        pos.qty_remaining = 0.0
        return

    # 3) TP1: vende fraccion + mueve stop a breakeven
    if not pos.tp1_done and price >= pos.tp1_price:
        sell_qty = round_qty(pos.initial_qty * STRATEGY.tp1_fraction, lot_decimals)
        sell_qty = min(sell_qty, round_qty(pos.qty_remaining, lot_decimals))
        if sell_qty > 0:
            place_order(
                client, pair_query, "sell", sell_qty, runtime,
                label="TP1", reduce_only=True,
            )
            pos.qty_remaining = max(0.0, pos.qty_remaining - sell_qty)
        pos.tp1_done = True
        pos.stop_price = pos.entry_price  # breakeven
        log.info(
            "TP1 alcanzado a %.4f -> stop a breakeven (%.4f), restante=%.6f",
            price, pos.stop_price, pos.qty_remaining,
        )

    # 4) Salida por EMA21 si TP1 ya se ejecuto
    if pos.tp1_done and pos.qty_remaining > 0 and price < sig.ema_fast:
        qty = round_qty(pos.qty_remaining, lot_decimals)
        if qty > 0:
            place_order(
                client, pair_query, "sell", qty, runtime,
                label="EXIT-EMA21", reduce_only=True,
            )
        log.info("Salida EMA21 a %.4f (EMA21=%.4f)", price, sig.ema_fast)
        pos.is_open = False
        pos.qty_remaining = 0.0


def try_open_position(
    client: KrakenClient,
    pair_query: str,
    pair_meta: dict,
    pos: Position,
    sig: Signal,
    bar_time: int,
    runtime: RuntimeConfig,
) -> None:
    if not sig.long_entry:
        return
    if pos.last_signal_bar == bar_time:
        return  # ya procesada esta vela

    equity = get_equity_usdt(client, runtime)
    risk_capital = equity * STRATEGY.position_size_pct
    qty = risk_capital / sig.close
    lot_decimals = int(pair_meta.get("lot_decimals", 4))
    ordermin = float(pair_meta.get("ordermin", 0.0) or 0.0)
    qty = round_qty(qty, lot_decimals)

    if qty <= 0 or (ordermin and qty < ordermin):
        log.warning(
            "Cantidad calculada %.6f por debajo del minimo (%.6f). Omito entrada.",
            qty, ordermin,
        )
        pos.last_signal_bar = bar_time
        return

    place_order(
        client, pair_query, "buy", qty, runtime,
        label="ENTRY", ordertype="market",
    )

    pos.is_open = True
    pos.entry_price = sig.close
    pos.initial_qty = qty
    pos.qty_remaining = qty
    pos.stop_price = sig.close - STRATEGY.atr_mult * sig.atr
    pos.tp1_price = sig.bb_mid
    pos.tp2_price = sig.bb_upper
    pos.tp1_done = False
    pos.opened_at = time.time()
    pos.entry_bar_time = bar_time
    pos.last_signal_bar = bar_time
    pos.notes = (
        f"close={sig.close:.4f} bb_low={sig.bb_lower:.4f} bb_mid={sig.bb_mid:.4f} "
        f"bb_up={sig.bb_upper:.4f} rsi={sig.rsi:.2f} atr={sig.atr:.4f}"
    )
    log.info(
        "ENTRADA LONG @ %.4f qty=%.6f SL=%.4f TP1=%.4f TP2=%.4f (RSI=%.2f, ATR=%.4f)",
        pos.entry_price, qty, pos.stop_price, pos.tp1_price, pos.tp2_price,
        sig.rsi, sig.atr,
    )


def run_once(client: KrakenClient, pair_meta: dict, pos: Position, runtime: RuntimeConfig) -> Position:
    pair_query = pair_meta["_query"]
    df = fetch_ohlc_df(
        client, pair_query, STRATEGY.timeframe_minutes, STRATEGY.history_bars
    )
    if df.empty:
        log.warning("Sin datos OHLC, salto ciclo")
        return pos
    bar_time = int(df.iloc[-1]["time"])
    sig = evaluate_last_closed(df, STRATEGY)
    if sig is None:
        log.info("Indicadores aun sin valores validos (warmup), espero mas datos")
        return pos

    log.info(
        "Bar %s | close=%.4f EMA21=%.4f EMA200=%.4f BB[%.4f/%.4f/%.4f] RSI=%.2f vol=%.2f/%.2f trend=%s entry=%s",
        pd.to_datetime(bar_time, unit="s"),
        sig.close, sig.ema_fast, sig.ema_slow,
        sig.bb_lower, sig.bb_mid, sig.bb_upper,
        sig.rsi, sig.volume, sig.volume_ma,
        "UP" if sig.ema_fast > sig.ema_slow and sig.close > sig.ema_slow else "no",
        sig.long_entry,
    )

    if pos.is_open:
        manage_open_position(client, pair_query, pair_meta, pos, sig, runtime)
    if not pos.is_open:
        try_open_position(client, pair_query, pair_meta, pos, sig, bar_time, runtime)

    save_position(pos)
    return pos


# ------------------------------------------------------------------- main
_STOP = False


def _handle_signal(signum, _frame):  # pragma: no cover
    global _STOP
    log.info("Senal %s recibida, terminando ciclo actual...", signum)
    _STOP = True


def main(loop: bool = True) -> int:
    load_dotenv()
    runtime = RuntimeConfig.from_env()
    setup_logging(runtime.log_level)

    log.info(
        "Iniciando bot SOLUSDT (DRY_RUN=%s, equity_ref=%.2f, tf=%dm, size=%.0f%%)",
        runtime.dry_run, runtime.dry_run_equity, STRATEGY.timeframe_minutes,
        STRATEGY.position_size_pct * 100,
    )

    client = KrakenClient(runtime.api_key, runtime.api_secret)
    pair_meta = get_pair_meta(client, STRATEGY.pair, STRATEGY.pair_alt)
    log.info(
        "Par operativo: %s (canonical=%s, lot_decimals=%s, ordermin=%s)",
        pair_meta["_query"], pair_meta["_canonical"],
        pair_meta.get("lot_decimals"), pair_meta.get("ordermin"),
    )

    pos = load_position()
    if pos.is_open:
        log.info(
            "Reanudo posicion abierta: entry=%.4f qty_rest=%.6f SL=%.4f TP1=%.4f TP2=%.4f tp1_done=%s",
            pos.entry_price, pos.qty_remaining, pos.stop_price,
            pos.tp1_price, pos.tp2_price, pos.tp1_done,
        )

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    while not _STOP:
        try:
            pos = run_once(client, pair_meta, pos, runtime)
        except KrakenError as exc:
            log.error("Error Kraken: %s", exc)
        except Exception as exc:  # pragma: no cover
            log.exception("Error no controlado: %s", exc)
        if not loop:
            break
        # esperar (con respuesta a SIGTERM)
        for _ in range(STRATEGY.poll_seconds):
            if _STOP:
                break
            time.sleep(1)

    log.info("Bot detenido.")
    return 0


if __name__ == "__main__":
    once = "--once" in sys.argv
    sys.exit(main(loop=not once))
