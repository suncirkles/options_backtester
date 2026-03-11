import logging

logger = logging.getLogger(__name__)

class MarginCalculator:
    """
    Estimates margin required for options strategies to calculate ROI accurately.
    In Indian markets, naked selling requires high margin (e.g., ~1L for Nifty/BankNifty).
    Hedged strategies (like Iron Condor) receive margin benefits.
    """
    
    def __init__(self):
        # Basic flat estimations per lot for the base instrument mapping
        # These are conservative approximations for backtesting purposes
        self.naked_short_margin = {
            "NIFTY": 100000,
            "BANKNIFTY": 85000,
            "FINNIFTY": 70000,
            "MIDCPNIFTY": 75000,
            "SENSEX": 60000,
            "BANKEX": 65000
        }
        
        # Average margin benefit when short leg is hedged by a long leg
        self.hedge_benefit_multiplier = 0.35 # i.e. drops to ~35k from 100k
        
        # Margin needed just to buy an option is the premium paid, calculated dynamically
        
    def estimate_strategy_margin(self, positions: list, lot_size: int = 1) -> float:
        """
        Estimates total margin blocked by a list of active Position objects.
        Simple heuristic:
        1. Identify naked shorts and hedged shorts.
        2. Longs only require premium paid.
        """
        if not positions:
            return 0.0
            
        total_margin = 0.0
        symbol = positions[0].symbol
        # base_short_margin is per lot, so we multiply by (qty / lot_size)
        base_short_margin = self.naked_short_margin.get(symbol, 100000)
        
        long_calls = []
        short_calls = []
        long_puts = []
        short_puts = []
        
        for p in positions:
            if not p.is_open:
                continue
                
            if p.instrument_type == 'CE':
                if p.action == 'BUY': long_calls.append(p)
                else: short_calls.append(p)
            elif p.instrument_type == 'PE':
                if p.action == 'BUY': long_puts.append(p)
                else: short_puts.append(p)
                
            # Add premium paid for longs
            if p.action == 'BUY':
                total_margin += p.entry_price * p.qty
                
        # Calculate Call side margin
        for sc in short_calls:
            lots = sc.qty / lot_size
            # Check if there's a long call further OTM acting as a hedge
            is_hedged = any(lc.strike > sc.strike for lc in long_calls)
            
            if is_hedged:
                total_margin += (base_short_margin * self.hedge_benefit_multiplier) * lots
            else:
                total_margin += base_short_margin * lots
                
        # Calculate Put side margin
        for sp in short_puts:
            lots = sp.qty / lot_size
            # Hedged if there's a long put further OTM (lower strike)
            is_hedged = any(lp.strike < sp.strike for lp in long_puts)
            
            if is_hedged:
                total_margin += (base_short_margin * self.hedge_benefit_multiplier) * lots
            else:
                total_margin += base_short_margin * lots
                
        return total_margin
