import sys
import os
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from data.dummy_gen import DummyDataLoader
from datetime import datetime

def test():
    print("Testing DummyDataLoader init...")
    try:
        loader = DummyDataLoader(
            start_date=datetime(2023, 1, 1),
            end_date=datetime(2023, 1, 5),
            symbol='NIFTY',
            progress_callback=lambda x, y, z: print(f"{z} {x}/{y}")
        )
        print("Success!")
    except Exception as e:
        print(f"Error: {e}")

if __name__ == "__main__":
    test()
