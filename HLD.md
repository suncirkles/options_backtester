# High-Level Design (HLD)
## India Options Strategy Backtester

**Version:** 1.0
**Date:** March 2026

---

## 1. System Architecture Overview

```
┌─────────────────────────────────────────────────────────────────────┐
│                        PRESENTATION LAYER                           │
│                      app/main.py  (Streamlit)                       │
│   ┌──────────────────────┐    ┌──────────────────────────────────┐  │
│   │  Tab 1: Data Mgmt    │    │  Tab 2: Backtesting              │  │
│   │  - Provider select   │    │  - Date range                    │  │
│   │  - Symbol select     │    │  - Strategy params               │  │
│   │  - Availability UI   │    │  - Metrics / Charts              │  │
│   │  - Fetch / Reset     │    │  - Decision Log / Trade Log      │  │
│   └──────────┬───────────┘    └──────────────┬───────────────────┘  │
└──────────────┼─────────────────────────────────┼────────────────────┘
               │                                 │
               ▼                                 ▼
┌──────────────────────────┐    ┌────────────────────────────────────┐
│       DATA LAYER         │    │         ENGINE LAYER               │
│                          │    │                                    │
│  BaseDataLoader (ABC)    │    │  BacktestEngine                   │
│  ┌──────────────────┐    │    │  ┌─────────────────────────────┐  │
│  │ DummyDataLoader  │    │    │  │  run() bar-by-bar loop       │  │
│  │  dummy_data.db   │    │    │  │  execute_order()             │  │
│  └──────────────────┘    │    │  │  close_position()            │  │
│  ┌──────────────────┐    │◄───┤  │  _update_open_positions()    │  │
│  │ZerodhaDataLoader │    │    │  │  _check_sl_target()          │  │
│  │  zerodha_data.db │    │    │  └─────────────┬───────────────┘  │
│  │  Kite Connect API│    │    │                │                   │
│  └──────────────────┘    │    │  ┌─────────────▼───────────────┐  │
│                          │    │  │   STRATEGY LAYER             │  │
│  InstrumentMaster        │    │  │   BaseStrategy (ABC)         │  │
│  - Lot sizes (history)   │◄───┤  │   ShortStraddle920           │  │
│  - Expiry calendars      │    │  │   IronCondorPositional       │  │
│  - Trading holidays      │    │  └─────────────────────────────┘  │
└──────────────────────────┘    │                                    │
                                │  EXECUTION MODEL                   │
                                │  TransactionCostCalculator         │
                                │  SlippageModel                     │
                                │  MarginCalculator                  │
                                │  GreeksCalculator                  │
                                └────────────────────────────────────┘
```

---

## 2. Module Descriptions

### 2.1 Presentation Layer — `app/main.py`

**Responsibility:** Streamlit web application. Owns all user interaction, session state, and results display. Stateless — all persistent state is delegated to DataLoader (SQLite) or `st.session_state`.

**Key Flows:**

| User Action | Code Path |
|---|---|
| Select provider / symbol / dates | Constructs DataLoader, calls `get_availability_info()`, stores in session_state |
| Click "Generate / Fetch" | Calls `loader.generate_data(sym)` per symbol; shows progress and stats |
| Click "Reset" | Calls `loader.reset_data(sym)` per symbol; clears session_state |
| Click "Run Backtest" | Constructs `BacktestEngine`, calls `engine.run()`, calls `engine.get_results()`, stores in session_state |
| View Results tab | Reads from `st.session_state.all_results` |

**Credential Loading:**
```python
_load_env_file(path) → dict
# Reads KEY="value" pairs from .env or .env.example
# Strips surrounding quotes; skips comments and blank lines
# Used to pre-populate Zerodha credential inputs
```

**Session State Keys:**

| Key | Type | Purpose |
|---|---|---|
| `data_loader` | BaseDataLoader | Active loader instance |
| `data_loaded` | bool | True when data exists for selected range |
| `data_provider` | str | "Dummy Generator" or "Zerodha Kite Connect" |
| `avail_info` | dict | Last availability check result |
| `last_availability_check` | tuple | Cache key for availability debounce |
| `all_results` | dict | {symbol: results_dict} from latest backtest |

---

### 2.2 Data Layer

#### 2.2.1 Abstract Base — `data/loader.py`

**Class:** `BaseDataLoader` (ABC)

Defines the contract all data providers must implement. The engine and UI depend only on this interface — concrete providers are swappable.

```
BaseDataLoader
│
├── load_data(start, end, symbol) → DataFrame          # Full data slice (rarely used)
├── get_trading_timestamps(start, end, symbol) → [datetime]  # Timestamps for loop
├── prepare_for_backtest(start, end, symbol) → None    # Pre-warm caches
├── get_option_chain(timestamp, symbol) → DataFrame    # Per-bar chain snapshot
├── get_spot_price(timestamp, symbol) → float          # Per-bar spot price
├── get_option_premium(timestamp, symbol, strike,      # Per-leg O(1) lookup
│                      itype, expiry) → float
├── get_availability_info(start, end, symbol) → dict   # Data coverage report
└── reset_data(symbol) → None                          # Purge persisted data
```

**Option Chain DataFrame columns:**
`timestamp, symbol, instrument_type, expiry, strike, open, high, low, close, volume`

**Availability Info dict:**
```python
{
    "status":        "Full" | "Partial" | "Missing" | "No Trading Days",
    "percent":       float,           # 0-100
    "missing_count": int,
    "total_count":   int,
    "missing_days":  [{"date": "YYYY-MM-DD", "reason": str}],
    "available_days": ["YYYY-MM-DD", ...]
}
```

---

#### 2.2.2 Synthetic Provider — `data/dummy_gen.py`

**Class:** `DummyDataLoader(BaseDataLoader)`

**Purpose:** Generates and caches synthetic 1-minute options data. Used for strategy development when real data is unavailable or for quick parameter exploration.

**Storage:** `data/dummy_data.db` (SQLite)

**Schema:**
```sql
spot_data    (timestamp, symbol, instrument_type, close)
options_data (timestamp, symbol, instrument_type, expiry, strike,
              open, high, low, close, volume)
generated_days (symbol, date)  PRIMARY KEY (symbol, date)
```

**Data Generation Algorithm:**

*Spot (per day):*
```
steps[i] ~ Normal(0, 5)        # 5-point std dev per minute
price[i] = price[i-1] + steps[i]
```

*Options (per timestamp, per expiry, per strike):*
```
dte = (expiry_datetime − timestamp).total_seconds / 86400

call_intrinsic = max(0, spot − strike)
put_intrinsic  = max(0, strike − spot)
time_value     = 200 × (1 − |spot − strike| / (10 × step)) × √(dte + 0.1)
                 [clamped to minimum 10]

call_close = call_intrinsic + time_value
put_close  = put_intrinsic  + time_value
```

*Strike range:* ATM ± 30 strikes (step = 100 for BANKNIFTY/SENSEX/BANKEX; 50 for others)
→ 61 strikes × 2 types × 2 expiries = 244 option rows per minute

**Chunking:** Data is generated in monthly chunks. Each chunk checks `generated_days` and skips already-generated dates.

**Performance Caching (`prepare_for_backtest`):**
Opens a persistent SQLite connection; caches the current day's full data in:
- `_current_spot_cache`: `{ts_str: close_float}`
- `_current_premium_cache`: `{ts_str: {(strike, itype, expiry_str): close_float}}`
- `_current_raw_rows`: `{ts_str: [row_dict, ...]}`
- `_current_df_cache`: `{ts_str: DataFrame}` (lazy, built on first request)

Day cache is invalidated when `current_time.date()` changes.

**Base Prices (Random Walk Starting Points):**

| Symbol | Starting Price |
|---|---|
| BANKNIFTY | 45,000 |
| NIFTY | 22,000 |
| FINNIFTY | 21,000 |
| MIDCPNIFTY | 10,500 |
| SENSEX | 73,000 |
| BANKEX | 51,000 |

---

#### 2.2.3 Real-Data Provider — `data/zerodha_loader.py`

**Class:** `ZerodhaDataLoader(BaseDataLoader)`

**Purpose:** Fetches real historical minute data from Zerodha Kite Connect API. Handles rate limits, 60-day API windows, incremental fetch logic, and instrument token discovery.

**Storage:** `data/zerodha_data.db` (SQLite) + `data/instruments_nfo.csv` (daily cache)

**Additional Table:**
```sql
fetched_tokens (instrument_token INTEGER, date DATE)  PRIMARY KEY (instrument_token, date)
```

**Rate Limits:**
- 3 requests/second → 0.34 s sleep between calls
- 60-day maximum window per `historical_data()` call → chunked loop

**Index Tokens (Zerodha NSE/BSE IDs):**

| Symbol | Token |
|---|---|
| NIFTY | 256265 |
| BANKNIFTY | 260105 |
| FINNIFTY | 257801 |
| MIDCPNIFTY | 288009 |
| SENSEX | 265 |
| BANKEX | 274441 |

**Data Fetch Sequence (`generate_data`):**

```
1. Test API connection (one spot candle) → fail fast if token invalid
2. Fetch spot/index data (_fetch_spot_data)
   - Skip if already cached (within ±5 day tolerance)
3. Download NFO instrument master (once per day → instruments_nfo.csv)
4. Build strike index (_build_strike_index)
   - ATM from last DB spot price (fallback: base_prices dict)
   - Filter: name=symbol, type IN ('CE','PE'),
             strike IN [ATM ± STRIKES_RANGE × step]
             expiry IN next MAX_EXPIRIES future expiries
   - Result: {(symbol, expiry_str, strike, type) → instrument_token}
5. For each token in strike index:
   - Skip if fetched_tokens has entries covering the date range
   - Call _fetch_historical(token, start, end, "minute")
   - Insert rows into options_data; mark fetched_tokens
6. Mark generated_days (UNION of spot_data + options_data dates)
```

**`_fetch_historical` Return:** `(candles: List[dict], error: str | None)`
- On rate-limit (429): exponential back-off, retry
- On auth error (TokenException, Unauthorized, 403): returns empty list + error string
- On no-data: returns empty list + error string

**Incremental Safety:**
- Spot: compares `substr(timestamp,1,10)` date strings (avoids lexicographic edge cases)
- Options: counts `fetched_tokens` entries; skips if count ≥ trading days in range

**Strike Index Fallback Chain:**
1. Last close from `spot_data` in DB
2. `base_prices` dict (current approximate market levels)

---

#### 2.2.4 Instrument Master — `data/instrument.py`

**Class:** `InstrumentMaster`

**Purpose:** Central registry for historical instrument metadata. All lot sizes, expiry day mappings, and trading holidays are defined here. The engine and strategies consult this for accurate lot sizing and expiry identification.

**Lot Size History (effective date → lot size):**

| Symbol | Date Range | Lot Size |
|---|---|---|
| NIFTY | Until Jul 2021 | 75 |
| NIFTY | Jul 2021 – Apr 2024 | 50 |
| NIFTY | Apr 2024+ | 25 |
| BANKNIFTY | Until Jul 2023 | 25 |
| BANKNIFTY | Jul 2023+ | 15 |
| FINNIFTY | All | 40 |
| MIDCPNIFTY | All | 75 |
| SENSEX | All | 10 |
| BANKEX | All | 15 |

**Expiry Day Calendar:**

| Symbol | Rule |
|---|---|
| NIFTY | Thursday weekly |
| BANKNIFTY | Thursday until Sep 2023; Wednesday thereafter; weekly abolished late 2024 |
| FINNIFTY | Tuesday weekly |
| MIDCPNIFTY | Monday weekly |
| SENSEX | Friday weekly |
| BANKEX | Monday weekly |

**Key Methods:**

```python
get_lot_size(symbol: str, date: datetime) → int
# Returns the lot size applicable on the given date using the history table

get_regular_expiry_day(symbol: str, date: datetime) → int
# Returns weekday integer (0=Mon … 6=Sun) for regular expiry

is_holiday(date: datetime) → bool
# True if date is a weekend OR in the registered NSE/BSE holiday list

is_monthly_expiry(symbol: str, date: datetime) → bool
# True if date is the last occurrence of the regular expiry weekday in that month
```

---

### 2.3 Engine Layer

#### 2.3.1 Core Engine — `engine/backtest.py`

**Class:** `BacktestEngine`

**Responsibility:** Drives the bar-by-bar simulation. Owns the positions list, capital, trade log, equity curve, and strategy log. Acts as the broker — strategies call `execute_order()` and `close_position()` through it.

**Constructor Parameters:**

| Parameter | Type | Default | Purpose |
|---|---|---|---|
| `data_loader` | BaseDataLoader | required | Data provider |
| `strategy_class` | Type[BaseStrategy] | required | Strategy class (not instance) |
| `strategy_params` | dict | required | Strategy constructor kwargs |
| `start_date` | datetime | required | Backtest start |
| `end_date` | datetime | required | Backtest end |
| `initial_capital` | float | 1,000,000 | Starting cash |
| `transaction_costs` | bool | True | Enable cost calculator |
| `slippage_model` | SlippageModel | zero model | Slippage instance |

**Execution Loop (`run`):**
```
timestamps ← data_loader.get_trading_timestamps(start, end, symbol)
data_loader.prepare_for_backtest(...)
for each ts in timestamps:
    current_time ← ts
    current_spot_price ← get_spot_price(ts)
    _update_open_positions()        # refresh MTM for all open legs
    _check_sl_target()              # auto-close if SL or target hit
    chain ← get_option_chain(ts)    # snapshot of full chain
    strategy.on_bar(ts, spot, chain)# strategy entry/exit logic
    if last bar of day:             # ts.hour==15 and ts.minute>=29
        _record_equity()            # EOD snapshot
_force_close_all()                  # close anything still open
```

**Order Execution (`execute_order`):**
```
lot_size ← instrument_master.get_lot_size(symbol, current_time)
qty ← lots × lot_size
final_price ← slippage.apply(action, price)
costs ← cost_calculator.calculate_trade_cost(action, final_price, qty)
position ← Position(symbol, itype, strike, expiry, action, qty,
                    final_price, current_time, costs, sl_price, target_price)
positions.append(position)
return position
```

**Position Close (`close_position`):**
```
exit_action ← SELL if position.action==BUY else BUY
final_exit ← slippage.apply(exit_action, exit_price)
exit_costs ← cost_calculator.calculate_trade_cost(exit_action, final_exit, qty)
position.close_position(final_exit, current_time, exit_costs)
current_capital += position.realized_pnl
trade_log.append({...})
```

**EOD Equity Snapshot (`_record_equity`):**
```
open_mtm ← sum(p.mtm for open positions)
margin ← margin_calc.estimate_strategy_margin(open_positions)
equity_curve.append({
    date, capital, floating_mtm, total_equity=capital+mtm,
    margin_utilized, spot_price
})
```

**Metrics (`get_results`):**

| Metric | Formula |
|---|---|
| Total Return | (final_equity − initial) / initial |
| CAGR | (final / initial)^(365 / days) − 1 |
| Max Drawdown | min((equity − cummax) / cummax) |
| Sharpe Ratio | (mean_daily_return / std_daily_return) × √252 |
| Win Rate | count(pnl > 0) / total_trades |
| Expectancy | win_rate × avg_win − loss_rate × avg_loss |

---

#### 2.3.2 Position — `engine/position.py`

**Class:** `Position` (dataclass)

Represents one traded leg. Tracks entry/exit prices, MTM, costs, SL/target, and open status.

**MTM Calculation:**
```python
# BUY leg profits when price rises
mtm = (current_price − entry_price) × qty        # BUY
mtm = (entry_price − current_price) × qty        # SELL
```

**SL/Target Check:**
```python
# SELL leg: SL triggers if price rises above sl_price (bought back higher)
# BUY leg:  SL triggers if price falls below sl_price
# Symmetrically for target_price
```

**Realised PnL:**
```
realized_pnl = final_mtm − entry_costs − exit_costs
```

---

#### 2.3.3 Transaction Costs — `engine/costs.py`

**Class:** `TransactionCostCalculator`

Implements the NSE/BSE options cost structure:

```
turnover = price × qty

brokerage    = ₹20 (flat per order)
exchange     = turnover × 0.0005   (0.05%)
sebi         = turnover × 0.000001 (₹10 per crore)
gst          = (brokerage + exchange + sebi) × 0.18
stt          = turnover × 0.000625 (SELL side only)
stamp_duty   = turnover × 0.00003  (BUY side only)

total = brokerage + exchange + sebi + gst + stt + stamp_duty
```

---

#### 2.3.4 Slippage — `engine/slippage.py`

**Class:** `SlippageModel`

| Mode | BUY Fill | SELL Fill |
|---|---|---|
| `zero` | mark price | mark price |
| `fixed_points` | mark + value | max(0.05, mark − value) |
| `percentage` | mark × (1 + value) | max(0.05, mark × (1 − value)) |

Applied independently on entry and exit.

---

#### 2.3.5 Margin Calculator — `engine/margin.py`

**Class:** `MarginCalculator`

Estimates SPAN-like margin for display and risk reporting (does not block order execution).

**Base Naked Short Margins (per lot):**

| Symbol | Margin (₹) |
|---|---|
| NIFTY | 1,00,000 |
| BANKNIFTY | 85,000 |
| FINNIFTY | 70,000 |
| MIDCPNIFTY | 75,000 |
| SENSEX | 60,000 |
| BANKEX | 65,000 |

**Logic:** Hedged short legs (where a long leg of the same type/expiry exists further OTM) receive a 35% benefit (pay 35% of base margin instead of 100%). Long legs use `premium_paid × qty` as margin.

---

#### 2.3.6 Greeks Calculator — `engine/greeks.py`

**Class:** `GreeksCalculator`

Black-Scholes-Merton Greeks implementation. Implemented but not called by current strategies. Available for future delta-based or vega-based strategy development.

```python
calculate_greeks(option_type, S, K, T, sigma) → {
    delta, gamma, theta, vega
}
# S: spot, K: strike, T: years to expiry, sigma: IV (decimal)
# Risk-free rate r = 0.07 (7% Indian default)
```

---

### 2.4 Strategy Layer

#### 2.4.1 Abstract Base — `strategies/base.py`

**Class:** `BaseStrategy` (ABC)

All strategies receive an `engine` reference (for `execute_order`, `close_position`, `log`) and a `symbol`. The engine calls `on_bar()` at every minute timestamp.

```python
on_bar(timestamp: datetime, spot_price: float, option_chain: DataFrame) → None
```

Utility methods available to all strategies:
```python
get_atm_strike(spot_price) → float
# step = 100 for BANKNIFTY/SENSEX/BANKEX, 50 for all others

get_closest_strike(target_price, chain, itype) → float
# Find strike whose premium is closest to target_price
```

---

#### 2.4.2 Short Straddle 9:20 — `strategies/straddle_920.py`

**Class:** `ShortStraddle920(BaseStrategy)`

**State per day:** `traded_today`, `ce_leg`, `pe_leg`

**Logic:**
```
9:15 → reset state
9:20 → if not traded_today:
          atm = get_atm_strike(spot)
          expiry = option_chain['expiry'].min()
          find ATM CE and PE in chain
          if found:
              sell CE @ premium; SL = premium × (1 + sl_pct)
              sell PE @ premium; SL = premium × (1 + sl_pct)
              log entry
          else:
              log "ATM strike not in chain"
        traded_today = True
≥15:15 → close CE and PE if still open; log square-off
```

---

#### 2.4.3 Positional Iron Condor — `strategies/iron_condor.py`

**Class:** `IronCondorPositional(BaseStrategy)`

**State:** `active_legs: list[Position]`

**Logic:**
```
Every bar:
  if active_legs:
    mtm = sum(leg.mtm for leg in active_legs)
    if mtm ≤ max_loss  → square_off_all("Max Loss Hit")
    if mtm ≥ target    → square_off_all("Target Profit Hit")
    if expiry_day and ≥15:15 → square_off_all("Expiry Day Square-Off")

  if no active_legs and time == 9:20:
    expiry = select_expiry(expiry_type, entry_dte, chain)
    if no expiry → log and return
    short_ce = ATM + short_distance
    long_ce  = short_ce + hedge_distance
    short_pe = ATM − short_distance
    long_pe  = short_pe − hedge_distance
    fetch all 4 premiums from chain
    if any missing → log chain range and return
    buy long_pe, buy long_ce, sell short_pe, sell short_ce
    active_legs = [4 positions]
    log entry
```

**Expiry Selection (`expiry_type`):**

| Value | Behaviour |
|---|---|
| `WEEKLY` | First expiry with DTE ≥ entry_dte |
| `NEXT_WEEKLY` | Second expiry with DTE ≥ entry_dte |
| `MONTHLY` | First monthly expiry (last regular weekday of month) with DTE ≥ entry_dte |

---

## 3. Data Flow Diagrams

### 3.1 Data Fetch Flow

```
User Input (provider, symbol, dates)
        │
        ▼
DataLoader.__init__()
   DummyDataLoader → opens dummy_data.db
   ZerodhaDataLoader → opens zerodha_data.db, reads .env credentials
        │
        ▼
get_availability_info(start, end, symbol)
   → query generated_days table
   → compare to business day calendar (minus holidays)
   → return {status, percent, missing_days, available_days}
        │
        ▼
UI displays status badge + missing days expander
        │
User clicks "Generate / Fetch"
        │
        ├─ DummyDataLoader.generate_data(symbol)
        │    → monthly chunks → per-day random walk
        │    → INSERT spot_data
        │    → INSERT options_data (61 strikes × 2 types × 2 expiries)
        │    → INSERT generated_days
        │
        └─ ZerodhaDataLoader.generate_data(symbol)
             → test API connection (1 candle spot request)
             → _fetch_spot_data() → INSERT spot_data
             → _download_instruments() → save instruments_nfo.csv
             → _build_strike_index() → {(sym,exp,strike,type) → token}
             → for each token:
                 _fetch_historical(token, start, end) → INSERT options_data
                 → INSERT fetched_tokens
             → _mark_generated_days()
```

### 3.2 Backtest Execution Flow

```
User input (dates, strategy, params, capital, costs, slippage)
        │
        ▼
BacktestEngine.__init__()
   strategy = StrategyClass(engine, **params)
   cost_calc = TransactionCostCalculator()
   slippage = SlippageModel(type, value)
   margin_calc = MarginCalculator()
        │
        ▼
engine.run()
   timestamps = loader.get_trading_timestamps(start, end, symbol)
   loader.prepare_for_backtest()  ← opens persistent connection, warms caches
        │
   ┌────▼──────────────────────────────────────────────────┐
   │  for ts in timestamps:  (≈ 375 bars per day)          │
   │                                                        │
   │  spot = loader.get_spot_price(ts, symbol)             │
   │                                                        │
   │  _update_open_positions()                             │
   │    for each open position:                            │
   │      price = loader.get_option_premium(ts, ...)       │
   │      position.update_mtm(price)                       │
   │                                                        │
   │  _check_sl_target()                                   │
   │    for each open position:                            │
   │      hit = position.check_sl_target()                 │
   │      if hit: close_position(position, sl/target_price)│
   │                                                        │
   │  chain = loader.get_option_chain(ts, symbol)          │
   │                                                        │
   │  strategy.on_bar(ts, spot, chain)                     │
   │    → execute_order() or close_position() as needed    │
   │                                                        │
   │  if last bar of day: _record_equity()                 │
   └────────────────────────────────────────────────────────┘
        │
   _force_close_all()
        │
        ▼
get_results() → metrics, trades_df, equity_df, strategy_log
        │
        ▼
UI renders: metrics grid, equity+drawdown chart,
            strategy decision log expander, trade log table
```

### 3.3 Order Execution Flow

```
strategy.on_bar() decides to enter
        │
        ▼
engine.execute_order(symbol, itype, action, strike, expiry,
                     price, lots, sl_price, target_price)
        │
        ├─ lot_size = instrument_master.get_lot_size(symbol, ts)
        ├─ qty = lots × lot_size
        ├─ final_price = slippage.apply(action, price)
        ├─ costs = cost_calc.calculate_trade_cost(action, final_price, qty)
        ├─ position = Position(all fields)
        ├─ positions.append(position)
        └─ return position                 ← strategy stores reference

[minutes / days later]

engine.close_position(position, exit_price, reason)
        │
        ├─ exit_action = SELL if BUY else BUY
        ├─ final_exit = slippage.apply(exit_action, exit_price)
        ├─ exit_costs = cost_calc.calculate_trade_cost(...)
        ├─ position.close_position(final_exit, ts, exit_costs)
        │     → realized_pnl = exit_mtm − entry_costs − exit_costs
        ├─ current_capital += position.realized_pnl
        └─ trade_log.append({full trade record})
```

---

## 4. Database Schema

Both `dummy_data.db` and `zerodha_data.db` share the same core schema:

```sql
-- Spot/index prices (1 row per minute per symbol)
CREATE TABLE spot_data (
    timestamp      TIMESTAMP,     -- 'YYYY-MM-DD HH:MM:SS'
    symbol         TEXT,          -- 'BANKNIFTY', 'NIFTY', etc.
    instrument_type TEXT,         -- Always 'SPOT'
    close          REAL           -- Index close price
);
CREATE INDEX idx_spot_ts_sym ON spot_data (timestamp, symbol);

-- Options OHLCV (1 row per minute per contract)
CREATE TABLE options_data (
    timestamp      TIMESTAMP,
    symbol         TEXT,
    instrument_type TEXT,         -- 'CE' or 'PE'
    expiry         TIMESTAMP,     -- Expiry datetime
    strike         REAL,
    open           REAL,
    high           REAL,
    low            REAL,
    close          REAL,          -- Premium (mark price)
    volume         INTEGER
);
CREATE INDEX idx_opt_ts_sym ON options_data (timestamp, symbol);

-- Tracks which trading days have been fully generated/fetched
CREATE TABLE generated_days (
    symbol TEXT,
    date   DATE,
    PRIMARY KEY (symbol, date)
);

-- Zerodha only: tracks per-token fetch dates for incremental updates
CREATE TABLE fetched_tokens (
    instrument_token INTEGER,
    date             DATE,
    PRIMARY KEY (instrument_token, date)
);
```

---

## 5. Key Design Decisions

### 5.1 SQLite Over In-Memory DataFrames
Long date ranges (5+ years) would exceed RAM if loaded entirely. SQLite with day-level caching gives O(1) per-bar lookup with low memory footprint. `prepare_for_backtest()` loads one day at a time into Python dicts.

### 5.2 Abstract DataLoader Interface
All engine and strategy code depends only on `BaseDataLoader`. Switching data source is a one-line change in the UI. New providers (TrueData, Shoonya, flat CSV) can be added without touching the engine.

### 5.3 Strategy as a Callback
`on_bar()` is called by the engine; strategies interact back through `engine.execute_order()` and `engine.close_position()`. This separation ensures strategies cannot corrupt engine state and makes strategies independently testable.

### 5.4 Slippage on Both Sides
Slippage degrades the fill on both entry and exit independently (not just entry). This more accurately models real-world execution drag.

### 5.5 Last-Bar-of-Day Detection (Not Hardcoded Time)
```python
is_last_bar_of_day = (
    ts.hour == 15 and ts.minute >= 29 and
    (next_ts is None or next_ts.date() != ts.date())
)
```
Zerodha ends at 15:29; dummy data ends at 15:30. A hardcoded 15:30 would silently never fire for Zerodha, causing no equity curve records.

### 5.6 Expiry Type Normalisation
```python
self.expiry_type = expiry_type.upper().replace(" ", "_")
```
Handles "Next Weekly" (UI label with space) mapping to the internal enum-style string "NEXT_WEEKLY".

---

## 6. Dependencies

| Package | Version | Role |
|---|---|---|
| `streamlit` | ≥1.30 | Web UI framework |
| `pandas` | ≥2.0 | DataFrames, date arithmetic |
| `numpy` | ≥1.24 | Vectorised option pricing, random walk |
| `plotly` | ≥5.18 | Interactive charts |
| `scipy` | ≥1.10 | Black-Scholes (norm.cdf, norm.pdf) |
| `kiteconnect` | ≥5.0 | Zerodha API client |
| `psutil` | ≥5.9 | CPU/RAM monitoring during bulk generation |
| `pytz` | ≥2023 | Timezone handling |

---

## 7. File Map

```
options_backtester/
├── app/
│   └── main.py                    Streamlit UI (data management + backtest)
├── engine/
│   ├── backtest.py                Bar-by-bar execution engine + metrics
│   ├── position.py                Single leg dataclass (MTM, PnL, SL/Target)
│   ├── costs.py                   NSE transaction cost calculator
│   ├── slippage.py                Slippage model (zero / fixed / percentage)
│   ├── margin.py                  Margin requirement estimator
│   └── greeks.py                  Black-Scholes Greeks (Delta/Gamma/Theta/Vega)
├── data/
│   ├── loader.py                  BaseDataLoader abstract interface
│   ├── dummy_gen.py               Synthetic data generator (SQLite-backed)
│   ├── zerodha_loader.py          Zerodha Kite Connect API wrapper
│   ├── instrument.py              Lot sizes, expiry calendars, holiday list
│   ├── dummy_data.db              SQLite: synthetic OHLCV data
│   ├── zerodha_data.db            SQLite: real Zerodha data
│   └── instruments_nfo.csv        Daily-cached NFO instrument master
├── strategies/
│   ├── base.py                    BaseStrategy ABC + ATM utilities
│   ├── straddle_920.py            Intraday 9:20 Short Straddle
│   └── iron_condor.py             Positional Iron Condor (multi-day)
├── PRD.md                         Product Requirements Document
├── HLD.md                         High-Level Design (this document)
├── requirements.txt               Python dependency list
├── .env.example                   Zerodha credential template
└── test_zerodha_loader.py         Integration test for Zerodha loader
```
