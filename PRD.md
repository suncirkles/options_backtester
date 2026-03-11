# Product Requirements Document (PRD)
## India Options Strategy Backtester

**Version:** 1.0
**Date:** March 2026
**Status:** Implemented

---

## 1. Product Overview

### 1.1 Purpose
A web-based backtesting platform for Indian options traders to simulate, analyse, and evaluate options trading strategies on NSE/BSE index instruments using minute-level historical data. The system models realistic execution conditions including transaction costs, slippage, lot sizes, and expiry calendars — all without requiring a live brokerage connection to run a backtest.

### 1.2 Problem Statement
Indian options traders lack accessible tooling to backtest strategies with:
- Accurate NSE/BSE cost structures (STT, exchange charges, GST, stamp duty)
- Correct historical lot sizes (which changed multiple times across indices)
- Minute-level bar-by-bar execution (not end-of-day)
- Multiple data sources (real Zerodha data or synthetic data for development)
- Transparent decision tracing to understand why a strategy did or did not trade

### 1.3 Users
| User Type | Goal |
|---|---|
| Retail options trader | Validate strategy parameters before deploying capital |
| Quant researcher | Compare strategy variants across symbols and time periods |
| Strategy developer | Debug entry/exit logic with decision-level tracing |

---

## 2. Functional Requirements

### 2.1 Data Management

#### FR-D1: Data Provider Selection
The system shall support two data providers selectable at runtime:
- **Dummy Generator** — Synthesises 1-minute OHLCV data using a random-walk model. No external dependencies. Suitable for strategy development and parameter tuning.
- **Zerodha Kite Connect** — Fetches real historical 1-minute data from Zerodha's REST API. Requires valid API credentials (API key, API secret, access token).

#### FR-D2: Symbol Coverage
Supported instruments: `BANKNIFTY`, `NIFTY`, `FINNIFTY`, `MIDCPNIFTY`, `SENSEX`, `BANKEX`.
Multiple symbols may be selected simultaneously. Data is fetched and stored per symbol.

#### FR-D3: Date Range Selection
Users shall specify a start date and end date for data fetching. The system shall automatically skip weekends and registered NSE/BSE holidays.

#### FR-D4: Data Availability Status
Before and after fetching, the system shall display one of four statuses:
- **Full** — All trading days in the range have complete data
- **Partial** — Some days available; missing days listed with date, weekday, and reason
- **Missing** — No data for the range
- **No Trading Days** — Selected range contains no market days

Missing days shall be shown in an expandable table with `Date`, `Day-of-Week`, and `Reason` columns.

#### FR-D5: Incremental Fetch
Re-running a fetch on an already-fetched range shall only fetch missing days/tokens. Previously saved data is preserved. No duplicate rows written.

#### FR-D6: Data Reset
A reset action shall delete all persisted data for selected symbols and allow a clean re-fetch.

#### FR-D7: Zerodha Credential Handling
Zerodha API credentials (API key, API secret, access token) shall:
- Auto-load from a `.env` or `.env.example` file at startup
- Be pre-populated in the credential inputs when auto-loaded
- Show a confirmation notice when auto-loaded
- Accept manual override by the user

#### FR-D8: Fetch Progress Reporting
Data fetch progress shall display a labelled progress bar with current phase (e.g., "Fetching NIFTY spot/index data…") and per-symbol fetch statistics (spot bars saved, option tokens fetched, option bars saved, warnings, errors).

#### FR-D9: Error Surfacing
Errors during fetch (expired token, API rate limit, no data returned) shall be surfaced in the UI as visible error messages — not silently swallowed.

---

### 2.2 Backtesting

#### FR-B1: Independent Backtest Date Range
The backtest date range shall be configurable independently of the data-fetch range. The system shall validate data availability for the selected backtest window and warn if data is partial or missing. A partial window shall still allow the backtest to run (missing days are skipped).

#### FR-B2: Execution Modelling

| Feature | Options |
|---|---|
| Transaction Costs | Enable/Disable (NSE cost model: brokerage ₹20 flat, STT, exchange charge, SEBI charge, GST, stamp duty) |
| Slippage | None / Fixed Points / Percentage of premium |
| Slippage Value | User-specified (e.g., 0.5 points or 0.5%) |

#### FR-B3: Capital Configuration
Initial capital configurable from ₹1,00,000 to ₹1,00,00,000.

#### FR-B4: Strategy Selection and Configuration

**9:20 Short Straddle**
- Entry: 9:20 AM daily — sell ATM Call + sell ATM Put
- Stop Loss: Per-leg percentage of entry premium (user-configurable 5%–100%)
- Exit: 3:15 PM square-off or per-leg SL hit
- Parameters: `Stop Loss %`, `Quantity (Lots)`

**Positional Iron Condor**
- Entry: 9:20 AM when selected expiry has ≥ `entry_dte` days remaining
- Structure: Sell OTM CE + Buy further CE (call spread) + Sell OTM PE + Buy further PE (put spread)
- Strategy-level management: max loss threshold and target profit threshold
- Exit: max loss hit / target profit hit / expiry day 3:15 PM square-off
- Parameters: `Entry DTE`, `Short Leg Distance`, `Hedge Distance`, `Max Loss (₹)`, `Target Profit (₹)`, `Expiry Type` (Weekly / Next Weekly / Monthly), `Quantity (Lots)`

#### FR-B5: Multi-Symbol Backtesting
When multiple symbols are selected, the strategy shall run sequentially for each symbol. Results shall be shown per symbol with independent metrics, charts, and trade logs.

#### FR-B6: Backtest Progress
A progress bar shall update every 100 bars during execution, displaying the current phase and bar count. On completion, a status message shall show trade count and strategy decision log entry count per symbol.

#### FR-B7: Performance Metrics
Upon completion the system shall display:

| Metric | Description |
|---|---|
| Total Return % | (Final equity − Initial capital) / Initial capital |
| CAGR % | Compound Annual Growth Rate |
| Max Drawdown % | Largest peak-to-trough decline |
| Sharpe Ratio | Annualised (√252 scaling), zero risk-free rate |
| Win Rate % | Profitable trades / Total trades |
| Expectancy (₹) | (Win rate × Avg win) − (Loss rate × Avg loss) |
| Total Trades | Count of closed positions |
| Final Capital (₹) | Ending equity value |

#### FR-B8: Equity Curve Visualisation
An interactive Plotly chart shall display:
- **Primary axis:** Total equity curve over time
- **Secondary axis:** Spot index price (dotted overlay)
- **Trade markers:** Entry markers (triangle-up=BUY, triangle-down=SELL, cyan/magenta) and exit markers (green=profit, red=loss) on the spot price axis with hover details (action, strike, price, PnL, reason)
- **Drawdown panel:** Below the equity chart, red filled area showing % drawdown over time

#### FR-B9: Strategy Decision Log
An expandable panel shall show timestamped strategy decisions (up to 200 entries), including:
- Skip reasons: empty chain, missing strikes (with chain range shown), no valid expiry
- Entry details: symbol, spot, ATM, expiry, all leg strikes and premiums
- Exit details: reason (Max Loss Hit, Target Profit Hit, Expiry Day Square-Off, SL Hit)

#### FR-B10: Trade Log
A paginated table (20 rows/page) shall display all closed trades with columns: Trade #, Symbol, Type, Strike, Expiry, Action, Qty, Entry Time, Entry Price, Exit Time, Exit Price, SL, Realised PnL, Reason. PnL values shall be colour-coded (green = profit, red = loss). A summary line shall show total trades, wins, losses, and total PnL.

---

### 2.3 Data Persistence

#### FR-P1: SQLite Storage
All generated and fetched data shall be persisted in local SQLite databases:
- `data/dummy_data.db` — Synthetic data
- `data/zerodha_data.db` — Zerodha real data

#### FR-P2: Session State
Data loaders, loaded data status, and backtest results shall persist within a browser session via Streamlit session state. Navigating between tabs does not lose results.

---

## 3. Non-Functional Requirements

### 3.1 Performance
- Backtest of 1 year of BANKNIFTY minute data (≈94,500 bars) shall complete in under 60 seconds on a standard laptop.
- Data loading shall use per-day caching in memory to avoid repeated DB queries during the tight inner loop.
- Dummy data generation shall throttle if CPU or RAM exceeds 85%.

### 3.2 Data Volume Handling
- System shall handle 5+ years of synthetic data (≈600 MB database) without memory errors.
- Data generation shall use monthly chunking to manage memory.

### 3.3 Accuracy
- Transaction costs shall match Zerodha's published NSE options rate card.
- Lot sizes shall reflect historical changes (e.g., NIFTY: 75→50→25 across time).
- Expiry calendars shall reflect SEBI rule changes (e.g., BANKNIFTY weekly expiry abolition, 2024).
- Slippage shall apply independently on entry and exit, degrading fills in the correct direction.

### 3.4 Observability
- Every strategy non-entry shall log a reason.
- Every strategy entry and exit shall log a timestamped message with full context.

---

## 4. Out of Scope (v1.0)

| Feature | Notes |
|---|---|
| Live trading / paper trading | Backtest-only |
| Portfolio-level margin netting | Per-position estimates only |
| Delta hedging / Greeks-based strategies | Greeks calculated but not used in strategies |
| Multi-leg complex exotics (butterflies, calendars) | Not implemented |
| Backtesting futures (FUT) | Schema supports it; no strategy uses it |
| Walk-forward / Monte Carlo analysis | Single-pass backtest only |
| Strategy optimisation / parameter sweep | Manual parameter testing only |

---

## 5. Future Enhancements

- Volatility surface modelling for more realistic synthetic options pricing
- Additional strategies: Short Strangle, Bull/Bear spreads, Calendar Spreads
- Parameter sweep UI for optimisation
- Walk-forward validation mode
- Export results to CSV/Excel
- Scheduled data refresh for Zerodha (auto-token refresh flow)
- BSE instruments (SENSEX, BANKEX) full support including cost structure differences
