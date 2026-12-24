"""Audit daily Stok aggregates and prepare an as-of-date training series."""

from collections import defaultdict, deque
from datetime import date, timedelta
from math import log
from statistics import median

from dataset import SNAPSHOT, market_rows

MIN_OFFERS = 20
WINDOW = timedelta(days=28)
def audit(records):
    """Flag each row using only current data and a trailing reference."""
    recent = defaultdict(deque)
    result = []
    for record in records:
        row = dict(record)
        day = date.fromisoformat(row["day"])
        past = recent[row["variant"]]
        while past and past[0][0] < day - WINDOW:
            past.popleft()
        flags = []
        price, low, count = row["median_rub"], row["minimum_rub"], row["sample_count"]
        if not (0 < low <= price and count > 0):
            flags.append("invalid")
        if count < MIN_OFFERS:
            flags.append("low_coverage")
        if 0 < low < 0.55 * price:
            flags.append("low_minimum")
        if not {"invalid", "low_coverage"}.intersection(flags):
            if len(past) >= 8:
                center = median(log(value) for _, value in past)
                mad = median(abs(log(value) - center) for _, value in past)
                if abs(log(price) - center) > max(log(1.22), 5 * 1.4826 * mad):
                    flags.append("median_spike")
            # A rolling robust reference can adapt after a sustained change in prices.
            past.append((day, price))
        row.update(
            flags=flags,
            kept=not {"invalid", "low_coverage", "median_spike"}.intersection(flags),
        )
        result.append(row)
    return result


def load_audit(dataset_path=SNAPSHOT):
    return audit(market_rows(dataset_path))
