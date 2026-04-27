# Kraken Bot SOLUSDT — Estrategia v2

Bot autónomo para operar **SOLUSDT** en **Kraken** aplicando una estrategia de
**reversión a la media en tendencia alcista** con Bollinger Bands + RSI + EMA + ATR.

## Lógica

Reversión a la media en tendencia alcista, usando Bollinger Bands como zona de
entrada, RSI como confirmación de sobreventa y EMA como filtro de tendencia.

| Parámetro                | Valor         |
| ------------------------ | ------------- |
| Temporalidad             | 4H            |
| BB Length / Mult         | 20 / 2.0      |
| RSI Length / Level       | 7 / < 30      |
| EMA Rápida / Lenta       | 21 / 200      |
| ATR Length / Mult (Stop) | 14 / 2.0      |
| Volume MA                | 20            |
| Tamaño de posición       | 5% del equity |

### Entrada Long
- `close > EMA200` **AND** `EMA21 > EMA200` (tendencia alcista)
- `close <= BB Lower` (precio en banda inferior)
- `RSI(7) < 30` (sobreventa)
- `volume > SMA(volume, 20)` (volumen sobre el promedio)

### Salidas
- **Stop Loss**: `entry − ATR × 2.0`
- **TP1 (50%)**: BB Mid → mueve el stop a breakeven
- **TP2 (resto)**: BB Upper
- **Exit EMA21**: si TP1 ya se activó y `close < EMA21` → cierra todo

## Estructura

```
.
├── bot.py              # Bucle principal + gestión de posición
├── strategy.py         # Indicadores y evaluación de señales
├── kraken_client.py    # Cliente REST (público + privado) de Kraken
├── position.py         # Estado de la posición + persistencia
├── config.py           # Parámetros de la estrategia y runtime
├── requirements.txt
├── .env.example
└── state.json          # (autogenerado) estado persistente
```

## Instalación

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Edita .env con tus claves API de Kraken
```

Permisos mínimos requeridos en la API key de Kraken:
- Query Funds
- Query Open / Closed Orders & Trades
- Create & Modify Orders
- Cancel / Close Orders

## Ejecución

**Dry run** (no envía órdenes, sólo loggea):
```bash
DRY_RUN=true python bot.py
```

**Live** (real money):
```bash
DRY_RUN=false python bot.py
```

**Una sola pasada** (debug / cron):
```bash
python bot.py --once
```

Variables de entorno relevantes (ver `.env.example`):

| Variable           | Descripción                                                |
| ------------------ | ---------------------------------------------------------- |
| `KRAKEN_API_KEY`   | API key de Kraken                                          |
| `KRAKEN_API_SECRET`| API secret (base64)                                        |
| `DRY_RUN`          | `true`/`false`. En `true` no envía órdenes                 |
| `DRY_RUN_EQUITY`   | Equity simulado en dry-run o fallback si falla `Balance`   |
| `LOG_LEVEL`        | `INFO` por defecto                                         |

## Operativa

- El bot evalúa siempre la **última vela cerrada** del marco 4H, no la vela en
  formación.
- En cada ciclo (`poll_seconds = 60` s):
  1. Descarga OHLC, calcula indicadores y obtiene la señal.
  2. Si hay posición abierta: gestiona SL → TP2 → TP1 → Exit EMA21.
  3. Si no hay posición y la señal de entrada está activa: abre LONG market
     con tamaño = 5% del equity.
- Tras TP1 el SL se mueve a **breakeven** automáticamente.
- El estado se persiste en `state.json`, así si reinicias el proceso reanuda
  la posición abierta.
- Las órdenes de cierre se envían con `reduce_only=True` para no abrir cortos
  por error.

## Tests offline

Hay una batería de tests que valida indicadores y la máquina de estados de la
posición sin necesidad de conexión a Kraken:

```bash
python tests/test_strategy.py
```

Cubre: cálculo de RSI/BB/ATR/EMA, detección de señal en pullback, apertura con
sizing del 5%, TP1 → stop a breakeven, TP2, Stop Loss, salida por EMA21
(condicionada a TP1) y prevención de doble entrada en la misma vela.

## Avisos

- Esto es código educativo / experimental. Trading conlleva riesgo de
  pérdida total. Audita y valida antes de poner dinero real.
- Empieza siempre con `DRY_RUN=true` y observa al menos varios ciclos 4H
  antes de pasar a real.
- El bot opera **un sólo símbolo (SOLUSDT)** y mantiene como máximo
  **una posición long simultánea**.
