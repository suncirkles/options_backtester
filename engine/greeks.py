import math
import logging
from scipy.stats import norm
from datetime import datetime

logger = logging.getLogger(__name__)

class GreeksCalculator:
    """
    Calculates Options Greeks using the Black-Scholes-Merton model.
    Important for dynamic Delta hedging or Delta-neutral strategy entries.
    """
    
    def __init__(self, risk_free_rate: float = 0.07):
        # Default 7% RFR for Indian markets
        self.r = risk_free_rate

    def _d1_d2(self, S: float, K: float, T: float, sigma: float):
        """Calculates d1 and d2 parameters for Black-Scholes."""
        if T <= 0.0001 or sigma <= 0.0:
            return 0.0, 0.0
            
        d1 = (math.log(S / K) + (self.r + 0.5 * sigma**2) * T) / (sigma * math.sqrt(T))
        d2 = d1 - sigma * math.sqrt(T)
        return d1, d2

    def calculate_greeks(self, option_type: str, S: float, K: float, T: float, sigma: float) -> dict:
        """
        Calculates Delta, Gamma, Theta, Vega.
        option_type: 'CE' or 'PE'
        S: Spot price
        K: Strike price
        T: Time to expiration in years (DTE / 365)
        sigma: Implied volatility (decimal, e.g., 0.15 for 15%)
        """
        if T <= 0.0:
            # Option expired or is currently expiring
            if option_type == 'CE':
                delta = 1.0 if S > K else 0.0
            else:
                delta = -1.0 if S < K else 0.0
            return {'delta': delta, 'gamma': 0.0, 'theta': 0.0, 'vega': 0.0}

        if sigma <= 0.0:
            return {'delta': 0.0, 'gamma': 0.0, 'theta': 0.0, 'vega': 0.0}

        d1, d2 = self._d1_d2(S, K, T, sigma)
        
        # Gamma and Vega are same for Call and Put
        gamma = norm.pdf(d1) / (S * sigma * math.sqrt(T))
        vega = S * norm.pdf(d1) * math.sqrt(T) * 0.01 # Divided by 100 to get value per 1% change

        if option_type == 'CE':
            delta = norm.cdf(d1)
            theta = (- (S * sigma * norm.pdf(d1)) / (2 * math.sqrt(T)) 
                     - self.r * K * math.exp(-self.r * T) * norm.cdf(d2)) / 365
        else:
            delta = norm.cdf(d1) - 1
            theta = (- (S * sigma * norm.pdf(d1)) / (2 * math.sqrt(T)) 
                     + self.r * K * math.exp(-self.r * T) * norm.cdf(-d2)) / 365

        return {
            'delta': delta,
            'gamma': gamma,
            'theta': theta,
            'vega': vega
        }
