from abc import ABC, abstractmethod
import pandas as pd
from datetime import datetime
from typing import Dict, Any, List

class BaseDataLoader(ABC):
    """
    Abstract base class for loading historical options data.
    Different vendors (TrueData, Zerodha, pseudo-dummy) should implement this.
    """
    
    @abstractmethod
    def load_data(self, start_date: datetime, end_date: datetime, symbol: str) -> pd.DataFrame:
        """
        Loads the historical data for the given date range.
        
        Returns a DataFrame with at least the following columns:
        ['timestamp', 'symbol', 'instrument_type', 'expiry', 'strike', 'open', 'high', 'low', 'close', 'volume']
        instrument_type can be 'FUT', 'CE', 'PE', 'SPOT'
        """
        pass
    
    @abstractmethod
    def get_trading_timestamps(self, start_date: datetime, end_date: datetime, symbol: str) -> List[datetime]:
        """Returns a list of all trading minute timestamps in the range."""
        raise NotImplementedError

    def prepare_for_backtest(self, start_date: datetime, end_date: datetime, symbol: str):
        """
        Optional hook to allow data loaders to parse the loaded data slice into an
        in-memory dictionary or fast-lookup structure for O(1) retrieval during the minute loop.
        """
        pass
    
    @abstractmethod
    def get_option_chain(self, current_time: datetime, symbol: str) -> pd.DataFrame:
        """
        Returns the snapshot of the entire option chain at a specific minute.
        """
        pass

    @abstractmethod
    def get_spot_price(self, current_time: datetime, symbol: str) -> float:
        """
        Returns the spot index price at a specific minute.
        """
        pass

    @abstractmethod
    def get_availability_info(self, start_date: datetime, end_date: datetime, symbol: str) -> Dict:
        """
        Checks how much data is already available for the given range.
        Returns dict with keys:
          status        : 'Full' | 'Partial' | 'Missing' | 'No Trading Days'
          percent       : float 0-100
          missing_count : int
          total_count   : int
          missing_days  : list of {"date": "YYYY-MM-DD", "reason": str}
          available_days: list of "YYYY-MM-DD" strings
        """
        pass

    @abstractmethod
    def reset_data(self, symbol: str = None):
        """
        Resets/deletes persisted data. If symbol is provided, only reset that symbol's data.
        If None, reset all data for this provider.
        """
        pass

