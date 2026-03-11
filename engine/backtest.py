import pandas as pd
from datetime import datetime
from typing import List, Dict, Type

from data.loader import BaseDataLoader
from data.instrument import InstrumentMaster
from engine.costs import TransactionCostCalculator
from engine.slippage import SlippageModel
from engine.position import Position
from engine.margin import MarginCalculator
from strategies.base import BaseStrategy
import logging

logger = logging.getLogger(__name__)

class BacktestEngine:
    """
    Core execution engine for backtesting strategies bar-by-bar.
    """
    def __init__(self, 
                 data_loader: BaseDataLoader,
                 strategy_class: Type['BaseStrategy'],
                 strategy_params: dict,
                 start_date: datetime,
                 end_date: datetime,
                 initial_capital: float = 1000000.0,
                 transaction_costs: bool = True,
                 slippage_model: SlippageModel = None,
                 risk_free_rate: float = 0.07):
        
        self.data_loader = data_loader
        self.start_date = start_date
        self.end_date = end_date
        
        self.initial_capital = initial_capital
        self.current_capital = initial_capital
        
        # State
        self.positions: List[Position] = []
        self.trade_log = []
        self.equity_curve = []
        self.strategy_log = []
        
        self.costs_calc = TransactionCostCalculator() if transaction_costs else None
        self.slippage = slippage_model if slippage_model else SlippageModel("zero", 0)
        self.margin_calc = MarginCalculator()
        self.instrument_master = InstrumentMaster()
        self.risk_free_rate = risk_free_rate
        
        # Time Management
        self.current_time = start_date
        self.current_spot_price = 0.0

        self.strategy = strategy_class(self, **strategy_params)

    def log(self, message: str):
        """Records a strategy decision message for display in the UI."""
        self.strategy_log.append(message)

    def run(self, progress_callback=None):
        """Runs the bar-by-bar execution loop."""
        logger.info(f"Starting backtest from {self.start_date.date()} to {self.end_date.date()} for {self.strategy.symbol}...")
        
        # Use the data loader to fetch only the unique timestamps to iterate over
        # This avoids loading millions of rows into a single DataFrame at once.
        timestamps = self.data_loader.get_trading_timestamps(self.start_date, self.end_date, self.strategy.symbol)
        
        if not timestamps:
            logger.warning("No data found for the date range.")
            return
            
        logger.info("Preparing data for fast lookup...")
        self.data_loader.prepare_for_backtest(self.start_date, self.end_date, self.strategy.symbol)
            
        total_steps = len(timestamps)
        
        for i, ts in enumerate(timestamps):
            if progress_callback and i % 100 == 0:
                progress_callback(i, total_steps, "Executing Strategy Bar-by-Bar")

            self.current_time = ts
            self.current_spot_price = self.data_loader.get_spot_price(ts, self.strategy.symbol)

            # 1. Update live MTM of open positions
            self._update_open_positions()

            # 2. Check for SL / Target hits
            self._check_sl_target()

            # 3. Get Option Chain Snapshot
            current_chain = self.data_loader.get_option_chain(ts, self.strategy.symbol)

            # 4. Give control to Strategy for entry/exit logic
            self.strategy.on_bar(ts, self.current_spot_price, current_chain)

            # 5. Record Equity at EOD — last bar of each trading day.
            # Zerodha data ends at 15:29; Dummy data ends at 15:30.
            # Detect "last bar of day" so we always record exactly once per day.
            next_ts = timestamps[i + 1] if i + 1 < len(timestamps) else None
            is_last_bar_of_day = (
                ts.hour == 15 and ts.minute >= 29 and
                (next_ts is None or next_ts.date() != ts.date())
            )
            if is_last_bar_of_day:
                self._record_equity()
                
        # End of backtest - force close all open positions
        self._force_close_all()
        logger.info("Backtest completed.")

    def _update_open_positions(self):
        # We need the current premium for open legs to calculate MTM
        for p in self.positions:
            if p.is_open:
                current_price = self.data_loader.get_option_premium(
                    self.current_time, self.strategy.symbol, p.strike, p.instrument_type, p.expiry
                )
                if current_price > 0:
                    p.update_mtm(current_price)

    def _check_sl_target(self):
        active_positions = [p for p in self.positions if p.is_open]
        for p in active_positions:
            hit = p.check_sl_target()
            if hit:
                # We execute at the SL/Target price + Slippage
                exec_price = p.sl_price if hit == 'SL' else p.target_price
                
                # Apply slippage on exit
                # If we bought to enter, we sell to exit
                exit_action = 'SELL' if p.action == 'BUY' else 'BUY'
                final_exec_price = self.slippage.apply(exit_action, exec_price)
                
                self.close_position(p, final_exec_price, f"{hit} Hit")

    def execute_order(self, symbol: str, instrument_type: str, action: str, 
                      strike: float, expiry: datetime, price: float, lots: int = 1,
                      sl_price: float = None, target_price: float = None) -> Position:
        """
        Executes an entry order. applies slippage and creates a Position.
        Checks for available capital/margin.
        """
        # Calculate actual qty
        lot_size = self.instrument_master.get_lot_size(symbol, self.current_time)
        qty = lots * lot_size
        
        final_price = self.slippage.apply(action, price)
        
        # ── Margin Check ──
        # Temporarily create the position to check total margin needed
        temp_pos = Position(
            symbol=symbol, instrument_type=instrument_type, strike=strike,
            expiry=expiry, action=action.upper(), qty=qty,
            entry_price=final_price, entry_time=self.current_time,
            current_price=final_price, entry_costs=0.0
        )
        
        all_active = [p for p in self.positions if p.is_open] + [temp_pos]
        total_margin_req = self.margin_calc.estimate_strategy_margin(all_active, lot_size)
        
        if total_margin_req > self.initial_capital:
            logger.warning(f"Order REJECTED: Insufficient Margin. Needed: ₹{total_margin_req:,.2f}, Available Capital: ₹{self.initial_capital:,.2f}")
            self.log(f"[{self.current_time:%H:%M}] REJECTED {action} {symbol} {strike} - Insufficient Margin (Req: ₹{total_margin_req:,.0f})")
            return None

        entry_costs = 0.0
        if self.costs_calc:
            entry_costs = self.costs_calc.calculate_trade_cost(action, final_price, qty)
            
        pos = Position(
            symbol=symbol,
            instrument_type=instrument_type,
            strike=strike,
            expiry=expiry,
            action=action.upper(),
            qty=qty,
            entry_price=final_price,
            entry_time=self.current_time,
            current_price=final_price,
            entry_costs=entry_costs,
            sl_price=sl_price,
            target_price=target_price
        )
        self.positions.append(pos)
        return pos

    def close_position(self, position: Position, exit_price: float, reason: str = "Strategy Exit"):
        """Closes an open position, realizes PnL, logs trade."""
        if not position.is_open:
            return
            
        exit_action = 'SELL' if position.action == 'BUY' else 'BUY'
        final_exit_price = self.slippage.apply(exit_action, exit_price)
        
        exit_costs = 0.0
        if self.costs_calc:
            exit_costs = self.costs_calc.calculate_trade_cost(exit_action, final_exit_price, position.qty)
            
        position.close_position(final_exit_price, self.current_time, exit_costs)
        
        # Realize capital change
        self.current_capital += position.realized_pnl
        
        self.trade_log.append({
            'symbol': position.symbol,
            'type': position.instrument_type,
            'strike': position.strike,
            'expiry': position.expiry,
            'action': position.action,
            'qty': position.qty,
            'entry_time': position.entry_time,
            'entry_price': position.entry_price,
            'exit_time': position.exit_time,
            'exit_price': position.exit_price,
            'sl': position.sl_price,
            'realized_pnl': position.realized_pnl,
            'min_mtm': position.min_mtm,
            'max_mtm': position.max_mtm,
            'reason': reason
        })

    def _record_equity(self):
        """Records the Daily EOD Equity curve."""
        open_mtm = sum(p.mtm for p in self.positions if p.is_open)
        lot_size = self.instrument_master.get_lot_size(self.strategy.symbol, self.current_time)
        margin_used = self.margin_calc.estimate_strategy_margin([p for p in self.positions if p.is_open], lot_size)
        
        self.equity_curve.append({
            'date': self.current_time.date(),
            'capital': self.current_capital,
            'floating_mtm': open_mtm,
            'total_equity': self.current_capital + open_mtm,
            'margin_utilized': margin_used,
            'spot_price': self.current_spot_price
        })

    def _force_close_all(self):
        """Closes any remaining open positions at the end of backtest."""
        chain = self.data_loader.get_option_chain(self.current_time, self.strategy.symbol)
        
        for p in self.positions:
            if p.is_open:
                match = chain[(chain['strike'] == p.strike) & 
                              (chain['instrument_type'] == p.instrument_type) & 
                              (chain['expiry'] == p.expiry)]
                current_price = float(match.iloc[0]['close']) if not match.empty else p.current_price
                self.close_position(p, current_price, "End of Backtest")

    def get_results(self) -> dict:
        """Returns backtest metrics and logs."""
        trades_df = pd.DataFrame(self.trade_log)
        equity_df = pd.DataFrame(self.equity_curve)
        
        # ── Hierarchical Reporting ──
        # Group trades by entry_time to identify strategy sessions (works for intraday)
        hierarchical_rows = []
        if not trades_df.empty:
            # Sort by entry_time
            trades_df = trades_df.sort_values(by='entry_time')
            
            from datetime import timedelta
            # Group by sessions within a short window (e.g., 2 minutes)
            session_id = 0
            trades_df['session'] = (trades_df['entry_time'].diff() > timedelta(minutes=2)).cumsum()
            
            for sid, group in trades_df.groupby('session'):
                session_id += 1
                session_pnl = group['realized_pnl'].sum()
                session_min_mtm = group['min_mtm'].sum()
                session_max_mtm = group['max_mtm'].sum()
                session_time = group['entry_time'].min()
                
                # Add individual legs
                for i, (_, row) in enumerate(group.iterrows()):
                    leg_data = row.to_dict()
                    leg_data['Trade #'] = f"{session_id}.{i+1}"
                    hierarchical_rows.append(leg_data)
                
                # Add Summary Row
                hierarchical_rows.append({
                    'Trade #': f"[{session_id}] SUMMARY",
                    'symbol': group.iloc[0]['symbol'],
                    'entry_time': session_time,
                    'realized_pnl': session_pnl,
                    'min_mtm': session_min_mtm,
                    'max_mtm': session_max_mtm,
                    'reason': 'Strategy Level'
                })

        if not hierarchical_rows:
            formatted_df = pd.DataFrame()
        else:
            formatted_df = pd.DataFrame(hierarchical_rows)

        # Standard metrics calculation... (rest of the logic remains same)
        if not equity_df.empty:
            peak = equity_df['total_equity'].cummax()
            drawdown = (equity_df['total_equity'] - peak) / peak
            max_drawdown = drawdown.min()
            final_equity = equity_df['total_equity'].iloc[-1]
            total_return = (final_equity - self.initial_capital) / self.initial_capital
        else:
            max_drawdown = 0
            final_equity = self.initial_capital
            total_return = 0

        win_rate = 0
        expectancy = 0
        if not trades_df.empty:
            wins = trades_df[trades_df['realized_pnl'] > 0]
            losses = trades_df[trades_df['realized_pnl'] <= 0]
            win_rate = len(wins) / len(trades_df)
            avg_win = wins['realized_pnl'].mean() if not wins.empty else 0
            avg_loss = abs(losses['realized_pnl'].mean()) if not losses.empty else 0
            expectancy = (win_rate * avg_win) - ((1 - win_rate) * avg_loss)

        sharpe_ratio = 0
        cagr = 0
        if not equity_df.empty and len(equity_df) > 1:
            equity_df['daily_return'] = equity_df['total_equity'].pct_change()
            daily_vol = equity_df['daily_return'].std()
            if daily_vol > 0:
                sharpe_ratio = (equity_df['daily_return'].mean() / daily_vol) * (252 ** 0.5)
            days = (self.end_date - self.start_date).days
            if days > 0:
                cagr = ((final_equity / self.initial_capital) ** (365.0 / days)) - 1
                
        return {
            'metrics': {
                'initial_capital': self.initial_capital,
                'final_equity': final_equity,
                'total_return_%': total_return * 100,
                'cagr_%': cagr * 100,
                'max_drawdown_%': max_drawdown * 100,
                'sharpe_ratio': sharpe_ratio,
                'win_rate_%': win_rate * 100,
                'expectancy_rs': expectancy,
                'total_trades': len(trades_df)
            },
            'trades': trades_df,
            'formatted_report': formatted_df,
            'equity_curve': equity_df,
            'strategy_log': self.strategy_log
        }
