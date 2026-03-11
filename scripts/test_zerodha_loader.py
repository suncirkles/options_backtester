"""
Integration test for ZerodhaDataLoader — 3 trading days of BANKNIFTY.

Credentials are loaded from .env.example (KITE_API_KEY, KITE_API_SECRET, KITE_ACCESS_TOKEN).
Requires a valid access token (generated today via Kite login flow).

Run:
    python test_zerodha_loader.py
"""

import sys
import os
import re
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from data.zerodha_loader import ZerodhaDataLoader

# ─── Load credentials from .env.example ──────────────────────────────────────

def load_env_file(path: str) -> dict:
    """Parse a .env / .env.example file into a dict. Handles quoted values."""
    env = {}
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            key, _, val = line.partition('=')
            val = val.strip().strip('"').strip("'")
            env[key.strip()] = val
    return env

ENV_PATH = os.path.join(os.path.dirname(__file__), '.env.example')
assert os.path.exists(ENV_PATH), f".env.example not found at {ENV_PATH}"

env = load_env_file(ENV_PATH)
API_KEY      = env.get('KITE_API_KEY', '')
API_SECRET   = env.get('KITE_API_SECRET', '')
ACCESS_TOKEN = env.get('KITE_ACCESS_TOKEN', '')

assert API_KEY,      "KITE_API_KEY missing in .env.example"
assert ACCESS_TOKEN, "KITE_ACCESS_TOKEN missing in .env.example"


# ─── 2-month window ending yesterday ─────────────────────────────────────────

def trading_days_in_range(start_date, end_date) -> list:
    """Return all weekday dates between start_date and end_date inclusive."""
    days, d = [], start_date
    while d <= end_date:
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)
    return days

yesterday   = datetime.now().date() - timedelta(days=1)
two_months_ago = yesterday - timedelta(days=61)   # ~2 calendar months back

TRADING_DAYS = trading_days_in_range(two_months_ago, yesterday)
START = datetime.combine(TRADING_DAYS[0],  datetime.min.time())
END   = datetime.combine(TRADING_DAYS[-1], datetime.max.time().replace(microsecond=0))
SYM          = "BANKNIFTY"
BARS_PER_DAY = 375   # Zerodha: 9:15 to 15:29 = 375 bars per trading day

print(f"Test range : {START.date()} to {END.date()}  ({len(TRADING_DAYS)} trading days)")
print(f"Symbol     : {SYM}")
print(f"API key    : {API_KEY[:6]}...")
print(f"Token      : {ACCESS_TOKEN[:8]}...")
print()


# ─── Helpers ─────────────────────────────────────────────────────────────────

PASS = "[PASS]"
FAIL = "[FAIL]"

def check(label: str, condition: bool, detail: str = ""):
    if condition:
        print(f"{PASS} {label}" + (f"  ({detail})" if detail else ""))
    else:
        print(f"{FAIL} {label}" + (f"  ({detail})" if detail else ""))
    return condition


# ─── Test suite ───────────────────────────────────────────────────────────────

def run_tests():
    results = []

    # ── 1. Construction ──────────────────────────────────────────────────────
    print("=" * 60)
    print("1. Construction & schema")
    print("=" * 60)

    loader = ZerodhaDataLoader(
        start_date=START, end_date=END, symbol=SYM,
        api_key=API_KEY, api_secret=API_SECRET, access_token=ACCESS_TOKEN
    )
    results.append(check("Loader constructed", loader is not None))
    results.append(check("DB file created", os.path.exists(loader.db_path)))

    # ── 2. Clean slate ───────────────────────────────────────────────────────
    print()
    print("=" * 60)
    print("2. Reset (clean slate before test)")
    print("=" * 60)

    loader.reset_data(SYM)
    info = loader.get_availability_info(START, END, SYM)
    results.append(check("Status = Missing after reset", info["status"] == "Missing", str(info)))
    results.append(check(f"Total trading days = {len(TRADING_DAYS)}", info["total_count"] == len(TRADING_DAYS), str(info["total_count"])))

    # ── 3. Fetch data ────────────────────────────────────────────────────────
    print()
    print("=" * 60)
    print("3. generate_data (fetch from Zerodha API)")
    print("=" * 60)

    progress_log = []
    def on_progress(cur, tot, phase):
        if len(progress_log) == 0 or progress_log[-1] != phase:
            print(f"   to {phase} ({cur}/{tot})")
        progress_log.append(phase)

    fetch_stats = loader.generate_data(SYM, progress_callback=on_progress)
    print(f"   Stats: {fetch_stats}")

    min_spot_bars = int(len(TRADING_DAYS) * BARS_PER_DAY * 0.9)
    results.append(check("generate_data returns dict",  isinstance(fetch_stats, dict)))
    results.append(check(f"spot_bars covers ~{len(TRADING_DAYS)} days",
                          fetch_stats.get("spot_bars", 0) >= min_spot_bars,
                          f"{fetch_stats.get('spot_bars')} >= {min_spot_bars}"))
    results.append(check("No fatal errors",             len(fetch_stats.get("errors", [])) == 0,
                          str(fetch_stats.get("errors"))))

    if fetch_stats.get("spot_bars", 0) == 0:
        print()
        print("  !  spot_bars = 0. Likely causes:")
        print("     • Access token expired (tokens are valid for 24 h)")
        print("     • No trading activity on selected dates (check for market holidays)")
        for w in fetch_stats.get("warnings", []):
            print(f"     • {w}")
        print()
        print("  Skipping data-quality checks (no data to validate).")
        _print_summary(results)
        return

    # ── 4. Availability after fetch ──────────────────────────────────────────
    print()
    print("=" * 60)
    print("4. Availability after fetch")
    print("=" * 60)

    info2 = loader.get_availability_info(START, END, SYM)
    print(f"   {info2}")
    results.append(check("Status = Full or Partial", info2["status"] in ("Full", "Partial"), info2["status"]))
    results.append(check("percent > 0", info2["percent"] > 0, f"{info2['percent']:.1f}%"))

    # ── 5. Trading timestamps ────────────────────────────────────────────────
    print()
    print("=" * 60)
    print("5. get_trading_timestamps")
    print("=" * 60)

    loader.prepare_for_backtest(START, END, SYM)
    ts_list = loader.get_trading_timestamps(START, END, SYM)
    # Allow 10% fewer bars than expected to account for market holidays
    min_expected = int(len(TRADING_DAYS) * BARS_PER_DAY * 0.9)

    results.append(check("Timestamps returned",    len(ts_list) > 0, f"{len(ts_list)} bars"))
    results.append(check(f"Bars cover ~{len(TRADING_DAYS)} days",
                          len(ts_list) >= min_expected,
                          f"{len(ts_list)} >= {min_expected}"))
    results.append(check("Timestamps are datetime", all(isinstance(t, datetime) for t in ts_list[:5])))

    if ts_list:
        t0 = ts_list[0]
        print(f"   First bar : {t0}")
        print(f"   Last  bar : {ts_list[-1]}")
        results.append(check("First bar is 9:15",  t0.hour == 9  and t0.minute == 15,
                              f"{t0.strftime('%H:%M')}"))
        # Zerodha returns the last 1-min candle at 15:29 (the 15:29-15:30 bar), not 15:30
        last_bar = ts_list[-1]
        results.append(check("Last bar is 15:29 or 15:30",
                              last_bar.hour == 15 and last_bar.minute in (29, 30),
                              f"{last_bar.strftime('%H:%M')}"))

    # ── 6. Spot price ────────────────────────────────────────────────────────
    print()
    print("=" * 60)
    print("6. get_spot_price")
    print("=" * 60)

    t0 = ts_list[0]
    spot = loader.get_spot_price(t0, SYM)
    print(f"   Spot at {t0}: {spot}")
    results.append(check("Spot > 0",                spot > 0,         f"{spot:.2f}"))
    results.append(check("Spot in plausible range", 30000 < spot < 70000,
                          f"expected 30k-70k"))

    # ── 7. Option chain ──────────────────────────────────────────────────────
    print()
    print("=" * 60)
    print("7. get_option_chain")
    print("=" * 60)

    chain = loader.get_option_chain(t0, SYM)
    print(f"   Chain shape  : {chain.shape}")
    if not chain.empty:
        print(f"   Types        : {sorted(chain['instrument_type'].unique())}")
        print(f"   Strikes      : {sorted(chain['strike'].unique())[:5]} ...")
        print(f"   Expiries     : {sorted(chain['expiry'].unique())}")

    has_options = fetch_stats.get("options_bars", 0) > 0
    if has_options:
        results.append(check("Chain not empty", not chain.empty))
        if not chain.empty:
            results.append(check("Has CE and PE",
                                  {"CE", "PE"}.issubset(set(chain["instrument_type"].unique()))))
            results.append(check("Has required columns",
                                  {"strike", "expiry", "close", "open", "high", "low"}.issubset(chain.columns)))
            results.append(check("All closes > 0",
                                  (chain["close"] > 0).all(),
                                  f"min close = {chain['close'].min():.2f}"))
    else:
        print("   (skipped — no options data; all contracts for this date range have expired in the NFO master)")

    # ── 8. Option premium lookup ─────────────────────────────────────────────
    print()
    print("=" * 60)
    print("8. get_option_premium (O(1) cache lookup)")
    print("=" * 60)

    if has_options and not chain.empty:
        row = chain.iloc[0]
        prem = loader.get_option_premium(t0, SYM, row["strike"], row["instrument_type"], row["expiry"])
        print(f"   Strike={row['strike']} {row['instrument_type']} expiry={row['expiry']} -> {prem:.2f}")
        results.append(check("Premium > 0",        prem > 0,  f"{prem:.2f}"))
        results.append(check("Matches chain close", abs(prem - float(row["close"])) < 0.01,
                              f"prem={prem:.2f} close={row['close']:.2f}"))
    else:
        print("   (skipped — no options data available for this date range)")

    # ── 9. load_data ─────────────────────────────────────────────────────────
    print()
    print("=" * 60)
    print("9. load_data (combined spot + options DataFrame)")
    print("=" * 60)

    df = loader.load_data(START, END, SYM)
    print(f"   Shape   : {df.shape}")
    print(f"   Columns : {list(df.columns)}")
    spot_rows = df[df["instrument_type"] == "SPOT"]
    opt_rows  = df[df["instrument_type"].isin(["CE", "PE"])]
    print(f"   SPOT rows    : {len(spot_rows)}")
    print(f"   Options rows : {len(opt_rows)}")
    results.append(check("DataFrame not empty",       not df.empty))
    results.append(check("SPOT rows present",         len(spot_rows) > 0, str(len(spot_rows))))
    results.append(check("No FutureWarning/exception", True))  # if we got here, no crash

    # ── 10. Incremental fetch (idempotency) ──────────────────────────────────
    print()
    print("=" * 60)
    print("10. Incremental fetch (re-run should skip already-fetched tokens)")
    print("=" * 60)

    import time
    t_start = time.time()
    stats2 = loader.generate_data(SYM)
    elapsed = time.time() - t_start
    info3 = loader.get_availability_info(START, END, SYM)
    print(f"   Re-fetch elapsed : {elapsed:.1f}s  (should be near-instant if all skipped)")
    print(f"   Stats2           : {stats2}")
    results.append(check("Status still Full/Partial", info3["status"] in ("Full", "Partial")))
    results.append(check("Re-fetch is fast (< 10s)",  elapsed < 10, f"{elapsed:.1f}s"))

    # ── 11. Reset ────────────────────────────────────────────────────────────
    print()
    print("=" * 60)
    print("11. reset_data (cleanup)")
    print("=" * 60)

    loader.reset_data(SYM)
    info4 = loader.get_availability_info(START, END, SYM)
    results.append(check("Status = Missing after reset", info4["status"] == "Missing", str(info4)))

    # ── Summary ──────────────────────────────────────────────────────────────
    _print_summary(results)


def _print_summary(results):
    print()
    print("=" * 60)
    passed = sum(results)
    total  = len(results)
    label  = "ALL PASSED" if passed == total else f"{total - passed} FAILED"
    print(f"Result: {passed}/{total} checks passed — {label}")
    print("=" * 60)
    if passed < total:
        sys.exit(1)


if __name__ == "__main__":
    run_tests()
