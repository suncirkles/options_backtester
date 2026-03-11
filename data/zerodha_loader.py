"""
Zerodha Kite Connect Data Loader.
Fetches real historical options data using the Kite Connect API with:
- Daily instrument master caching & local strike index
- Rate-limited chunked fetcher (3 req/sec, 60-day windows)
- Incremental per-token persistence in SQLite
"""

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import List, Dict, Optional
import os
import sqlite3
import time
import json
import logging
from .settings_manager import SettingsManager

from .loader import BaseDataLoader
from .instrument import InstrumentMaster

try:
    from kiteconnect import KiteConnect
    KITE_AVAILABLE = True
except ImportError:
    KITE_AVAILABLE = False


class ZerodhaDataLoader(BaseDataLoader):
    """
    Loads historical options data from Zerodha Kite Connect.
    Implements smart instrument discovery, rate-limited fetching, and incremental caching.
    """
    
    RATE_LIMIT_SLEEP = 0.34
    MAX_CHUNK_DAYS = 60
    
    # These become default fallbacks if settings database is unavailable
    DEFAULT_STRIKES_RANGE = 10
    DEFAULT_MAX_EXPIRIES = 2
    
    # Fallback prices used only when no spot data exists in the DB yet.
    base_prices = {
        "BANKNIFTY": 55000, "NIFTY": 24000, "FINNIFTY": 24000,
        "MIDCPNIFTY": 12000, "SENSEX": 80000, "BANKEX": 60000
    }

    # Zerodha instrument tokens for BSE/NSE indices (spot data)
    index_tokens = {
        "NIFTY":      256265,   # NIFTY 50
        "BANKNIFTY":  260105,   # NIFTY BANK
        "FINNIFTY":   257801,   # NIFTY FIN SERVICE
        "MIDCPNIFTY": 288009,   # NIFTY MIDCAP SELECT
        "SENSEX":     265,      # BSE SENSEX
        "BANKEX":     274441,   # BSE BANKEX
    }
    
    def __init__(self, start_date: datetime, end_date: datetime, symbol: str = "BANKNIFTY",
                 api_key: str = None, api_secret: str = None, access_token: str = None):
        self.instrument_master = InstrumentMaster()
        self.start_date = start_date
        self.end_date = end_date
        self.symbol = symbol
        
        # API credentials
        self.api_key = api_key or os.environ.get('KITE_API_KEY', '')
        self.api_secret = api_secret or os.environ.get('KITE_API_SECRET', '')
        self.access_token = access_token or os.environ.get('KITE_ACCESS_TOKEN', '')
        
        # Paths
        self.db_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'data', 'zerodha_data.db')
        self.instruments_cache_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'data', 'instruments_nfo.csv')
        
        self._db_conn: sqlite3.Connection = None
        self._kite: KiteConnect = None
        self._strike_index: Dict = {}
        
        # Load dynamic settings
        self.settings = SettingsManager()
        self.logger = logging.getLogger(__name__)
        
        self.strikes_range = self.settings.get_setting('zerodha_strikes_range', self.DEFAULT_STRIKES_RANGE)
        self.max_expiries = self.settings.get_setting('zerodha_max_expiries', self.DEFAULT_MAX_EXPIRIES)
        
        self.logger.info(f"Initialized ZerodhaDataLoader for {symbol} (Range ±{self.strikes_range}, Expiries: {self.max_expiries})")
        
        # Ensure DB schema exists
        self._init_db().close()
    
    # ─── Database ───────────────────────────────────────────────
    
    def _init_db(self) -> sqlite3.Connection:
        """Initialize SQLite database with same schema as DummyDataLoader."""
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
        CREATE TABLE IF NOT EXISTS spot_data (
            timestamp TIMESTAMP, symbol TEXT, instrument_type TEXT, close REAL
        )''')
        cursor.execute('''CREATE INDEX IF NOT EXISTS idx_zspot_ts_sym ON spot_data(timestamp, symbol)''')
        
        cursor.execute('''
        CREATE TABLE IF NOT EXISTS options_data (
            timestamp TIMESTAMP, symbol TEXT, instrument_type TEXT,
            expiry TIMESTAMP, strike REAL,
            open REAL, high REAL, low REAL, close REAL, volume INTEGER
        )''')
        cursor.execute('''CREATE INDEX IF NOT EXISTS idx_zopt_ts_sym ON options_data(timestamp, symbol)''')
        
        cursor.execute('''
        CREATE TABLE IF NOT EXISTS generated_days (
            symbol TEXT, date DATE, PRIMARY KEY (symbol, date)
        )''')
        
        # Track per-token fetch status for finer granularity
        cursor.execute('''
        CREATE TABLE IF NOT EXISTS fetched_tokens (
            instrument_token INTEGER, date DATE, PRIMARY KEY (instrument_token, date)
        )''')
        
        conn.commit()
        return conn
    
    # ─── Kite Connect Session ───────────────────────────────────
    
    def _get_kite(self) -> 'KiteConnect':
        """Returns authenticated KiteConnect instance."""
        if not KITE_AVAILABLE:
            raise ImportError("kiteconnect package is not installed. Run: pip install kiteconnect")
        if self._kite is None:
            self._kite = KiteConnect(api_key=self.api_key)
            if self.access_token:
                self._kite.set_access_token(self.access_token)
            else:
                raise ValueError("Access token is required. Generate one via Kite login flow.")
        return self._kite
    
    # ─── Instrument Master & Strike Index ───────────────────────
    
    def _download_instruments(self, force: bool = False):
        """Download NFO instrument list from Zerodha (once per day)."""
        # Check if cache is from today
        if not force and os.path.exists(self.instruments_cache_path):
            mod_time = datetime.fromtimestamp(os.path.getmtime(self.instruments_cache_path))
            if mod_time.date() == datetime.now().date():
                self.logger.info("Instrument master already cached for today.")
                return
        
        kite = self._get_kite()
        self.logger.info("Downloading NFO instrument master from Zerodha...")
        instruments = kite.instruments("NFO")
        df = pd.DataFrame(instruments)
        df.to_csv(self.instruments_cache_path, index=False)
        self.logger.info(f"Cached {len(df)} NFO instruments.")
    
    def _build_strike_index(self, symbol: str, spot_price: float = None):
        """Build local index: (symbol, expiry_str, strike, type) → instrument_token."""
        if not os.path.exists(self.instruments_cache_path):
            self._download_instruments()

        df = pd.read_csv(self.instruments_cache_path)

        # Filter for the target symbol's options
        mask = (df['name'] == symbol) & (df['instrument_type'].isin(['CE', 'PE']))
        filtered = df[mask].copy()

        if filtered.empty:
            self.logger.warning(f"No instruments found for {symbol} in NFO master.")
            return

        # Determine ATM: prefer most-recent spot from DB, fall back to base_prices
        if spot_price is None:
            try:
                conn = sqlite3.connect(self.db_path)
                cur  = conn.cursor()
                cur.execute(
                    "SELECT close FROM spot_data WHERE symbol=? ORDER BY timestamp DESC LIMIT 1",
                    (symbol,)
                )
                row = cur.fetchone()
                conn.close()
                spot_price = float(row[0]) if row else self.base_prices.get(symbol, 50000)
            except Exception:
                spot_price = self.base_prices.get(symbol, 50000)
        self.logger.info(f"Using spot price {spot_price:.0f} for {symbol} strike index.")
        
        strike_step = 100 if symbol in ["BANKNIFTY", "SENSEX", "BANKEX"] else 50
        atm = round(spot_price / strike_step) * strike_step
        min_strike = atm - (self.strikes_range * strike_step)
        max_strike = atm + (self.strikes_range * strike_step)
        
        filtered = filtered[(filtered['strike'] >= min_strike) & (filtered['strike'] <= max_strike)]
        
        # Limit to nearest N expiries
        filtered['expiry'] = pd.to_datetime(filtered['expiry'])
        unique_expiries = sorted(filtered['expiry'].unique())
        future_expiries = [e for e in unique_expiries if e >= pd.Timestamp(self.start_date)][:self.max_expiries]
        filtered = filtered[filtered['expiry'].isin(future_expiries)]
        
        # Build the index
        self._strike_index = {}
        for _, row in filtered.iterrows():
            key = (symbol, str(row['expiry'].date()), float(row['strike']), row['instrument_type'])
            self._strike_index[key] = int(row['instrument_token'])
        
        self.logger.info(f"Strike index built: {len(self._strike_index)} tokens for {symbol} (ATM={atm}, range={min_strike}-{max_strike})")
    
    # ─── Rate-Limited Chunked Fetcher ───────────────────────────
    
    def _fetch_historical(self, instrument_token: int, from_date: datetime,
                          to_date: datetime, interval: str = "minute") -> tuple:
        """Fetch historical candles with 60-day chunking and rate limiting.
        Returns (candles_list, error_str_or_None)."""
        kite = self._get_kite()
        all_data = []

        current_start = from_date
        while current_start < to_date:
            current_end = min(current_start + timedelta(days=self.MAX_CHUNK_DAYS), to_date)

            try:
                records = kite.historical_data(
                    instrument_token, current_start, current_end, interval
                )
                all_data.extend(records)
            except Exception as e:
                error_str = str(e)
                if "429" in error_str or "Too many" in error_str.lower():
                    self.logger.warning(f"Rate limited. Backing off 5s...")
                    time.sleep(5)
                    continue  # Retry same chunk
                elif any(k in error_str for k in ("No data", "no data", "TokenException", "token", "Unauthorized", "403")):
                    # Auth failure or expired/no-data contract
                    self.logger.error(f"API error for token {instrument_token}: {e}")
                    return [], error_str
                else:
                    self.logger.error(f"Error fetching token {instrument_token}: {e}")
                    return [], error_str

            current_start = current_end + timedelta(seconds=1)
            time.sleep(self.RATE_LIMIT_SLEEP)  # Stay under 3 req/sec

        return all_data, None
    
    # ─── Data Generation / Fetching ─────────────────────────────
    
    def generate_data(self, symbol: str, progress_callback=None) -> Dict:
        """
        Fetches real historical data from Zerodha for the specified symbol and date range.
        Uses incremental fetching — skips tokens/days already in the database.
        Returns a stats dict: {spot_bars, options_tokens_fetched, options_bars, errors, warnings}
        """
        self.symbol = symbol
        stats = {"spot_bars": 0, "options_tokens_fetched": 0, "options_bars": 0, "errors": [], "warnings": []}

        conn = self._init_db()

        # 1. Always fetch spot/index data first — available regardless of contract expiry status
        if progress_callback:
            progress_callback(0, 1, f"Fetching {symbol} spot/index data...")
        spot_bars = self._fetch_spot_data(conn, symbol, progress_callback)
        stats["spot_bars"] = spot_bars
        if spot_bars == 0:
            # Check whether we already have cached spot data (skip) vs. a genuine API failure
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) FROM spot_data WHERE symbol=?", (symbol,))
            has_existing = cursor.fetchone()[0] > 0
            if not has_existing:
                stats["warnings"].append(
                    f"No spot data returned for {symbol}. Check that the access token is valid "
                    f"and the date range has trading activity."
                )

        # 2. Verify API is reachable before fetching options
        try:
            kite = self._get_kite()
            spot_token = self.index_tokens.get(symbol, 256265)
            test_end = datetime.now()
            test_start = test_end - timedelta(days=1)
            _, test_err = self._fetch_historical(spot_token, test_start, test_end, "minute")
            if test_err and any(k in test_err for k in ("TokenException", "token", "Unauthorized", "403", "Invalid")):
                stats["errors"].append(
                    f"Zerodha access token appears to be invalid or expired. "
                    f"Please generate a fresh token from kite.trade and re-enter it. "
                    f"(Error: {test_err[:120]})"
                )
                self._mark_generated_days(conn, symbol)
                conn.close()
                return stats
        except Exception as e:
            stats["errors"].append(f"Could not connect to Zerodha API: {e}")
            conn.close()
            return stats

        # 3. Download instrument master and build strike index for options
        self._download_instruments()
        self._build_strike_index(symbol)

        if not self._strike_index:
            msg = (
                f"No active option contracts found for {symbol} in today's NFO master. "
                f"This is expected if all contracts for the selected date range have expired. "
                f"Only spot data will be available."
            )
            self.logger.warning(msg)
            stats["warnings"].append(msg)
            self._mark_generated_days(conn, symbol)
            conn.close()
            return stats

        total_tokens = len(self._strike_index)
        self.logger.info(f"Fetching options data for {total_tokens} instrument tokens...")

        # 3. Fetch options data per token
        for idx, ((sym, expiry_str, strike, itype), token) in enumerate(self._strike_index.items()):
            if progress_callback and idx % 5 == 0:
                progress_callback(idx, total_tokens, f"Fetching {itype} {strike} {expiry_str}")

            # Check if already fetched
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*) FROM fetched_tokens WHERE instrument_token=? AND date BETWEEN ? AND ?",
                (token, self.start_date.date().isoformat(), self.end_date.date().isoformat())
            )
            existing_count = cursor.fetchone()[0]
            trading_days = self._count_trading_days()
            if existing_count >= trading_days:
                continue

            # Fetch from API
            candles, fetch_err = self._fetch_historical(token, self.start_date, self.end_date, "minute")
            if fetch_err and fetch_err not in stats["errors"]:
                stats["errors"].append(f"Options fetch error ({itype} {strike}): {fetch_err[:100]}")

            if candles:
                rows = []
                fetched_dates = set()
                for c in candles:
                    ts = c['date'] if isinstance(c['date'], datetime) else pd.to_datetime(c['date'])
                    rows.append({
                        'timestamp': ts.strftime('%Y-%m-%d %H:%M:%S'),
                        'symbol': symbol,
                        'instrument_type': itype,
                        'expiry': expiry_str,
                        'strike': strike,
                        'open': c['open'],
                        'high': c['high'],
                        'low': c['low'],
                        'close': c['close'],
                        'volume': c['volume']
                    })
                    fetched_dates.add(ts.date().isoformat())

                if rows:
                    pd.DataFrame(rows).to_sql('options_data', conn, if_exists='append', index=False)
                    stats["options_tokens_fetched"] += 1
                    stats["options_bars"] += len(rows)

                for d in fetched_dates:
                    cursor.execute(
                        "INSERT OR REPLACE INTO fetched_tokens (instrument_token, date) VALUES (?, ?)",
                        (token, d)
                    )
                conn.commit()

        # 4. Mark generated days based on both spot and options data
        self._mark_generated_days(conn, symbol)

        conn.close()
        self.logger.info(f"Zerodha data fetch complete for {symbol}: {stats}")
        return stats
    
    def _fetch_spot_data(self, conn: sqlite3.Connection, symbol: str, progress_callback=None) -> int:
        """Fetch the underlying index spot price data. Returns number of bars saved.
        Skips date ranges already present in spot_data (incremental)."""
        token = self.index_tokens.get(symbol)
        if not token:
            self.logger.warning(f"No index token mapping for {symbol}. Spot data won't be fetched.")
            return 0

        # Find which dates in the range are already in spot_data.
        # Use date-prefix comparison (substr) to avoid timestamp vs date string edge cases.
        cursor = conn.cursor()
        cursor.execute(
            "SELECT DISTINCT substr(timestamp, 1, 10) FROM spot_data "
            "WHERE symbol=? AND substr(timestamp, 1, 10) >= ? AND substr(timestamp, 1, 10) <= ?",
            (symbol, self.start_date.strftime('%Y-%m-%d'), self.end_date.strftime('%Y-%m-%d'))
        )
        existing_dates = {r[0] for r in cursor.fetchall()}
        trading_days = self._count_trading_days()

        # Allow up to 5 missing days to account for holidays not in our calendar
        if len(existing_dates) >= trading_days - 5:
            self.logger.info(f"Spot data for {symbol} already cached ({len(existing_dates)}/{trading_days} days). Skipping.")
            return 0

        self.logger.info(f"Fetching spot data for {symbol} (token: {token})...")
        candles, _ = self._fetch_historical(token, self.start_date, self.end_date, "minute")

        if candles:
            rows = []
            for c in candles:
                ts = c['date'] if isinstance(c['date'], str) else c['date'].strftime('%Y-%m-%d %H:%M:%S')
                date_str = ts[:10]
                if date_str not in existing_dates:
                    rows.append({'timestamp': ts, 'symbol': symbol, 'instrument_type': 'SPOT', 'close': c['close']})
            if rows:
                pd.DataFrame(rows).to_sql('spot_data', conn, if_exists='append', index=False)
                conn.commit()
                self.logger.info(f"Saved {len(rows)} new spot bars.")
            return len(rows)
        return 0
    
    def _count_trading_days(self) -> int:
        """Count business days in the date range (excluding holidays)."""
        date_range = pd.date_range(self.start_date.date(), self.end_date.date(), freq='B')
        return sum(1 for d in date_range if not self.instrument_master.is_holiday(d))
    
    def _mark_generated_days(self, conn: sqlite3.Connection, symbol: str):
        """Mark all trading days in range as generated based on spot or options data presence."""
        cursor = conn.cursor()
        cursor.execute(
            "SELECT DISTINCT substr(timestamp, 1, 10) FROM spot_data WHERE symbol=? "
            "UNION "
            "SELECT DISTINCT substr(timestamp, 1, 10) FROM options_data WHERE symbol=?",
            (symbol, symbol)
        )
        dates = [r[0] for r in cursor.fetchall()]
        for d in dates:
            cursor.execute(
                "INSERT OR REPLACE INTO generated_days (symbol, date) VALUES (?, ?)",
                (symbol, d)
            )
        conn.commit()
    
    # ─── BaseDataLoader Interface ───────────────────────────────
    
    def get_availability_info(self, start_date: datetime, end_date: datetime, symbol: str) -> Dict:
        """Checks how much data is already available for the given range."""
        conn = self._init_db()
        cursor = conn.cursor()

        date_range = pd.date_range(start_date.date(), end_date.date(), freq='B')
        known_holidays = {d.date().isoformat() for d in date_range if self.instrument_master.is_holiday(d)}
        trading_days   = [d.date().isoformat() for d in date_range if d.date().isoformat() not in known_holidays]

        if not trading_days:
            conn.close()
            return {"status": "No Trading Days", "percent": 100, "missing_count": 0,
                    "total_count": 0, "missing_days": [], "available_days": []}

        cursor.execute('''
            SELECT date FROM generated_days
            WHERE symbol = ? AND date BETWEEN ? AND ?
        ''', (symbol, trading_days[0], trading_days[-1]))

        existing_days = {r[0] for r in cursor.fetchall()}
        conn.close()

        # Classify missing days: known holiday (calendar gap) vs. data not fetched
        missing_days = []
        for d in trading_days:
            if d not in existing_days:
                missing_days.append({"date": d, "reason": "Not Fetched"})

        covered_pct = (len(existing_days) / len(trading_days)) * 100 if trading_days else 100

        return {
            "status": "Full" if not missing_days else ("Partial" if existing_days else "Missing"),
            "percent": covered_pct,
            "missing_count": len(missing_days),
            "total_count": len(trading_days),
            "missing_days": missing_days,
            "available_days": sorted(existing_days),
        }
    
    def reset_data(self, symbol: str = None):
        """Drops all Zerodha data (or for a specific symbol) and recreates schema."""
        conn = self._init_db()
        cursor = conn.cursor()
        if symbol:
            cursor.execute("DELETE FROM spot_data WHERE symbol=?", (symbol,))
            cursor.execute("DELETE FROM options_data WHERE symbol=?", (symbol,))
            cursor.execute("DELETE FROM generated_days WHERE symbol=?", (symbol,))
        else:
            cursor.execute("DELETE FROM spot_data")
            cursor.execute("DELETE FROM options_data")
            cursor.execute("DELETE FROM generated_days")
            cursor.execute("DELETE FROM fetched_tokens")
        conn.commit()
        conn.close()
        
        # Also remove cached instrument file
        if not symbol and os.path.exists(self.instruments_cache_path):
            os.remove(self.instruments_cache_path)
        
        self.logger.info(f"Zerodha data reset for {'all symbols' if not symbol else symbol}.")
    
    def load_data(self, start_date: datetime, end_date: datetime, symbol: str) -> pd.DataFrame:
        if self._db_conn is None:
            self._db_conn = sqlite3.connect(self.db_path)
        spot = pd.read_sql_query(
            "SELECT timestamp, symbol, instrument_type, NULL as expiry, NULL as strike, "
            "NULL as open, NULL as high, NULL as low, close, NULL as volume "
            "FROM spot_data WHERE symbol=? AND timestamp >= ? AND timestamp <= ?",
            self._db_conn,
            params=(symbol, start_date.strftime('%Y-%m-%d %H:%M:%S'), end_date.strftime('%Y-%m-%d %H:%M:%S'))
        )
        opts = pd.read_sql_query(
            "SELECT timestamp, symbol, instrument_type, expiry, strike, open, high, low, close, volume "
            "FROM options_data WHERE symbol=? AND timestamp >= ? AND timestamp <= ?",
            self._db_conn,
            params=(symbol, start_date.strftime('%Y-%m-%d %H:%M:%S'), end_date.strftime('%Y-%m-%d %H:%M:%S'))
        )
        if opts.empty:
            return spot
        if spot.empty:
            return opts
        for col in ('strike', 'open', 'high', 'low', 'volume'):
            spot[col] = pd.to_numeric(spot[col])
        return pd.concat([spot, opts], ignore_index=True)
    
    def get_trading_timestamps(self, start_date: datetime, end_date: datetime, symbol: str) -> List[datetime]:
        if self._db_conn is None:
            self._db_conn = sqlite3.connect(self.db_path)
        cursor = self._db_conn.cursor()
        cursor.execute(
            "SELECT DISTINCT timestamp FROM spot_data WHERE symbol=? AND timestamp >= ? AND timestamp <= ? ORDER BY timestamp",
            (symbol, start_date.strftime('%Y-%m-%d %H:%M:%S'), end_date.strftime('%Y-%m-%d %H:%M:%S'))
        )
        return [datetime.strptime(r[0], '%Y-%m-%d %H:%M:%S') for r in cursor.fetchall()]
    
    def prepare_for_backtest(self, start_date: datetime, end_date: datetime, symbol: str):
        """Prepare SQLite connection for fast querying."""
        print("Preparing Zerodha SQLite connection for fast indexed queries...")
        if self._db_conn is not None:
            self._db_conn.close()
        self._db_conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._current_day_cache = {}
        self._current_spot_cache = {}
        self._current_cached_date = None
        self._current_raw_rows = {}
        self._current_df_cache = {}
        self._current_premium_cache = {}
        self.logger.info("Database connection ready.")
    
    def _load_day_into_cache(self, current_date: datetime, symbol: str):
        """Loads all data for a specific day into fast-lookup caches."""
        date_str = current_date.strftime('%Y-%m-%d')
        cursor = self._db_conn.cursor()
        
        cursor.execute(
            "SELECT timestamp, close FROM spot_data WHERE symbol=? AND timestamp LIKE ?",
            (symbol, f"{date_str}%")
        )
        self._current_spot_cache = {r[0]: r[1] for r in cursor.fetchall()}
        
        cursor.execute(
            "SELECT timestamp, strike, instrument_type, expiry, close, open, high, low, volume FROM options_data WHERE symbol=? AND timestamp LIKE ?",
            (symbol, f"{date_str}%")
        )
        
        day_data = cursor.fetchall()
        self._current_raw_rows = {}
        self._current_df_cache = {}
        self._current_premium_cache = {}
        
        for r in day_data:
            ts, strike, itype, expiry, close, op, hi, lo, vol = r
            if ts not in self._current_premium_cache:
                self._current_premium_cache[ts] = {}
                self._current_raw_rows[ts] = []
            
            self._current_premium_cache[ts][(float(strike), itype, expiry)] = float(close)
            self._current_raw_rows[ts].append({
                'timestamp': ts, 'strike': strike, 'instrument_type': itype, 'expiry': expiry,
                'close': close, 'open': op, 'high': hi, 'low': lo, 'volume': vol
            })
        
        self._current_cached_date = date_str
    
    def get_option_chain(self, current_time: datetime, symbol: str) -> pd.DataFrame:
        if self._db_conn is None: return pd.DataFrame()
        ts_str = current_time.strftime('%Y-%m-%d %H:%M:%S')
        if self._current_cached_date != current_time.strftime('%Y-%m-%d'):
            self._load_day_into_cache(current_time, symbol)
        if ts_str not in self._current_df_cache:
            rows = self._current_raw_rows.get(ts_str, [])
            self._current_df_cache[ts_str] = pd.DataFrame(rows) if rows else pd.DataFrame()
        return self._current_df_cache[ts_str]
    
    def get_option_premium(self, current_time: datetime, symbol: str, strike: float, itype: str, expiry: datetime) -> float:
        if self._db_conn is None: return 0.0
        ts_str = current_time.strftime('%Y-%m-%d %H:%M:%S')
        if self._current_cached_date != current_time.strftime('%Y-%m-%d'):
            self._load_day_into_cache(current_time, symbol)
        expiry_str = expiry.strftime('%Y-%m-%d %H:%M:%S') if isinstance(expiry, datetime) else str(expiry)
        return self._current_premium_cache.get(ts_str, {}).get((float(strike), itype, expiry_str), 0.0)
    
    def get_spot_price(self, current_time: datetime, symbol: str) -> float:
        if self._db_conn is None: return 0.0
        ts_str = current_time.strftime('%Y-%m-%d %H:%M:%S')
        if self._current_cached_date != current_time.strftime('%Y-%m-%d'):
            self._load_day_into_cache(current_time, symbol)
        return float(self._current_spot_cache.get(ts_str, 0.0))
