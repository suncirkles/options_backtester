import streamlit as st
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from datetime import datetime, timedelta
import sys, os
import logging
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from data.settings_manager import SettingsManager

# Initialize Settings
settings = SettingsManager()
_log_level_name = settings.get_setting('log_level', 'INFO')
_log_level = getattr(logging, _log_level_name.upper(), logging.INFO)

# ── Setup Global Logging ─────────────────────────────────────────────────────
logging.basicConfig(
    level=_log_level,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'streamlit.log'))
    ]
)
logger = logging.getLogger(__name__)
logger.info(f"Application started with Log Level: {_log_level_name}")

# ── Auto-load Zerodha credentials from .env or .env.example ──────────────────
def _load_env_file(path: str) -> dict:
    env = {}
    try:
        with open(path, encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith('#') or '=' not in line:
                    continue
                k, _, v = line.partition('=')
                env[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return env

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_env = _load_env_file(os.path.join(_ROOT, '.env')) or _load_env_file(os.path.join(_ROOT, '.env.example'))
_KITE_API_KEY      = _env.get('KITE_API_KEY', '')
_KITE_API_SECRET   = _env.get('KITE_API_SECRET', '')
_KITE_ACCESS_TOKEN = _env.get('KITE_ACCESS_TOKEN', '')

from data.dummy_gen import DummyDataLoader
from data.zerodha_loader import ZerodhaDataLoader
from engine.backtest import BacktestEngine
from strategies.straddle_920 import ShortStraddle920
from strategies.iron_condor import IronCondorPositional
from engine.costs import TransactionCostCalculator
from engine.slippage import SlippageModel

# Initialize app
st.set_page_config(page_title="India Options Backtester", layout="wide")

if 'data_loader' not in st.session_state:
    st.session_state.data_loader = None
if 'data_loaded' not in st.session_state:
    st.session_state.data_loaded = False

st.title("📈 Indian Options Strategy Backtester")
st.markdown("A highly accurate backtesting engine designed for the NSE, featuring dynamic expiries, lot sizes, transaction costs, and accurate execution modeling.")

# ═══════════════════════════════════════════════════════════════
# TABS
# ═══════════════════════════════════════════════════════════════

tab_data, tab_backtest, tab_settings = st.tabs(["📊 Data Management", "🚀 Backtesting", "⚙️ Settings"])

# ─────────────────────────────────────────────────────────────
# TAB 1: DATA MANAGEMENT
# ─────────────────────────────────────────────────────────────

with tab_data:
    st.header("Data Provider Configuration")
    
    col_provider, col_symbol = st.columns(2)
    
    with col_provider:
        provider = st.selectbox("Data Provider", ["Dummy Generator", "Zerodha Kite Connect"])
    
    with col_symbol:
        symbols = st.multiselect("Symbols", ["BANKNIFTY", "NIFTY", "FINNIFTY", "MIDCPNIFTY", "SENSEX", "BANKEX"], default=["BANKNIFTY"])
    
    col_start, col_end = st.columns(2)
    st_date = col_start.date_input("Start Date", datetime.now() - timedelta(days=30), key="data_start")
    ed_date = col_end.date_input("End Date", datetime.now(), key="data_end")
    
    # Zerodha-specific credentials
    if provider == "Zerodha Kite Connect":
        st.markdown("---")
        st.subheader("🔐 Zerodha API Credentials")
        st.caption("Get these from [kite.trade](https://kite.trade). Access token is valid for 24 hours.")
        zcol1, zcol2, zcol3 = st.columns(3)
        z_api_key = zcol1.text_input("API Key", value=_KITE_API_KEY, type="password")
        z_api_secret = zcol2.text_input("API Secret", value=_KITE_API_SECRET, type="password")
        z_access_token = zcol3.text_input("Access Token", value=_KITE_ACCESS_TOKEN, type="password")
        if _KITE_API_KEY:
            st.caption("✅ Credentials pre-loaded from `.env` / `.env.example`.")
    
    st.markdown("---")
    
    # Data Availability Check
    if symbols:
        current_selection = (provider, symbols[0], st_date, ed_date)
        if 'last_availability_check' not in st.session_state or st.session_state.last_availability_check != current_selection:
            start_dt = datetime.combine(st_date, datetime.min.time())
            end_dt = datetime.combine(ed_date, datetime.max.time())
            
            if provider == "Dummy Generator":
                loader = DummyDataLoader(start_date=start_dt, end_date=end_dt, symbol=symbols[0])
            else:
                loader = ZerodhaDataLoader(
                    start_date=start_dt, end_date=end_dt, symbol=symbols[0],
                    api_key=z_api_key if provider == "Zerodha Kite Connect" else '',
                    api_secret=z_api_secret if provider == "Zerodha Kite Connect" else '',
                    access_token=z_access_token if provider == "Zerodha Kite Connect" else ''
                )
            
            avail = loader.get_availability_info(start_dt, end_dt, symbols[0])
            st.session_state.avail_info = avail
            st.session_state.last_availability_check = current_selection
            st.session_state.data_loader = loader
            st.session_state.data_provider = provider
        
        avail = st.session_state.avail_info

        # Status display
        status_col, action_col = st.columns([2, 1])
        with status_col:
            if avail['status'] == "Full":
                st.success(f"✅ Data fully available for {symbols[0]} ({avail['total_count']} days) via **{provider}**.")
                st.session_state.data_loaded = True
            elif avail['status'] == "Partial":
                st.warning(f"⚠️ Partial data: {avail['percent']:.1f}% covered. "
                           f"{avail['total_count'] - avail['missing_count']} of {avail['total_count']} days available.")
                st.session_state.data_loaded = True   # allow backtest on available subset
            elif avail['status'] == "No Trading Days":
                st.info("No trading days in selected range.")
                st.session_state.data_loaded = False
            else:
                st.error(f"❌ No data found for selected range.")
                st.session_state.data_loaded = False

            # Missing days breakdown
            if avail.get('missing_days'):
                with st.expander(f"Show {avail['missing_count']} missing day(s)"):
                    df_missing = pd.DataFrame(avail['missing_days'])
                    df_missing['date'] = pd.to_datetime(df_missing['date'])
                    df_missing['Day'] = df_missing['date'].dt.strftime('%a')
                    df_missing = df_missing.rename(columns={'date': 'Date', 'reason': 'Reason'})
                    df_missing['Date'] = df_missing['Date'].dt.strftime('%Y-%m-%d')
                    st.dataframe(df_missing[['Date', 'Day', 'Reason']], use_container_width=True, hide_index=True)
                    if provider == "Zerodha Kite Connect":
                        st.caption("'Not Fetched' days may be unregistered market holidays (NSE/BSE close) "
                                   "or trading halts — Zerodha returned no data for those dates.")
        
        with action_col:
            # Generate / Fetch Button
            btn_label = "Generate Data 💾" if provider == "Dummy Generator" else "Fetch from Zerodha 📡"
            if st.button(btn_label, use_container_width=True, type="primary"):
                progress_bar = st.progress(0.0, text="Initializing...")
                
                def on_data_progress(current, total, phase_name):
                    pct = max(0.0, min(current / total, 1.0))
                    progress_bar.progress(pct, text=f"{phase_name}: {current}/{total}...")
                
                start_dt = datetime.combine(st_date, datetime.min.time())
                end_dt = datetime.combine(ed_date, datetime.max.time())
                
                if provider == "Dummy Generator":
                    loader = DummyDataLoader(start_date=start_dt, end_date=end_dt, symbol=symbols[0])
                else:
                    loader = ZerodhaDataLoader(
                        start_date=start_dt, end_date=end_dt, symbol=symbols[0],
                        api_key=z_api_key, api_secret=z_api_secret, access_token=z_access_token
                    )
                
                fetch_summary = []
                for i, sym in enumerate(symbols):
                    progress_bar.progress(i / max(len(symbols), 1), text=f"Processing {sym} ({i+1}/{len(symbols)})...")
                    result = loader.generate_data(sym, progress_callback=on_data_progress)
                    fetch_summary.append((sym, result))

                st.session_state.data_loader = loader
                st.session_state.data_provider = provider
                st.session_state.last_availability_check = None

                # Show per-symbol fetch results before rerun
                any_data = False
                for sym, res in fetch_summary:
                    if res.get("spot_bars", 0) > 0 or res.get("options_bars", 0) > 0:
                        any_data = True
                        progress_bar.progress(1.0, text=f"Fetch complete.")
                        st.success(f"**{sym}**: {res['spot_bars']} spot bars, {res['options_tokens_fetched']} option tokens ({res['options_bars']} bars)")
                    else:
                        progress_bar.progress(1.0, text="Fetch complete — no data returned.")
                        st.error(f"**{sym}**: No data was saved.")
                    for w in res.get("warnings", []):
                        st.warning(w)
                    for e in res.get("errors", []):
                        st.error(e)

                st.session_state.data_loaded = any_data
                st.rerun()
            
            # Reset Button
            if st.button("🗑️ Reset Data", use_container_width=True):
                start_dt = datetime.combine(st_date, datetime.min.time())
                end_dt = datetime.combine(ed_date, datetime.max.time())
                
                if provider == "Dummy Generator":
                    loader = DummyDataLoader(start_date=start_dt, end_date=end_dt, symbol=symbols[0])
                else:
                    loader = ZerodhaDataLoader(start_date=start_dt, end_date=end_dt, symbol=symbols[0])
                
                for sym in symbols:
                    loader.reset_data(sym)
                
                st.session_state.data_loaded = False
                st.session_state.last_availability_check = None
                st.success(f"Data reset for {', '.join(symbols)} ({provider}).")
                st.rerun()
    else:
        st.info("Select a symbol to check data availability.")

# ─────────────────────────────────────────────────────────────
# TAB 2: BACKTESTING
# ─────────────────────────────────────────────────────────────

with tab_backtest:
    st.header("Backtest Configuration")
    
    # Show active symbol
    bt_sym = symbols[0] if symbols else "BANKNIFTY"
    st.info(f"📍 Active Instrument: **{bt_sym}**")

    # ── Date range ───────────────────────────────────────────────
    st.subheader("Date Range")
    bt_col1, bt_col2 = st.columns(2)
    bt_start = bt_col1.date_input("Backtest Start", datetime.now() - timedelta(days=30), key="bt_start")
    bt_end   = bt_col2.date_input("Backtest End",   datetime.now() - timedelta(days=1),  key="bt_end")

    # Availability check for the selected backtest range
    bt_start_dt = datetime.combine(bt_start, datetime.min.time())
    bt_end_dt   = datetime.combine(bt_end,   datetime.max.time())

    bt_avail = None
    if st.session_state.data_loader is not None:
        loader_for_check = st.session_state.data_loader
        bt_sym = symbols[0] if symbols else "BANKNIFTY"
        bt_avail = loader_for_check.get_availability_info(bt_start_dt, bt_end_dt, bt_sym)

        if bt_avail['status'] == "Full":
            st.success(f"✅ Full data available for backtest period "
                       f"({bt_avail['total_count']} trading days).")
            bt_data_ok = True
        elif bt_avail['status'] == "Partial":
            avail_days = bt_avail['total_count'] - bt_avail['missing_count']
            st.warning(f"⚠️ Partial data: {avail_days} of {bt_avail['total_count']} days available "
                       f"({bt_avail['percent']:.1f}%). Backtest will run on available days only.")
            if bt_avail.get('missing_days'):
                with st.expander(f"Show {bt_avail['missing_count']} missing day(s)"):
                    df_bt_miss = pd.DataFrame(bt_avail['missing_days'])
                    df_bt_miss['date'] = pd.to_datetime(df_bt_miss['date'])
                    df_bt_miss['Day'] = df_bt_miss['date'].dt.strftime('%a')
                    df_bt_miss = df_bt_miss.rename(columns={'date': 'Date', 'reason': 'Reason'})
                    df_bt_miss['Date'] = df_bt_miss['Date'].dt.strftime('%Y-%m-%d')
                    st.dataframe(df_bt_miss[['Date', 'Day', 'Reason']], use_container_width=True, hide_index=True)
            bt_data_ok = True
        elif bt_avail['status'] == "No Trading Days":
            st.info("No trading days in selected backtest range.")
            bt_data_ok = False
        else:
            st.warning("⚠️ No data found for this backtest range. "
                       "The backtest will run but may produce no trades. "
                       "Fetch data first in the Data Management tab.")
            bt_data_ok = True  # allow run; engine will skip days with no data
    else:
        st.info("No data loaded yet. Go to the Data Management tab to generate or fetch data.")
        bt_data_ok = False

    st.markdown("---")

    # ── Execution Model ──────────────────────────────────────────
    col_exec1, col_exec2 = st.columns(2)
    with col_exec1:
        use_costs = st.checkbox("Include Transaction Costs (Brokerage, STT, etc.)", value=True)
    with col_exec2:
        slippage_type = st.selectbox("Slippage Type", ["None", "Fixed Points", "Percentage"])
    
    slippage_val = 0.0
    if slippage_type == "Fixed Points":
        slippage_val = st.number_input("Points per Leg", value=0.5, step=0.1)
    elif slippage_type == "Percentage":
        slippage_val = st.number_input("Percentage of Premium (%)", value=0.5, step=0.1) / 100
    
    # Strategy Selection
    st.subheader("Strategy")
    col_strat, col_qty = st.columns([3, 1])
    with col_strat:
        strategy_name = st.selectbox("Strategy Template", ["9:20 Short Straddle", "Positional Iron Condor"])
    with col_qty:
        qty = st.number_input("Quantity (Lots)", min_value=1, max_value=100, value=1)
    
    capital = st.number_input("Initial Capital (₹)", min_value=100000, max_value=10000000, value=1000000, step=100000)
    
    st.markdown("---")
    st.subheader("🕑 Execution Window")
    tcol1, tcol2 = st.columns(2)
    with tcol1:
        entry_time = st.time_input("Entry Time", datetime.strptime("09:20", "%H:%M").time(), help="Time to enter the strategy.")
    with tcol2:
        exit_time = st.time_input("Exit Time", datetime.strptime("15:15", "%H:%M").time(), help="Time to square off all positions.")

    # Market Hours Validation
    from datetime import time as dt_time
    market_open = dt_time(9, 15)
    market_close = dt_time(15, 30)
    
    time_error = None
    if entry_time < market_open or entry_time > market_close:
        time_error = "Entry time must be between 09:15 and 15:30."
    elif exit_time < market_open or exit_time > market_close:
        time_error = "Exit time must be between 09:15 and 15:30."
    elif entry_time >= exit_time:
        time_error = "Entry time must be before exit time."
    
    if time_error:
        st.error(f"❌ {time_error}")
        bt_data_ok = False

    params = {}
    if strategy_name == "9:20 Short Straddle":
        sl = st.number_input("Stop Loss % (Per Leg)", min_value=5, max_value=100, value=25)
        params = {
            'sl_percent': sl / 100, 
            'qty_lots': qty,
            'entry_time': entry_time.strftime("%H:%M"),
            'exit_time': exit_time.strftime("%H:%M")
        }
    else:
        ecol1, ecol2 = st.columns(2)
        with ecol1:
            expiry_type = st.selectbox("Expiry Type", ["Weekly", "Next Weekly", "Monthly"])
            dte = st.number_input("Entry DTE", min_value=1, max_value=14, value=4, help="Days to Expiry at entry.")
            # Distance parameters are currently hardcoded for v1.0 but could be added here
        with ecol2:
            target_pct = st.number_input("Strategy Target %", value=5, min_value=1, max_value=100) / 100
            sl_pct = st.number_input("Strategy SL %", value=10, min_value=1, max_value=100) / 100
        
        params = {
            'dte': dte, 'qty_lots': qty,
            'expiry_type': expiry_type,
            'target_pct': target_pct,
            'sl_pct': sl_pct,
            'entry_time': entry_time.strftime("%H:%M"),
            'exit_time': exit_time.strftime("%H:%M")
        }
    
    st.markdown("---")

    # Run Backtest Button
    if st.button("Run Backtest 🚀", type="primary", use_container_width=True, disabled=not bt_data_ok):
        progress_bar = st.progress(0.0, text="Initializing Backtest Pipeline...")

        def on_progress(current, total, phase_name):
            pct = max(0.0, min(current / total, 1.0))
            progress_bar.progress(pct, text=f"{phase_name}: {current}/{total} processing...")

        sm_type = "zero" if slippage_type == "None" else ("fixed_points" if slippage_type == "Fixed Points" else "percentage")
        sm = SlippageModel(sm_type, slippage_val)

        loader = st.session_state.data_loader
        strat_class = ShortStraddle920 if strategy_name == "9:20 Short Straddle" else IronCondorPositional
        bt_symbols = symbols if symbols else ["BANKNIFTY"]

        all_results = {}
        bt_status = st.empty()
        for sym in bt_symbols:
            progress_bar.progress(0.1, text=f"Running {strategy_name} for {sym}...")
            bt_status.info(f"Processing {sym}: loading {strategy_name} bar-by-bar...")
            sym_params = params.copy()

            engine = BacktestEngine(
                data_loader=loader,
                strategy_class=strat_class,
                strategy_params=sym_params,
                start_date=bt_start_dt,
                end_date=bt_end_dt,
                initial_capital=capital,
                transaction_costs=use_costs,
                slippage_model=sm,
                risk_free_rate=settings.get_setting('risk_free_rate', 0.07)
            )
            engine.strategy.symbol = sym
            engine.run(progress_callback=on_progress)
            results_sym = engine.get_results()
            all_results[sym] = results_sym
            n_trades = results_sym['metrics']['total_trades']
            n_log = len(results_sym.get('strategy_log', []))
            bt_status.success(f"{sym} done: {n_trades} trade(s) | {n_log} strategy decisions logged")

        progress_bar.progress(1.0, text="Backtest Sequence Complete!")
        st.session_state.all_results = all_results
    
    # ─── Results Display ────────────────────────────────────────
    
    if 'all_results' in st.session_state:
        st.markdown("---")
        st.header("🏁 Backtest Results")
        
        for res_sym, results in st.session_state.all_results.items():
            st.subheader(f"📊 {res_sym}")
            
            metrics = results['metrics']
            trades_df = results['trades']
            equity_df = results['equity_curve']
            
            # Metrics Dashboard
            col1, col2, col3, col4 = st.columns(4)
            col1.metric("Total Return", f"{metrics.get('total_return_%', 0):.2f}%",
                        f"₹{metrics.get('final_equity', 0) - metrics.get('initial_capital', 0):,.0f}")
            col2.metric("CAGR", f"{metrics.get('cagr_%', 0):.2f}%")
            col3.metric("Max Drawdown", f"{metrics['max_drawdown_%']:.2f}%")
            col4.metric("Sharpe Ratio", f"{metrics.get('sharpe_ratio', 0):.2f}")
            
            st.markdown("---")
            
            col5, col6, col7, col8 = st.columns(4)
            col5.metric("Win Rate", f"{metrics['win_rate_%']:.1f}%")
            col6.metric("Expectancy (₹)", f"₹{metrics.get('expectancy_rs', 0):,.2f}")
            col7.metric("Total Trades", f"{metrics['total_trades']}")
            col8.metric("Final Capital", f"₹{metrics.get('final_equity', 0):,.0f}")
            
            # Charts
            if not equity_df.empty:
                st.header("📈 Backtest Visuals")
                
                equity_df['peak'] = equity_df['total_equity'].cummax()
                equity_df['drawdown'] = ((equity_df['total_equity'] - equity_df['peak']) / equity_df['peak']) * 100
                
                fig = make_subplots(
                    rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.05,
                    row_heights=[0.75, 0.25],
                    specs=[[{"secondary_y": True}], [{"secondary_y": False}]]
                )
                
                fig.add_trace(go.Scatter(
                    x=equity_df['date'], y=equity_df['total_equity'],
                    mode='lines', name='Total Equity', line=dict(color='#00FF00', width=2)
                ), row=1, col=1, secondary_y=False)
                
                if 'spot_price' in equity_df.columns:
                    fig.add_trace(go.Scatter(
                        x=equity_df['date'], y=equity_df['spot_price'],
                        mode='lines', name=f'{res_sym} Spot', line=dict(color='#888888', width=1, dash='dot')
                    ), row=1, col=1, secondary_y=True)
                    
                    if not trades_df.empty:
                        for _, trade in trades_df.iterrows():
                            entry_date = pd.to_datetime(trade['entry_time']).date()
                            exit_date = pd.to_datetime(trade['exit_time']).date()
                            
                            entry_hover = f"Action: {trade['action']} {trade['qty']} {trade['type']}<br>Strike: {trade['strike']} @ {trade['entry_price']}<br>Reason: Entry"
                            exit_hover = f"Action: CLOSE {trade['type']}<br>Exit @ {trade['exit_price']}<br>PnL: Rs {trade['realized_pnl']:.2f}<br>Reason: {trade['reason']}"
                            
                            entry_y = equity_df[equity_df['date'] == entry_date]['spot_price']
                            entry_y_val = entry_y.iloc[0] if not entry_y.empty else trade['entry_price']
                            exit_y = equity_df[equity_df['date'] == exit_date]['spot_price']
                            exit_y_val = exit_y.iloc[0] if not exit_y.empty else trade['exit_price']
                            
                            color = '#00FFFF' if trade['action'] == 'BUY' else '#FF00FF'
                            symbol_shape = 'triangle-up' if trade['action'] == 'BUY' else 'triangle-down'
                            
                            fig.add_trace(go.Scatter(
                                x=[entry_date], y=[entry_y_val],
                                mode='markers', marker=dict(color=color, size=10, symbol=symbol_shape, line=dict(color='white', width=1)),
                                name="Entry", showlegend=False, hoverinfo="text", hovertext=entry_hover
                            ), row=1, col=1, secondary_y=True)
                            
                            exit_color = '#00FF00' if trade['realized_pnl'] > 0 else '#FF0000'
                            fig.add_trace(go.Scatter(
                                x=[exit_date], y=[exit_y_val],
                                mode='markers', marker=dict(color=exit_color, size=8, symbol='circle', line=dict(color='white', width=1)),
                                name="Exit", showlegend=False, hoverinfo="text", hovertext=exit_hover
                            ), row=1, col=1, secondary_y=True)
                
                fig.add_trace(go.Scatter(
                    x=equity_df['date'], y=equity_df['drawdown'],
                    mode='lines', name='Drawdown (%)', fill='tozeroy',
                    line=dict(color='#FF0000', width=1), fillcolor='rgba(255, 0, 0, 0.3)'
                ), row=2, col=1)
                
                fig.update_layout(
                    template="plotly_dark", height=700, hovermode="closest",
                    title_text="Equity & Drawdown Curve vs Spot Price",
                    legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1)
                )
                
                fig.update_yaxes(title_text="Capital (₹)", row=1, col=1, secondary_y=False)
                fig.update_yaxes(title_text=f"{res_sym} Index Price", row=1, col=1, secondary_y=True, showgrid=False)
                fig.update_yaxes(title_text="Drawdown (%)", row=2, col=1)
                
                st.plotly_chart(fig, use_container_width=True)
            
            # Strategy Decision Log
            strategy_log = results.get('strategy_log', [])
            if strategy_log:
                with st.expander(f"📋 Strategy Decision Log ({len(strategy_log)} entries)", expanded=not trades_df.empty == False):
                    # Show last 200 entries max
                    display_log = strategy_log[-200:]
                    log_text = "\n".join(display_log)
                    st.code(log_text, language=None)

            # Trade Log (Hierarchical)
            formatted_df = results.get('formatted_report', pd.DataFrame())
            if not formatted_df.empty:
                st.header("📋 Trade Log")
                
                total_pnl = trades_df['realized_pnl'].sum() if not trades_df.empty else 0
                st.info(f"**Trade Summary:** {len(trades_df)} Trades | **Total PnL: ₹{total_pnl:,.2f}**")
                
                # Highlight Strategy Summary Rows
                def highlight_summary(row):
                    if 'SUMMARY' in str(row['Trade #']):
                        return ['background-color: #2c3e50; font-weight: bold; color: #ffffff'] * len(row)
                    return [''] * len(row)

                def color_pnl(val):
                    if isinstance(val, (int, float)):
                        color = '#00FF00' if val > 0 else '#FF0000' if val < 0 else '#aaaaaa'
                        return f'color: {color}'
                    return ''

                df_display = formatted_df.copy()
                # Clean up display columns
                cols_to_show = ['Trade #', 'symbol', 'type', 'strike', 'expiry', 'action', 'qty', 'entry_time', 'entry_price', 'exit_time', 'exit_price', 'min_mtm', 'max_mtm', 'realized_pnl', 'reason']
                df_display = df_display[[c for c in cols_to_show if c in df_display.columns]]
                
                # Format times
                for tcol in ['entry_time', 'exit_time', 'expiry']:
                    if tcol in df_display.columns:
                        df_display[tcol] = pd.to_datetime(df_display[tcol]).dt.strftime('%Y-%m-%d %H:%M')

                styled_df = df_display.style.apply(highlight_summary, axis=1).map(color_pnl, subset=['realized_pnl'])
                st.dataframe(styled_df, use_container_width=True, height=600)
                
                # Download CSV
                csv = df_display.to_csv(index=False).encode('utf-8')
                st.download_button(
                    label="📥 Download Results as CSV",
                    data=csv,
                    file_name=f"backtest_results_{res_sym}_{datetime.now():%Y%m%d_%H%M}.csv",
                    mime='text/csv',
                    use_container_width=True
                )
            else:
                st.info("No trades executed during this period.")

# ─────────────────────────────────────────────────────────────
# TAB 3: SETTINGS
# ─────────────────────────────────────────────────────────────

with tab_settings:
    st.header("⚙️ Application Settings")
    st.markdown("Global configurations persisted in `data/settings.db`.")
    
    with st.form("settings_form"):
        col_s1, col_s2 = st.columns(2)
        
        with col_s1:
            st.subheader("Backtest Engine")
            new_rfr = st.number_input("Risk Free Rate (Decimal)", 
                                     min_value=0.0, max_value=0.2, 
                                     value=settings.get_setting('risk_free_rate', 0.07),
                                     format="%.4f", step=0.005,
                                     help="Used for Sharpe Ratio and Greeks calculations.")
            
        with col_s2:
            st.subheader("Data Fetching (Zerodha)")
            new_z_range = st.number_input("Strikes to Fetch (ATM ± N)", 
                                         min_value=5, max_value=50, 
                                         value=settings.get_setting('zerodha_strikes_range', 10),
                                         help="Number of strikes to fetch above and below ATM.")
            new_z_exp = st.number_input("Max Expiries to Fetch", 
                                       min_value=1, max_value=10, 
                                       value=settings.get_setting('zerodha_max_expiries', 2),
                                       help="Number of nearest expiry contracts to fetch.")
        
        st.markdown("---")
        st.subheader("System")
        new_log_level = st.selectbox("Logging Level", 
                                    ["DEBUG", "INFO", "WARNING", "ERROR"], 
                                    index=["DEBUG", "INFO", "WARNING", "ERROR"].index(settings.get_setting('log_level', 'INFO')),
                                    help="Adjust visibility of logs in the console and log files.")
        
        if st.form_submit_button("Save Settings ✅", type="primary"):
            settings.set_setting('risk_free_rate', new_rfr)
            settings.set_setting('zerodha_strikes_range', new_z_range)
            settings.set_setting('zerodha_max_expiries', new_z_exp)
            settings.set_setting('log_level', new_log_level)
            st.success("Settings saved successfully! Please restart the app for logging changes to take full effect.")
            st.rerun()

    if st.button("🗑️ Clear Log File", use_container_width=True):
        log_file = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'streamlit.log')
        if os.path.exists(log_file):
            with open(log_file, 'w') as f:
                f.write('')
            st.success("Log file cleared.")
