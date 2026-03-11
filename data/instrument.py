from datetime import datetime
from typing import Dict, List, Optional

class InstrumentMaster:
    """
    Manages historical meta-data for NSE instruments.
    Handles dynamic lot sizes and changes in expiry days over time.
    """
    
    def __init__(self):
        # Format: [(start_date, lot_size), ...]
        self.lot_sizes = {
            "NIFTY": [
                (datetime(2000, 1, 1), 75),
                (datetime(2021, 7, 1), 50),
                (datetime(2024, 4, 26), 25)
            ],
            "BANKNIFTY": [
                (datetime(2000, 1, 1), 25),
                (datetime(2023, 7, 1), 15)
            ],
            "FINNIFTY": [
                (datetime(2000, 1, 1), 40)
            ],
            "MIDCPNIFTY": [
                (datetime(2000, 1, 1), 75),
                (datetime(2023, 8, 1), 50)
            ],
            "SENSEX": [
                (datetime(2000, 1, 1), 10)
            ],
            "BANKEX": [
                (datetime(2000, 1, 1), 15)
            ]
        }

        # Format: [(start_date, weekday_name)]
        # This determines when regular weekly expiries happen.
        # Note: Holiday shifting logic is handled dynamically, this is just the default day.
        # 0=Mon, 1=Tue, 2=Wed, 3=Thu, 4=Fri, 5=Sat, 6=Sun
        self.expiry_days = {
            "NIFTY": [
                (datetime(2000, 1, 1), 3) # Thursday
            ],
            "BANKNIFTY": [
                (datetime(2000, 1, 1), 3), # Thursday
                (datetime(2023, 9, 4), 2)  # Wednesday
            ],
            "FINNIFTY": [
                (datetime(2000, 1, 1), 1) # Tuesday
            ],
            "MIDCPNIFTY": [
                (datetime(2000, 1, 1), 0) # Monday
            ],
            "SENSEX": [
                (datetime(2000, 1, 1), 4) # Friday
            ],
            "BANKEX": [
                (datetime(2000, 1, 1), 0) # Monday
            ]
        }

        # Trading holidays
        self.holidays = [
            # 2023
            datetime(2023, 1, 26), datetime(2023, 3, 7), datetime(2023, 3, 30),
            datetime(2023, 4, 4), datetime(2023, 4, 7), datetime(2023, 4, 14),
            datetime(2023, 5, 1), datetime(2023, 6, 29), datetime(2023, 8, 15),
            datetime(2023, 10, 2), datetime(2023, 10, 24), datetime(2023, 11, 14),
            datetime(2023, 11, 27), datetime(2023, 12, 25),
            
            # 2024
            datetime(2024, 1, 22), # Special Ram Mandir Holiday
            datetime(2024, 1, 26), datetime(2024, 3, 8), datetime(2024, 3, 25),
            datetime(2024, 3, 29), datetime(2024, 4, 11), datetime(2024, 4, 17),
            datetime(2024, 5, 1), datetime(2024, 5, 20), # General Election
            datetime(2024, 6, 17), datetime(2024, 7, 17), datetime(2024, 8, 15),
            datetime(2024, 10, 2), datetime(2024, 11, 1), datetime(2024, 11, 15),
            datetime(2024, 12, 25),
            
            # 2025
            datetime(2025, 2, 26), datetime(2025, 3, 14), datetime(2025, 3, 31),
            datetime(2025, 4, 10), datetime(2025, 4, 18), datetime(2025, 5, 1),
            datetime(2025, 8, 15), datetime(2025, 10, 2), datetime(2025, 10, 21),
            datetime(2025, 11, 5), datetime(2025, 12, 25),

            # 2026
            datetime(2026, 1, 26), datetime(2026, 3, 3), datetime(2026, 3, 26),
            datetime(2026, 3, 31), datetime(2026, 4, 3), datetime(2026, 4, 14),
            datetime(2026, 5, 1), datetime(2026, 7, 17), datetime(2026, 8, 15),
            datetime(2026, 10, 21), datetime(2026, 11, 8), datetime(2026, 12, 25)
        ]

    def get_lot_size(self, symbol: str, date: datetime) -> int:
        """Get the applicable lot size for a symbol on a given date."""
        if symbol not in self.lot_sizes:
            return 1 # Default

        applicable_size = self.lot_sizes[symbol][0][1]
        for change_date, size in self.lot_sizes[symbol]:
            if date >= change_date:
                applicable_size = size
        return applicable_size

    def get_regular_expiry_day(self, symbol: str, date: datetime) -> int:
        """Get the standard weekly expiry day (0-6) for a symbol on a given date."""
        if symbol not in self.expiry_days:
            return 3 # Default Thursday

        applicable_day = self.expiry_days[symbol][0][1]
        for change_date, day in self.expiry_days[symbol]:
            if date >= change_date:
                applicable_day = day
        return applicable_day

    def is_holiday(self, date: datetime) -> bool:
        """Check if a date is a trading holiday or weekend."""
        if date.weekday() >= 5: # Saturday or Sunday
            return True
        for holiday in self.holidays:
            if date.date() == holiday.date():
                return True
        return False

    def is_monthly_expiry(self, symbol: str, date: datetime) -> bool:
        """Determines if a given date is the monthly expiry for the symbol."""
        # Monthly expiry is the last regular expiry of the month.
        year = date.year
        month = date.month
        
        # Start from the last day of the month
        if month == 12:
            last_day = datetime(year, 12, 31)
        else:
            last_day = datetime(year, month + 1, 1) - timedelta(days=1)
            
        # Find the last occurrence of the regular expiry weekday in this month
        expiry_weekday = self.get_regular_expiry_day(symbol, last_day)
        
        current_check = last_day
        while current_check.weekday() != expiry_weekday:
            current_check -= timedelta(days=1)
            
        # Handle holiday shifts (backwards)
        while self.is_holiday(current_check):
            current_check -= timedelta(days=1)
            
        return date.date() == current_check.date()

from datetime import timedelta # Ensure timedelta is available indoors if used above
