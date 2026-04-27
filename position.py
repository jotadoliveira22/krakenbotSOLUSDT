"""Estado de la posicion + persistencia en disco."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from typing import Optional


STATE_FILE = os.getenv("STATE_FILE", "state.json")


@dataclass
class Position:
    is_open: bool = False
    entry_price: float = 0.0
    initial_qty: float = 0.0      # tamano original en SOL
    qty_remaining: float = 0.0    # tamano restante despues de TP1
    stop_price: float = 0.0       # SL actual (movido a BE tras TP1)
    tp1_price: float = 0.0        # BB Mid en el momento de la entrada
    tp2_price: float = 0.0        # BB Upper en el momento de la entrada
    tp1_done: bool = False
    opened_at: float = 0.0        # epoch seconds
    entry_bar_time: int = 0       # timestamp de la vela de entrada
    last_signal_bar: int = 0      # ultimo bar evaluado (anti-doble-trade)
    notes: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def load_position(path: str = STATE_FILE) -> Position:
    if not os.path.exists(path):
        return Position()
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return Position(**data)
    except (json.JSONDecodeError, TypeError):
        return Position()


def save_position(pos: Position, path: str = STATE_FILE) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(pos.to_dict(), fh, indent=2)
    os.replace(tmp, path)
