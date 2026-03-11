from abc import ABC, abstractmethod
from typing import Dict, Any, Optional
from datetime import datetime
import pandas as pd
import logging

class BaseStrategy(ABC):
    """
    Abstract interface for all algorithmic trading strategies.
    Provides utility methods to interact with the BacktestEngine.
    """
    
    def __init__(self, engine, symbol: str = "BANKNIFTY", entry_time: str = "09:20", exit_time: str = "15:15"):
        self.engine = engine
        self.symbol = symbol
        self.logger = logging.getLogger(self.__class__.__name__)
        
        # Convert string times to time objects
        from datetime import datetime
        self.entry_time = datetime.strptime(entry_time, "%H:%M").time()
        self.exit_time = datetime.strptime(exit_time, "%H:%M").time()

    @abstractmethod
    def on_bar(self, timestamp: datetime, spot_price: float, option_chain: pd.DataFrame):
        """
        Called every minute (or bar interval).
        This is where the strategy's logic for Entry, Exit, and SL adjustments goes.
        """
        pass

    def get_closest_strike(self, target_price: float, option_chain: pd.DataFrame, instrument_type: str = 'CE') -> Optional[float]:
        """Finds the strike price whose premium is closest to a target premium."""
        filtered = option_chain[option_chain['instrument_type'] == instrument_type]
        if filtered.empty: return None
        
        # We find the row with min absolute difference
        differences = (filtered['close'] - target_price).abs()
        closest_idx = differences.idxmin()
        return filtered.loc[closest_idx, 'strike']

    def get_atm_strike(self, spot_price: float) -> float:
        """Calculates ATM strike based on rounding."""
        step = 100 if self.symbol == "BANKNIFTY" else 50
        return round(spot_price / step) * step
        
    def get_strike_by_delta(self, target_delta: float, option_chain: pd.DataFrame, greeks_calc, dte_days: float, implied_vol: float = 0.15) -> Optional[float]:
        """Finds strike closest to a specific Delta using the Greeks calculator."""
        # Simplified for demonstration. In reality, requires Black-Scholes inversion or scanning.
        pass
