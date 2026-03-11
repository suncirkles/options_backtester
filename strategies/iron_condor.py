from datetime import datetime, time
import pandas as pd
from strategies.base import BaseStrategy
from engine.position import Position


class IronCondorPositional(BaseStrategy):
    """
    Positional Iron Condor.
    - Entry: At user-defined entry_time when no active legs, on a specific DTE
    - Legs: Short OTM CE/PE + Long further OTM CE/PE (hedge)
    - SL: Strategy-level max MTM loss %
    - Target: Strategy-level target profit %
    - Exit: Target/SL hit, or expiry-day square-off at exit_time
    """

    def __init__(self, engine, symbol: str = "BANKNIFTY", dte: int = 7,
                 expiry_type: str = "Weekly", target_pct: float = 0.05,
                 sl_pct: float = 0.10, qty_lots: int = 1,
                 entry_time: str = "09:20", exit_time: str = "15:15"):
        super().__init__(engine, symbol, entry_time, exit_time)
        self.dte = dte
        self.expiry_type = expiry_type.upper().replace(" ", "_")
        self.target_pct = target_pct
        self.sl_pct = sl_pct
        self.qty_lots = qty_lots

        self.is_entered = False
        self.legs = [] # List[Position]
        self.session_count = 0
        self.session_logged = False

    def on_bar(self, timestamp: datetime, spot_price: float, option_chain: pd.DataFrame):
        if option_chain.empty:
            return

        current_time = timestamp.time()

        if self.is_entered:
            # Check strategy level target/SL
            total_premium_entry = sum(p.entry_price * (1 if p.action == 'BUY' else -1) for p in self.legs)
            total_current_value = sum(p.current_price * (1 if p.action == 'BUY' else -1) for p in self.legs)

            # For short IC, total_premium_entry will be negative (net credit)
            net_profit_per_share = -(total_current_value - total_premium_entry)
            pnl_pct = net_profit_per_share / abs(total_premium_entry) if total_premium_entry != 0 else 0

            if pnl_pct >= self.target_pct or pnl_pct <= -self.sl_pct:
                reason = "Target Hit" if pnl_pct >= self.target_pct else "SL Hit"
                self.logger.info(f"[{timestamp:%Y-%m-%d %H:%M}] Strategy {reason} ({pnl_pct:.1%}). Closing all legs.")
                self._square_off_all(reason)
                return

            active_expiry = self.legs[0].expiry
            active_expiry_date = pd.to_datetime(active_expiry).date()
            if timestamp.date() == active_expiry_date and current_time >= self.exit_time:
                self.logger.info(f"[{timestamp:%Y-%m-%d %H:%M}] Expiry day square-off (expiry {active_expiry_date})")
                self._square_off_all("Expiry Day Square-Off")
                return

        # ── Entry check ──
        if not self.is_entered and current_time >= self.entry_time:
            # For positional, we might only want to enter on a specific DTE or once per backtest
            # Here we follow the DTE logic
            self._try_enter_condor(timestamp, spot_price, option_chain)

    def _try_enter_condor(self, timestamp: datetime, spot_price: float, option_chain: pd.DataFrame):
        expiries = sorted(option_chain['expiry'].unique())
        if not expiries: return

        target_expiry = None
        if self.expiry_type in ("WEEKLY", "NEXT_WEEKLY"):
            valid = []
            for e in expiries:
                dte = (pd.to_datetime(e).date() - timestamp.date()).days
                if dte >= self.dte:
                    valid.append(e)
            if self.expiry_type == "NEXT_WEEKLY":
                target_expiry = valid[1] if len(valid) > 1 else valid[0] if valid else None
            else:
                target_expiry = valid[0] if valid else None
        elif self.expiry_type == "MONTHLY":
            for e in expiries:
                dte = (pd.to_datetime(e).date() - timestamp.date()).days
                if dte >= self.dte and self.engine.instrument_master.is_monthly_expiry(self.symbol, pd.to_datetime(e)):
                    target_expiry = e
                    break

        if not target_expiry:
            return

        atm_strike = self.get_atm_strike(spot_price)
        strike_step = 100 if self.symbol in ("BANKNIFTY", "SENSEX", "BANKEX") else 50

        short_distance = 1000
        hedge_distance = 500

        short_ce_strike = atm_strike + short_distance
        long_ce_strike  = short_ce_strike + hedge_distance
        short_pe_strike = atm_strike - short_distance
        long_pe_strike  = short_pe_strike - hedge_distance

        chain = option_chain[option_chain['expiry'] == target_expiry]
        
        def _get_prem(strike, itype):
            row = chain[(chain['strike'] == strike) & (chain['instrument_type'] == itype)]
            return float(row.iloc[0]['close']) if not row.empty else None

        premiums = {
            'short_ce': _get_prem(short_ce_strike, 'CE'),
            'long_ce':  _get_prem(long_ce_strike,  'CE'),
            'short_pe': _get_prem(short_pe_strike, 'PE'),
            'long_pe':  _get_prem(long_pe_strike,  'PE'),
        }

        if any(v is None for v in premiums.values()):
            return

        # Execution
        l1 = self.engine.execute_order(self.symbol, 'PE', 'BUY',  long_pe_strike,  target_expiry, premiums['long_pe'],  self.qty_lots)
        l2 = self.engine.execute_order(self.symbol, 'PE', 'SELL', short_pe_strike, target_expiry, premiums['short_pe'], self.qty_lots)
        l3 = self.engine.execute_order(self.symbol, 'CE', 'SELL', short_ce_strike, target_expiry, premiums['short_ce'], self.qty_lots)
        l4 = self.engine.execute_order(self.symbol, 'CE', 'BUY',  long_ce_strike,  target_expiry, premiums['long_ce'],  self.qty_lots)

        self.legs = [l for l in [l1, l2, l3, l4] if l is not None]
        if len(self.legs) == 4:
            self.is_entered = True
            self.session_count += 1
            idx = self.session_count
            self.session_logged = False
            self.engine.log(f"[{idx}] Strategy Entry: {self.symbol} Iron Condor @ {timestamp:%H:%M}")
            self.engine.log(f"[{idx}.1] PE BUY {long_pe_strike} @ {l1.entry_price:.1f}")
            self.engine.log(f"[{idx}.2] PE SELL {short_pe_strike} @ {l2.entry_price:.1f}")
            self.engine.log(f"[{idx}.3] CE SELL {short_ce_strike} @ {l3.entry_price:.1f}")
            self.engine.log(f"[{idx}.4] CE BUY {long_ce_strike} @ {l4.entry_price:.1f}")

    def _square_off_all(self, reason: str):
        total_pnl = 0
        for leg in self.legs:
            if leg.is_open:
                self.engine.close_position(leg, leg.current_price, reason)
                total_pnl += leg.realized_pnl
        
        if not self.session_logged:
            self.engine.log(f"[{self.session_count}] Strategy level P&L: ₹{total_pnl:,.2f}")
            self.session_logged = True
            
        self.is_entered = False
        self.legs.clear()
