import time
from datetime import datetime
from data.dummy_gen import DummyDataLoader
from engine.backtest import BacktestEngine
from strategies.straddle_920 import ShortStraddle920
from engine.slippage import SlippageModel

def run_profile():
    start_date = datetime(2019, 1, 1)
    end_date = datetime(2023, 12, 31)
    
    print(f"--- Profiling from {start_date.date()} to {end_date.date()} ---")
    
    # 1. Profile Data Generation
    t0 = time.time()
    loader = DummyDataLoader(
        start_date=start_date,
        end_date=end_date,
        symbol="BANKNIFTY"
    )
    gen_time = time.time() - t0
    print(f"Data Generation Time: {gen_time:.2f} seconds")
    
    # 2. Profile Engine Execution
    strategy_params = {'sl_percent': 0.25, 'qty_lots': 1, 'symbol': 'BANKNIFTY'}
    slippage = SlippageModel("zero", 0)
    
    engine = BacktestEngine(
        data_loader=loader,
        strategy_class=ShortStraddle920,
        strategy_params=strategy_params,
        start_date=start_date,
        end_date=end_date,
        initial_capital=1000000.0,
        transaction_costs=True,
        slippage_model=slippage
    )
    
    t1 = time.time()
    engine.run()
    run_time = time.time() - t1
    print(f"Backtest Engine Loop Time: {run_time:.2f} seconds")
    print(f"Total Time: {gen_time + run_time:.2f} seconds")
    
    results = engine.get_results()
    metrics = results['metrics']
    print("Metrics:", metrics)

if __name__ == "__main__":
    run_profile()
