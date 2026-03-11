import logging

logger = logging.getLogger(__name__)

class TransactionCostCalculator:
    """
    Calculates Indian Market (NSE) transaction costs for Options and Futures.
    Based on standard discount broker (e.g., Zerodha) rates as of 2024.
    """

    def __init__(self, is_options: bool = True):
        self.is_options = is_options
        
        # Standard Flat Brokerage
        self.brokerage_per_order = 20.0 
        
        # State GST
        self.gst_rate = 0.18 # 18% on (brokerage + SEBI + Exchange charges)

        if self.is_options:
            self.stt_sell_rate = 0.000625 # 0.0625% on sell side premium
            self.exchange_txn_charge = 0.0005 # 0.05% on premium
            self.sebi_charge = 0.000001 # 10 per crore
            self.stamp_duty_buy_rate = 0.00003 # 0.003% on buy side premium
        else:
            # Futures calculations
            self.stt_sell_rate = 0.000125 # 0.0125% on sell side
            self.exchange_txn_charge = 0.000019 # 0.0019%
            self.sebi_charge = 0.000001 # 10 per crore
            self.stamp_duty_buy_rate = 0.00002 # 0.002% on buy side

    def calculate_trade_cost(self, action: str, price: float, qty: int) -> float:
        """
        Calculates total taxes and charges for a single trade leg (buy or sell).
        action: 'BUY' or 'SELL'
        price: Trade execution price
        qty: Total quantity (lots * lot_size)
        """
        turnover = price * qty
        
        brokerage = self.brokerage_per_order

        # Exchange Transaction Charges
        exchange_charges = turnover * self.exchange_txn_charge
        
        # SEBI Turnover Charges
        sebi = turnover * self.sebi_charge
        
        # GST (18% on Brokerage + SEBI + Exchange charges)
        gst = (brokerage + exchange_charges + sebi) * self.gst_rate
        
        stt = 0.0
        stamp_duty = 0.0
        
        if action.upper() == 'SELL':
            stt = turnover * self.stt_sell_rate
        elif action.upper() == 'BUY':
            stamp_duty = turnover * self.stamp_duty_buy_rate
            
        total_cost = brokerage + exchange_charges + sebi + gst + stt + stamp_duty
        
        return total_cost
