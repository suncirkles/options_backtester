import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import List, Dict
import os
import sqlite3
import logging
import psutil
import time

from .loader import BaseDataLoader
from .instrument import InstrumentMaster

class DummyDataLoader(BaseDataLoader):
    """
    Generates synthetic 1-minute options data for testing the backtest logic.
    Simulates a random walk spot price and basic Option Premiums based on intrinsic + simple time value.
    Data is stored in a local SQLite database to prevent memory crashes on 5+ year runs.
    Uses adaptive chunking and resource monitoring to keep the system responsive.
    """
    
    def __init__(self, start_date: datetime, end_date: datetime, symbol: str = "BANKNIFTY", base_price: float = None, progress_callback=None):
        self.instrument_master = InstrumentMaster()
        self.start_date = start_date
        self.end_date = end_date
        
        self.base_prices = {
            "BANKNIFTY": 45000,
            "NIFTY": 22000,
            "FINNIFTY": 21000,
            "MIDCPNIFTY": 10500,
            "SENSEX": 73000,
            "BANKEX": 51000
        }
        
        self.symbol = symbol
        self.base_price = base_price if base_price else self.base_prices.get(symbol, 45000)
        
        self.db_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'data', 'dummy_data.db')
        self._db_conn: sqlite3.Connection = None
        # Ensure schema exists for availability checks
        self._init_db().close()
        self.logger = logging.getLogger(__name__)
        # Data generation is now explicit via generate_data() or _generate_synthetic_data()

    def generate_data(self, symbol: str, progress_callback=None):
        """Public method to trigger generation for a specific symbol."""
        self.symbol = symbol # Update context
        self.base_price = self.base_prices.get(symbol, 20000)
        self._generate_synthetic_data(progress_callback)

    def _init_db(self):
        """Initialize SQLite database and create tables with indexes."""
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
        CREATE TABLE IF NOT EXISTS spot_data (
            timestamp TIMESTAMP,
            symbol TEXT,
            instrument_type TEXT,
            close REAL
        )
        ''')
        cursor.execute('''CREATE INDEX IF NOT EXISTS idx_spot_ts_sym ON spot_data(timestamp, symbol)''')
        
        cursor.execute('''
        CREATE TABLE IF NOT EXISTS options_data (
            timestamp TIMESTAMP,
            symbol TEXT,
            instrument_type TEXT,
            expiry TIMESTAMP,
            strike REAL,
            open REAL,
            high REAL,
            low REAL,
            close REAL,
            volume INTEGER
        )
        ''')
        cursor.execute('''CREATE INDEX IF NOT EXISTS idx_opt_ts_sym ON options_data(timestamp, symbol)''')
        
        # Table to track generated days
        cursor.execute('''
        CREATE TABLE IF NOT EXISTS generated_days (
            symbol TEXT,
            date DATE,
            PRIMARY KEY (symbol, date)
        )
        ''')
        
        conn.commit()
        return conn

    def get_availability_info(self, start_date: datetime, end_date: datetime, symbol: str) -> Dict:
        """Checks how much data is already available for the given range."""
        conn = self._init_db()
        cursor = conn.cursor()

        # All business days, split into known-holiday vs expected trading days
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

        missing_days = [
            {"date": d, "reason": "Not Generated"}
            for d in trading_days if d not in existing_days
        ]
        covered_pct = (len(existing_days) / len(trading_days)) * 100 if trading_days else 100

        return {
            "status": "Full" if not missing_days else ("Partial" if existing_days else "Missing"),
            "percent": covered_pct,
            "missing_count": len(missing_days),
            "total_count": len(trading_days),
            "missing_days": missing_days,
            "available_days": sorted(existing_days),
        }

    def _get_missing_days(self, conn: sqlite3.Connection, trading_days: List[datetime]) -> List[datetime]:
        """Filters out days that are already generated."""
        if not trading_days: return []
        cursor = conn.cursor()
        
        # Batch check for existence
        date_strs = [d.date().isoformat() for d in trading_days]
        placeholders = ', '.join(['?'] * len(date_strs))
        cursor.execute(f'''
            SELECT date FROM generated_days 
            WHERE symbol = ? AND date IN ({placeholders})
        ''', (self.symbol, *date_strs))
        
        existing = {r[0] for r in cursor.fetchall()}
        return [d for d in trading_days if d.date().isoformat() not in existing]

    def _mark_days_done(self, conn: sqlite3.Connection, days: List[datetime]):
        """Mark specific days as generated."""
        cursor = conn.cursor()
        data = [(self.symbol, d.date().isoformat()) for d in days]
        cursor.executemany('INSERT OR REPLACE INTO generated_days (symbol, date) VALUES (?, ?)', data)
        conn.commit()

    def _check_resources_and_wait(self):
        """Check CPU and RAM usage. If too high, wait for system to cool down."""
        while True:
            cpu_usage = psutil.cpu_percent(interval=0.5)
            ram_usage = psutil.virtual_memory().percent
            
            if cpu_usage < 85 and ram_usage < 85:
                break
            
            self.logger.warning(f"System under heavy load (CPU: {cpu_usage}%, RAM: {ram_usage}%). Sleeping for 5 seconds...")
            time.sleep(5)

    def _generate_synthetic_data(self, progress_callback=None):
        """Generates the data in resource-aware monthy chunks."""
        
        conn = self._init_db()
        
        self.logger.info(f"Checking for data for {self.symbol} from {self.start_date.date()} to {self.end_date.date()}...")
        
        # Determine monthly chunks
        all_month_starts = pd.date_range(self.start_date.replace(day=1), self.end_date, freq='MS')
        if len(all_month_starts) == 0:
            all_month_starts = [self.start_date.replace(day=1)]

        total_chunks = len(all_month_starts)
        
        # Calculate expiries for the entire range once (this is fast)
        expiries = self._calculate_expiries_in_range()
        strike_step = 100 if self.symbol == "BANKNIFTY" else 50
        
        # Current spot price tracking across chunks
        current_base_price = self.base_price
        
        for idx, month_start in enumerate(all_month_starts):
            # Define chunk boundaries
            chunk_start = max(self.start_date, month_start)
            next_month = month_start + pd.DateOffset(months=1)
            chunk_end = min(self.end_date, next_month - timedelta(days=1))
            chunk_end = chunk_end.replace(hour=23, minute=59, second=59)

            # Resource Monitoring
            self._check_resources_and_wait()
            
            # 1. Get all business days in this month chunk
            date_range = pd.date_range(chunk_start.date(), chunk_end.date(), freq='B')
            all_trading_days = [d for d in date_range if not self.instrument_master.is_holiday(d)]
            
            # 2. Filter out already generated days
            missing_days = self._get_missing_days(conn, all_trading_days)
            
            if not missing_days:
                self.logger.info(f"Month {chunk_start.strftime('%b %Y')} already fully generated. Skipping.")
                continue

            self.logger.info(f"Generating chunk {idx+1}/{total_chunks}: {chunk_start.date()} to {chunk_end.date()} ({len(missing_days)} missing days)...")
            
            for day_idx, d in enumerate(missing_days):
                if progress_callback:
                    progress_callback(idx, total_chunks, f"Generating {chunk_start.strftime('%b %Y')} ({d.date()})")

                # Generate timestamps for single day
                day_ts = pd.date_range(d.replace(hour=9, minute=15), d.replace(hour=15, minute=30), freq='min')
                n_bars = len(day_ts)
                
                # Random walk for this day (starting from current_base_price)
                steps = np.random.normal(0, 5, n_bars)
                day_prices = current_base_price + np.cumsum(steps)
                current_base_price = day_prices[-1] 
                
                # Save Spot Data
                pd.DataFrame({
                    'timestamp': day_ts, 'symbol': self.symbol, 'instrument_type': 'SPOT', 'close': day_prices
                }).to_sql('spot_data', conn, if_exists='append', index=False)
                
                # Generate Options
                active_expiries = [e for e in expiries if e.date() >= d.date()][:2]
                atm_strikes = np.round(day_prices / strike_step) * strike_step
                strikes_arr = atm_strikes[:, None] + (np.arange(-30, 31) * strike_step)
                
                day_dfs = []
                for expiry in active_expiries:
                    dt_expiry = pd.to_datetime(expiry)
                    dte_days = np.maximum(0, (dt_expiry - day_ts).total_seconds() / (60 * 60 * 24))
                    
                    spot_v = np.asarray(day_prices)[:, None]
                    dte_v = np.asarray(dte_days)[:, None]
                    
                    call_intrinsic = np.maximum(0, spot_v - strikes_arr)
                    put_intrinsic = np.maximum(0, strikes_arr - spot_v)
                    time_value = np.maximum(10, 200 * (1 - np.abs(spot_v - strikes_arr) / (10 * strike_step))) * np.sqrt(dte_v + 0.1)
                    
                    ce_c = (call_intrinsic + time_value).flatten()
                    pe_c = (put_intrinsic + time_value).flatten()
                    
                    ts_flat = np.repeat(day_ts, 61)
                    strikes_flat = strikes_arr.flatten()
                    
                    day_dfs.append(pd.DataFrame({
                        'timestamp': ts_flat, 'symbol': self.symbol, 'instrument_type': 'CE',
                        'expiry': dt_expiry, 'strike': strikes_flat, 'open': ce_c, 'high': ce_c + 0.5, 'low': ce_c - 0.5, 'close': ce_c, 'volume': 1000
                    }))
                    day_dfs.append(pd.DataFrame({
                        'timestamp': ts_flat, 'symbol': self.symbol, 'instrument_type': 'PE',
                        'expiry': dt_expiry, 'strike': strikes_flat, 'open': pe_c, 'high': pe_c + 0.5, 'low': pe_c - 0.5, 'close': pe_c, 'volume': 1000
                    }))

                if day_dfs:
                    pd.concat(day_dfs).to_sql('options_data', conn, if_exists='append', index=False)

                self._mark_days_done(conn, [d])
            
            # Small cool-down to keep system responsive
            time.sleep(0.5)

        print("Data generation/verification complete.")
        conn.close()

    def _calculate_expiries_in_range(self) -> List[datetime]:
        """Calculates valid expiry dates throughout the backtest range."""
        expiries = set()
        current_date = self.start_date
        end_lookahead = self.end_date + timedelta(days=30)
        
        while current_date <= end_lookahead:
            target_weekday = self.instrument_master.get_regular_expiry_day(self.symbol, current_date)
            days_ahead = target_weekday - current_date.weekday()
            if days_ahead < 0:
                days_ahead += 7
            
            potential_expiry = current_date + timedelta(days=days_ahead)
            potential_expiry = potential_expiry.replace(hour=15, minute=30)
            
            while self.instrument_master.is_holiday(potential_expiry):
                potential_expiry -= timedelta(days=1)
                
            expiries.add(potential_expiry)
            
            current_date += timedelta(days=7)
            
        return sorted(list(expiries))

    def load_data(self, start_date: datetime, end_date: datetime, symbol: str) -> pd.DataFrame:
        """Returns the full spot data combined with options data. (Rarely used in fast engine)"""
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
        # Convert None-filled columns to float64 so concat doesn't hit the all-NA FutureWarning
        for col in ('strike', 'open', 'high', 'low', 'volume'):
            spot[col] = pd.to_numeric(spot[col])
        return pd.concat([spot, opts], ignore_index=True).set_index('timestamp')

    def get_trading_timestamps(self, start_date: datetime, end_date: datetime, symbol: str) -> List[datetime]:
        """Returns a list of all trading minute timestamps from SQLite for the range."""
        if self._db_conn is None:
            self._db_conn = sqlite3.connect(self.db_path)
            
        cursor = self._db_conn.cursor()
        cursor.execute(
            "SELECT DISTINCT timestamp FROM spot_data WHERE symbol=? AND timestamp >= ? AND timestamp <= ? ORDER BY timestamp",
            (symbol, start_date.strftime('%Y-%m-%d %H:%M:%S'), end_date.strftime('%Y-%m-%d %H:%M:%S'))
        )
        rows = cursor.fetchall()
        return [datetime.strptime(r[0], '%Y-%m-%d %H:%M:%S') for r in rows]

    def prepare_for_backtest(self, start_date: datetime, end_date: datetime, symbol: str):
        """Prepare SQLite connection for fast querying during the backtest loop."""
        print("Preparing SQLite connection for fast indexed queries...")
        if self._db_conn is not None:
            self._db_conn.close()
        
        # Keep an open read connection for the duration of the backtest loop
        self._db_conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._current_day_cache = {} # {timestamp: df}
        self._current_spot_cache = {} # {timestamp: float}
        self._current_cached_date = None
        print("Database connection ready.")

    def _load_day_into_cache(self, current_date: datetime, symbol: str):
        """Loads all data for a specific day using raw SQLite fetchall for maximum speed."""
        date_str = current_date.strftime('%Y-%m-%d')
        cursor = self._db_conn.cursor()
        
        # 1. Load Spot Data
        cursor.execute(
            "SELECT timestamp, close FROM spot_data WHERE symbol=? AND timestamp LIKE ?",
            (symbol, f"{date_str}%")
        )
        self._current_spot_cache = {r[0]: r[1] for r in cursor.fetchall()}
        
        # 2. Load Options Data
        cursor.execute(
            "SELECT timestamp, strike, instrument_type, expiry, close, open, high, low, volume FROM options_data WHERE symbol=? AND timestamp LIKE ?",
            (symbol, f"{date_str}%")
        )
        
        day_data = cursor.fetchall()
        self._current_raw_rows = {} # {ts: list of dicts}
        self._current_df_cache = {} # {ts: pd.DataFrame} (Lazy)
        self._current_premium_cache = {} # {ts: {(strike, type, expiry): close}}
        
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
            if rows:
                self._current_df_cache[ts_str] = pd.DataFrame(rows)
            else:
                self._current_df_cache[ts_str] = pd.DataFrame()
                
        return self._current_df_cache[ts_str]

    def get_option_premium(self, current_time: datetime, symbol: str, strike: float, itype: str, expiry: datetime) -> float:
        """Fast O(1) lookup for a specific leg's price."""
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

    def reset_data(self, symbol: str = None):
        """Drops all data (or for a specific symbol) and recreates the schema."""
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
        conn.commit()
        conn.close()
        print(f"Dummy data reset for {'all symbols' if not symbol else symbol}.")

