from datetime import datetime, time
import pandas as pd
from strategies.base import BaseStrategy


class ShortStraddle920(BaseStrategy):
    """
    Classic Intraday 9:20 AM Short Straddle.
    - Entry: 9:20 AM — Sell ATM CE and PE
    - SL: Individual leg stop loss (% of premium)
    - Exit: 3:15 PM square-off or SL hit
    """

    def __init__(self, engine, symbol: str = "BANKNIFTY", sl_percent: float = 0.25, qty_lots: int = 1,
                 entry_time: str = "09:20", exit_time: str = "15:15"):
        super().__init__(engine, symbol, entry_time, exit_time)
        self.sl_percent = sl_percent
        self.qty_lots = qty_lots
        self.traded_today = False
        self.ce_leg = None
        self.ce_leg = None
        self.pe_leg = None
        self.session_count = 0
        self.session_logged = False

    def on_bar(self, timestamp: datetime, spot_price: float, option_chain: pd.DataFrame):
        current_time = timestamp.time()

        if current_time == time(9, 15):
            self.traded_today = False
            self.ce_leg = None
            self.pe_leg = None
            self.session_logged = False

        if current_time >= self.entry_time and not self.traded_today:
            if option_chain.empty:
                self.logger.info(f"[{timestamp:%Y-%m-%d %H:%M}] Option chain empty at {self.entry_time} — no entry")
            else:
                self._enter_straddle(timestamp, spot_price, option_chain)
            self.traded_today = True

        if current_time >= self.exit_time:
            if self.ce_leg and self.ce_leg.is_open:
                self.logger.info(f"[{timestamp:%Y-%m-%d %H:%M}] Exit time square-off CE {self.ce_leg.strike}")
                self.engine.close_position(self.ce_leg, self.ce_leg.current_price, "Time Exit")
            if self.pe_leg and self.pe_leg.is_open:
                self.logger.info(f"[{timestamp:%Y-%m-%d %H:%M}] Exit time square-off PE {self.pe_leg.strike}")
                self.engine.close_position(self.pe_leg, self.pe_leg.current_price, "Time Exit")
        
        # Check if session is over and log P&L once
        if self.traded_today and not self.session_logged:
            ce_closed = not self.ce_leg or not self.ce_leg.is_open
            pe_closed = not self.pe_leg or not self.pe_leg.is_open
            if ce_closed and pe_closed:
                total_pnl = (self.ce_leg.realized_pnl if self.ce_leg else 0) + (self.pe_leg.realized_pnl if self.pe_leg else 0)
                self.engine.log(f"[{self.session_count}] Strategy level P&L: ₹{total_pnl:,.2f}")
                self.session_logged = True

    def _enter_straddle(self, timestamp: datetime, spot_price: float, option_chain: pd.DataFrame):
        atm_strike = self.get_atm_strike(spot_price)
        closest_expiry = option_chain['expiry'].min()

        atm_options = option_chain[
            (option_chain['strike'] == atm_strike) &
            (option_chain['expiry'] == closest_expiry)
        ]

        ce_row = atm_options[atm_options['instrument_type'] == 'CE']
        pe_row = atm_options[atm_options['instrument_type'] == 'PE']

        if ce_row.empty or pe_row.empty:
            available = sorted(option_chain[option_chain['expiry'] == closest_expiry]['strike'].unique())
            self.logger.warning(
                f"[{timestamp:%Y-%m-%d %H:%M}] ATM strike {atm_strike} not in chain for expiry "
                f"{pd.to_datetime(closest_expiry).date()} "
                f"(chain range {min(available) if available else 'N/A'}–{max(available) if available else 'N/A'}) — skip"
            )
            return

        ce_premium = float(ce_row.iloc[0]['close'])
        pe_premium = float(pe_row.iloc[0]['close'])
        ce_sl = ce_premium * (1 + self.sl_percent)
        pe_sl = pe_premium * (1 + self.sl_percent)

        self.logger.info(
            f"[{timestamp:%Y-%m-%d %H:%M}] ENTER Straddle | {self.symbol} | Spot={spot_price:.0f} ATM={atm_strike} "
            f"Expiry={pd.to_datetime(closest_expiry).date()} | "
            f"Sell CE {atm_strike}@{ce_premium:.1f} SL={ce_sl:.1f} | Sell PE {atm_strike}@{pe_premium:.1f} SL={pe_sl:.1f}"
        )

        self.ce_leg = self.engine.execute_order(
            symbol=self.symbol, instrument_type='CE', action='SELL',
            strike=atm_strike, expiry=closest_expiry, price=ce_premium,
            lots=self.qty_lots, sl_price=ce_sl
        )
        self.pe_leg = self.engine.execute_order(
            symbol=self.symbol, instrument_type='PE', action='SELL',
            strike=atm_strike, expiry=closest_expiry, price=pe_premium,
            lots=self.qty_lots, sl_price=pe_sl
        )
        
        # Log entry to engine log using numbering
        if self.ce_leg and self.pe_leg:
            self.session_count += 1
            idx = self.session_count
            self.engine.log(f"[{idx}] Strategy Entry: {self.symbol} Straddle ATM {atm_strike} @ {timestamp:%H:%M}")
            self.engine.log(f"[{idx}.1] CE SELL {atm_strike} @ {self.ce_leg.entry_price:.1f}")
            self.engine.log(f"[{idx}.2] PE SELL {atm_strike} @ {self.pe_leg.entry_price:.1f}")
