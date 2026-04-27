"""Parametros de la Estrategia v2 SOLUSDT."""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class StrategyConfig:
    # --- Mercado ---
    pair: str = "SOLUSDT"            # Par usado en la API publica de Kraken
    pair_alt: str = "SOLUSD"         # Fallback si SOLUSDT no esta disponible
    timeframe_minutes: int = 240     # 4H

    # --- Bollinger Bands ---
    bb_length: int = 20
    bb_mult: float = 2.0

    # --- RSI ---
    rsi_length: int = 7
    rsi_oversold: float = 30.0

    # --- EMAs (filtro de tendencia) ---
    ema_fast: int = 21
    ema_slow: int = 200

    # --- ATR (stop loss) ---
    atr_length: int = 14
    atr_mult: float = 2.0

    # --- Volumen ---
    volume_ma: int = 20

    # --- Gestion de capital ---
    position_size_pct: float = 0.05  # 5% del equity por trade
    tp1_fraction: float = 0.5        # 50% en TP1, resto a TP2

    # --- Operativa ---
    poll_seconds: int = 60           # Frecuencia de chequeo del bot
    history_bars: int = 400          # OHLC historicos a descargar


@dataclass(frozen=True)
class RuntimeConfig:
    api_key: str
    api_secret: str
    dry_run: bool
    dry_run_equity: float
    log_level: str

    @classmethod
    def from_env(cls) -> "RuntimeConfig":
        return cls(
            api_key=os.getenv("KRAKEN_API_KEY", "").strip(),
            api_secret=os.getenv("KRAKEN_API_SECRET", "").strip(),
            dry_run=os.getenv("DRY_RUN", "true").strip().lower() != "false",
            dry_run_equity=float(os.getenv("DRY_RUN_EQUITY", "1000") or 1000),
            log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper(),
        )


STRATEGY = StrategyConfig()
