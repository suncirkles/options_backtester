import math

class SlippageModel:
    """
    Calculates execution slippage based on instrument type and trading style.
    """
    def __init__(self, mode: str = "percentage", value: float = 0.0):
        """
        mode: 
          - "percentage" -> slippage as % of entry price (e.g., 0.005 for 0.5%)
          - "fixed_points" -> fixed points slippage per leg
          - "zero" -> no slippage
        value: The numerical value for the mode.
        """
        self.mode = mode
        self.value = value

    def apply(self, action: str, price: float) -> float:
        """
        Returns the slippage-adjusted execution price.
        If Buying, you pay a slightly higher price.
        If Selling, you receive a slightly lower price.
        """
        if self.mode == "zero":
            return price
            
        slippage_amt = 0.0
        
        if self.mode == "percentage":
            slippage_amt = price * self.value
        elif self.mode == "fixed_points":
            slippage_amt = self.value

        if action.upper() == 'BUY':
            return price + slippage_amt
        else: # SELL
            return max(0.05, price - slippage_amt) # Option price can't go below tick size
