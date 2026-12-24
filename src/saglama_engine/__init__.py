"""Sağlama's calculation engine.

    from saglama_engine import companies, measure

    for folder in companies():
        m = measure(folder)
        print(m.ticker, m.ratios["debt"].lower, m.ratios["debt"].upper, m.verdict)
"""

from .api import Measurement, Ratio, companies, measure, published, rules

__all__ = ["Measurement", "Ratio", "companies", "measure", "published", "rules"]
__version__ = "1.1.0"
