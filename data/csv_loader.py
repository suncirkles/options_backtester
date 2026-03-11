import pandas as pd
from datetime import datetime
import os
from .loader import BaseDataLoader

class CSVDataLoader(BaseDataLoader):
    """
    Loads historical options data from a generic CSV format or Zerodha/TrueData dumps.
    Expects CSVs to be placed in a specific directory or passed as a single large file.
    """
    
    def __init__(self, data_path: str):
        self.data_path = data_path
        self.data = pd.DataFrame()
        self._load_and_prepare_data()

    def _load_and_prepare_data(self):
        """
        Reads the CSV file. 
        Expected columns: timestamp, symbol, instrument_type, expiry, strike, open, high, low, close, volume
        instrument_type: SPOT, CE, PE, FUT
        """
        if not os.path.exists(self.data_path):
            print(f"Warning: Data path {self.data_path} does not exist. Loader is empty.")
            return

        print(f"Loading CSV data from {self.data_path}...")
        df = pd.read_csv(self.data_path)
        
        # Standardize column names (basic mapping for typical vendor outputs)
        col_mapping = {
            'date': 'timestamp', 'datetime': 'timestamp', 'Date': 'timestamp',
            'Ticker': 'symbol', 'TickerSymbol': 'symbol',
            'Type': 'instrument_type', 'OptType': 'instrument_type',
            'Expiry': 'expiry', 'ExpiryDate': 'expiry',
            'Strike': 'strike', 'StrikePrice': 'strike',
            'Open': 'open', 'High': 'high', 'Low': 'low', 'Close': 'close', 'Volume': 'volume', 'Vol': 'volume'
        }
        df.rename(columns=col_mapping, inplace=True)
        
        # Datetime parsing
        if 'timestamp' in df.columns:
            df['timestamp'] = pd.to_datetime(df['timestamp'])
        if 'expiry' in df.columns:
            df['expiry'] = pd.to_datetime(df['expiry'])
            
        # Fast indexing
        if 'timestamp' in df.columns:
            df.set_index('timestamp', inplace=True)
            df.sort_index(inplace=True)
            
        self.data = df
        print("CSV Data loaded successfully.")

    def load_data(self, start_date: datetime, end_date: datetime, symbol: str) -> pd.DataFrame:
        if self.data.empty: return pd.DataFrame()
        
        # Slice by date and symbol
        mask = (self.data.index >= start_date) & (self.data.index <= end_date) & (self.data['symbol'] == symbol)
        return self.data.loc[mask]

    def get_option_chain(self, current_time: datetime, symbol: str) -> pd.DataFrame:
        if self.data.empty: return pd.DataFrame()
        
        if current_time in self.data.index:
            slice_df = self.data.loc[[current_time]]
            mask = (slice_df['symbol'] == symbol) & (slice_df['instrument_type'].isin(['CE', 'PE']))
            return slice_df[mask].reset_index()
            
        return pd.DataFrame()

    def get_spot_price(self, current_time: datetime, symbol: str) -> float:
        if self.data.empty: return 0.0
        
        if current_time in self.data.index:
            slice_df = self.data.loc[[current_time]]
            mask = (slice_df['symbol'] == symbol) & (slice_df['instrument_type'] == 'SPOT')
            match = slice_df[mask]
            if not match.empty:
                return float(match.iloc[0]['close'])
        return 0.0
