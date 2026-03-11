from dataclasses import dataclass
from datetime import datetime
import logging

logger = logging.getLogger(__name__)
from typing import Optional

@dataclass
class Position:
    """
    Represents a single traded leg (e.g., a Short Call option position).
    Tracks entry, exit, PnL, and live MTM state.
    """
    symbol: str
    instrument_type: str # CE, PE, FUT
    strike: float
    expiry: datetime
    action: str # BUY or SELL
    qty: int
    entry_price: float
    entry_time: datetime
    
    # Live tracking
    current_price: float = 0.0
    mtm: float = 0.0
    min_mtm: float = 0.0
    max_mtm: float = 0.0
    
    # Exit tracking
    exit_price: Optional[float] = None
    exit_time: Optional[datetime] = None
    is_open: bool = True
    
    # PnL Tracking
    realized_pnl: float = 0.0
    entry_costs: float = 0.0
    exit_costs: float = 0.0
    
    # Order management
    sl_price: Optional[float] = None
    target_price: Optional[float] = None
    trail_sl_amount: Optional[float] = None

    def update_mtm(self, current_price: float):
        """Updates the current MTM based on side."""
        self.current_price = current_price
        if self.action == 'BUY':
            self.mtm = (self.current_price - self.entry_price) * self.qty
        else: # SELL
            self.mtm = (self.entry_price - self.current_price) * self.qty
            
        # Update min/max
        self.min_mtm = min(self.min_mtm, self.mtm)
        self.max_mtm = max(self.max_mtm, self.mtm)

    def close_position(self, exit_price: float, exit_time: datetime, exit_costs: float = 0.0):
        """Marks the position as closed and finalizes PNL."""
        self.exit_price = exit_price
        self.exit_time = exit_time
        self.exit_costs = exit_costs
        self.is_open = False
        
        # Final MTM becomes realized PnL
        self.update_mtm(exit_price)
        self.realized_pnl = self.mtm - self.entry_costs - self.exit_costs
        self.mtm = 0.0 # No more live MTM

    def check_sl_target(self) -> Optional[str]:
        """
        Checks if the current price breaches SL or Target.
        Returns 'SL' or 'TARGET' if hit, else None.
        """
        if self.action == 'BUY':
            if self.sl_price and self.current_price <= self.sl_price:
                return 'SL'
            if self.target_price and self.current_price >= self.target_price:
                return 'TARGET'
        else: # SELL
            # For short positions, lower price is better. SL is hit when price rises.
            if self.sl_price and self.current_price >= self.sl_price:
                return 'SL'
            if self.target_price and self.current_price <= self.target_price:
                return 'TARGET'
                
        return None
