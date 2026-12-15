# StockSense Backend

Python microservices and libraries for StockSense: market data ingestion, strategy management and backtesting.

| Component | Path | Port | Purpose |
|---|---|---|---|
| Market Data Service | `services/market-data-service` | 8001 | Downloads OHLCV candles, validates them, stores them in a Parquet lake and serves them |
| Strategy Service | `services/strategy-service` | 8002 | Indicator catalog, rule validation, immutable strategy versions |
| Backtest Service | `services/backtest-service` | 8003 | Job submission and results API |
| Backtest Worker | `services/backtest-service` (same image) | none | Celery worker that runs the simulations |
| Backtest engine | `libs/engine` | | Event-driven and vectorized simulation, fees, slippage, metrics |
| Strategy DSL | `libs/strategy-dsl` | | Indicators, rule schema, validation, compiler to an engine strategy |
| Common | `libs/common-py` | | JSON logging, correlation IDs, standard error envelope |

## Architecture

```mermaid
flowchart LR
    GW["API gateway"] --> MD["Market Data Service"]
    GW --> ST["Strategy Service"]
    GW --> BT["Backtest Service"]

    EX["Exchange, via CCXT"] --> MD
    MD -- "atomic writes" --> LAKE[("Parquet lake")]
    MD --> PG[("PostgreSQL")]

    ST --> PG
    BT -- "fetch strategy version" --> ST
    BT --> PG
    BT -- "enqueue run ID" --> RD[("Redis broker")]
    RD --> WK["Backtest Worker"]
    WK --> PG
    LAKE -- "read only" --> WK
```

Each service owns its tables and talks to the others over HTTP, never through each other's tables.

### Backtest lifecycle

```mermaid
sequenceDiagram
    participant C as Client
    participant B as Backtest API
    participant S as Strategy Service
    participant P as PostgreSQL
    participant R as Redis
    participant W as Worker

    C->>B: POST /v1/backtests
    B->>S: fetch strategy version
    S-->>B: definition
    B->>P: insert run (QUEUED) with definition snapshot
    B->>R: enqueue run ID
    B-->>C: 202 with run ID
    R->>W: deliver run ID
    W->>P: atomically claim (QUEUED to RUNNING)
    W->>W: read Parquet, simulate, build report
    W->>P: store report (SUCCEEDED or FAILED)
    C->>B: GET /v1/backtests/{id} (polling)
    B->>P: read run
    B-->>C: status and report
```

## System design decisions

**PostgreSQL holds job state, not Celery.** Redis only carries run IDs. Status and results survive a Redis wipe, and the API has one source of truth.

**Runs snapshot their strategy.** Versions are immutable and each run copies the definition it used, so any result can be reproduced whatever happens to the strategy later.

**One DSL library, used twice.** The Strategy Service validates with the same code the worker executes with, so a definition that validates cannot mean something different at run time.

**Look-ahead is prevented by construction, in three layers.**
1. The downloader never stores a candle that is still forming (`ts + tf_ms <= now`).
2. Indicators are streaming objects that receive one closed bar at a time, so they have no access to future data.
3. The engine fills an order at the next bar's open at the earliest. Tests assert that changing future prices leaves earlier indicator values and trades unchanged.

**Failures are recorded, not lost.**

| Failure | Behaviour |
|---|---|
| Redis down at submit | The run is marked `FAILED`, and the client gets a 503 |
| Worker down | Runs stay `QUEUED` and execute when a worker returns |
| Message redelivered | The atomic claim means a run cannot execute twice |
| Worker killed mid-run | The next API read marks the run `FAILED` once it passes the time limit |
| Sync already running | The run ends `FAILED` with an "already running" message |
| Unreadable Parquet file | The run fails rather than silently backtesting across missing data |

**Results are bounded.** Equity curves are thinned to 2,000 points, always keeping both ends and the deepest drawdown. Up to 5,000 trades are stored, and statistics are computed before truncation. Runs are limited to 2,000,000 bars and 30 minutes (configurable).

Market-data-specific decisions are recorded in [`DECISIONS.md`](services/market-data-service/DECISIONS.md).

## Strategy DSL

Definitions are JSON. The full schema is in [`contracts/strategy/definition.v1.json`](contracts/strategy/definition.v1.json).

```json
{
  "side": "long",
  "indicators": [
    {"id": "macd", "type": "MACD", "params": {"fast": 12, "slow": 26, "signal": 9}},
    {"id": "trend", "type": "SMA", "params": {"period": 200}}
  ],
  "entry": {
    "all": [
      {"left": {"indicator": "macd", "output": "macd"}, "op": "crosses_above", "right": {"indicator": "macd", "output": "signal"}},
      {"left": {"price": "close"}, "op": "gt", "right": {"indicator": "trend"}}
    ]
  },
  "exit": {"left": {"indicator": "macd", "output": "macd"}, "op": "crosses_below", "right": {"indicator": "macd", "output": "signal"}},
  "sizing": {"percent_equity": 95},
  "stop_loss_pct": 3,
  "take_profit_pct": 9
}
```

| Element | Options |
|---|---|
| Indicators | `SMA`, `EMA`, `RSI`, `MACD` (`macd`, `signal`, `histogram`), `BBANDS` (`upper`, `middle`, `lower`), `ATR` |
| Operands | `{"price": "open\|high\|low\|close\|volume"}`, `{"indicator": "id", "output": "name"}`, `{"value": 30}` |
| Operators | `gt`, `gte`, `lt`, `lte`, `crosses_above`, `crosses_below` |
| Groups | `{"all": [...]}` and `{"any": [...]}`, nested up to 5 levels |
| Exits | At least one of `exit`, `stop_loss_pct`, `take_profit_pct` |

### Simulation rules

- Signals are evaluated on the closed bar. Market orders fill at the next bar's open, with slippage.
- Position size comes from the signal bar's close, because the next open isn't known yet.
- Stop-loss and take-profit orders start resting on the bar **after** the entry fill, and cancel each other. If both trigger within a bar, the stop wins.
- Shorts use futures accounting, because the engine's spot mode doesn't value a short's liability.

## API

Full OpenAPI specifications are in [`contracts/openapi/`](contracts/openapi/). Each service also serves `/v1/docs`, and every service has `/v1/health`, `/v1/ready` and `/v1/metrics`.

| Method | Path | Service | Purpose |
|---|---|---|---|
| GET | `/v1/symbols` | Market Data | Symbols and coverage |
| GET | `/v1/candles` | Market Data | Columnar candles, up to 5,000 per request |
| GET | `/v1/data-status` | Market Data | Coverage and sync state for one market |
| POST | `/v1/admin/sync` | Market Data | Start a sync (needs `X-API-Key`) |
| GET | `/v1/admin/sync/{id}` | Market Data | Sync run status (needs `X-API-Key`) |
| GET | `/v1/indicators` | Strategy | Indicator catalog |
| POST | `/v1/strategies/validate` | Strategy | Validate a definition without saving |
| POST, GET | `/v1/strategies` | Strategy | Create, list |
| GET, DELETE | `/v1/strategies/{id}` | Strategy | Read latest, archive |
| POST, GET | `/v1/strategies/{id}/versions` | Strategy | Add a version, list versions |
| GET | `/v1/strategies/{id}/versions/{n}` | Strategy | Read one version |
| POST, GET | `/v1/backtests` | Backtest | Submit, list |
| GET | `/v1/backtests/{id}` | Backtest | Status and report |

Errors from the Strategy and Backtest services, and application errors from Market Data, share one shape:

```json
{"error": {"code": "INVALID_INPUT", "message": "...", "details": {"issues": [{"path": "entry.left", "message": "..."}]}}, "correlation_id": "..."}
```

## Development

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
make install    # create .venv and install all services and libraries
make test       # run every test suite
make lint       # ruff
make contracts  # regenerate contracts/ from the code; CI fails if they are stale
```

To run a service against real dependencies, start them from `Stock_Sense-Infra`, stop the container for the service you're working on, then:

```bash
docker compose up -d postgres redis migrate    # in Stock_Sense-Infra

cd services/strategy-service
../../.venv/bin/uvicorn app.main:app --port 8002 --reload

cd services/backtest-service
../../.venv/bin/uvicorn app.main:app --port 8003 --reload
../../.venv/bin/celery -A app.worker worker --loglevel=INFO
```

Each service's settings are in its `app/config.py` and default to `localhost`.

## Known limitations

- **No authentication** on anything but the sync endpoints. This is Phase 6.
- A stop-loss doesn't protect the entry bar itself, and a gap can fill well beyond the stop (a 2% stop lost 3.97% on real data).
- One position per run, in one direction. Multi-asset portfolios aren't supported.
- Positions still open at the end of a run are marked to market in equity but aren't counted in closed-trade statistics.
- Funding and borrow costs aren't modelled, so short and leveraged results are optimistic.
- Backtests run across data gaps without warning. Gaps are reported only on the sync run.
- There is no job cancellation. A run whose Redis message is lost stays `QUEUED`.
- `/v1/metrics` exposes only default process metrics. Business metrics are Phase 10.
- `libs/engine` and the market data service are excluded from Ruff to avoid churn, and mypy isn't adopted yet. See `ruff.toml`.
- The table schema is defined twice, in the SQLAlchemy models and in `Stock_Sense-Infra/migrations`, and has to be kept in step by hand.
- The Market Data Service still allows wildcard CORS. All browser traffic goes through the same-origin gateway, so this should be removed.
- `contracts/events/candle.closed.v1.json` is reserved for Phase 9 and nothing emits it yet.
