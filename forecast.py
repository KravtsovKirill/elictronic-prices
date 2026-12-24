"""Fit pooled direct-horizon linear forecasts using only available past labels."""
from collections import defaultdict
from datetime import date, timedelta
from functools import lru_cache
from math import exp, log
from statistics import mean, median

from data_quality import MIN_OFFERS, load_audit
from dataset import revision, product_group
import numpy as np
import pandas as pd
from sklearn.linear_model import LinearRegression

HORIZONS = (14, 28)
EVALUATION_DAYS = 28

DAY = timedelta(days=1)
MIN_TRAINING = 80
MIN_TARGET_DAYS = 5
METHODS = {
    "linear": "Линейная регрессия, очищенные цены",
    "raw": "Медиана за 7 дней, до очистки выбросов",
}


def price_estimate(regression, weekly_median):
    return round((regression + weekly_median) / 2)


def retail_forecast(history):
    """Estimate the future daily minimum for one exact retail configuration."""
    if not history:
        return []
    series = {date.fromisoformat(r["day"]): r["price"] for r in history if r["price"] > 0}
    if not series:
        return []
    origin = max(series)
    recent = [(day, p) for day, p in series.items() if day > origin - 28 * DAY]
    week = [p for day, p in recent if day > origin - 7 * DAY]
    if len(recent) < 7 or len(week) < 4:
        return []
    weeks = [[(day - origin).days / 7] for day, _ in recent]
    model = LinearRegression().fit(weeks, np.log([p for _, p in recent]))
    # Fade short-term price movements beyond the observed period.
    return [{"horizon": h, "point": {
        "asof": origin.isoformat(), "target": (origin + h * DAY).isoformat(),
        "price": price_estimate(exp(model.predict([[1 - exp(-h / 7)]])[0]), median(week))
    }} for h in HORIZONS]


def features(history, origin):
    weeks = [
        [history[origin - n * DAY] for n in range(offset, offset + 7)
         if origin - n * DAY in history]
        for offset in range(0, 28, 7)
    ]
    if sum(map(len, weeks)) < 18 or any(len(prices) < 3 for prices in weeks):
        return None
    if not any(origin - n * DAY in history for n in range(3)):
        return None
    levels = [log(median(prices)) for prices in weeks]
    latest = next(history[origin - n * DAY] for n in range(3) if origin - n * DAY in history)
    variability = median(abs(log(value) - levels[0]) for value in weeks[0])
    vector = (
        10 * (log(latest) - levels[0]), 10 * (levels[0] - levels[1]),
        10 * (levels[0] - levels[3]), 10 * variability,
    )
    return vector, median(weeks[0])


def metrics(samples):
    if not samples:
        return {"cases": 0, "dates": 0, "start": None, "end": None, "mae": {}}
    days = {sample[0] for sample in samples}
    return {
        "cases": len(samples), "dates": len(days),
        "start": min(days).isoformat(), "end": max(days).isoformat(),
        "mae": {name: round(mean(abs(actual - values[name]) for _, actual, values in samples))
                for name in METHODS},
    }


def compute(rows):
    frame = pd.DataFrame.from_records(rows)
    if frame.empty:
        return {}
    frame["day"] = pd.to_datetime(frame["day"]).dt.date
    def series(mask):
        return {key: group.set_index("day")["median_rub"].to_dict()
                for key, group in frame.loc[mask].groupby("variant")}
    raw = series(frame["sample_count"].ge(MIN_OFFERS) & ~frame["flags"].map(lambda f: "invalid" in f))
    clean = defaultdict(dict, series(frame["kept"]))
    if not raw:
        return {}
    cutoff = max(day for series in raw.values() for day in series)
    first = min(day for series in raw.values() for day in series)
    test_start = cutoff - (EVALUATION_DAYS - 1) * DAY
    by_day = defaultdict(dict)
    for variant, prices in raw.items():
        for offset in range((max(prices) - min(prices)).days + 1):
            day = min(prices) + offset * DAY
            data = features(clean[variant], day)
            if data:
                window = [prices[day - n * DAY] for n in range(7) if day - n * DAY in prices]
                by_day[day][variant] = (*data, median(window))

    output = defaultdict(list)
    for horizon in HORIZONS:
        train_features, train_targets = [], []
        label_days = 0
        tests_by_group = defaultdict(list)
        final = {}
        for offset in range((cutoff - first).days + 1):
            day = first + offset * DAY
            label_origin = day - horizon * DAY
            # At the close of this day, only labels realized by this date are available.
            labels = [(vector, log(clean[variant][day] / anchor))
                      for variant, (vector, anchor, _) in by_day.get(label_origin, {}).items()
                      if day in clean[variant]]
            if labels:
                vectors, outcomes = zip(*labels)
                train_features.extend(vectors)
                train_targets.extend(outcomes)
            label_days += bool(labels)
            if len(train_targets) < MIN_TRAINING or label_days < MIN_TARGET_DAYS:
                continue
            target = day + horizon * DAY
            current = by_day.get(day, {})
            if target < test_start or not current:
                continue
            model = LinearRegression().fit(train_features, train_targets)
            changes = model.predict([row[0] for row in current.values()])
            for (variant, (_, anchor, raw_anchor)), change in zip(current.items(), changes):
                values = {
                    "linear": anchor * exp(max(-0.4, min(0.4, change))),
                    "raw": raw_anchor,
                }
                # Score all sufficiently covered actuals, even those flagged as temporal anomalies.
                if target in raw[variant]:
                    test = target, raw[variant][target], values
                    tests_by_group[product_group(variant)].append(test)
                if day == max(raw[variant]):
                    final[variant] = {
                        "asof": day.isoformat(), "target": target.isoformat(), "train_rows": len(train_targets),
                        "price": price_estimate(values["linear"], values["raw"]),
                        "prices": {name: round(value) for name, value in values.items()},
                    }
        scores = {group: metrics(tests) for group, tests in tests_by_group.items()}
        for variant in raw:
            output[variant].append({
                "horizon": horizon, "point": final.get(variant),
                "evaluation": scores.get(product_group(variant), metrics([])),
            })
    return dict(output)


@lru_cache(maxsize=2)
def cached_models(path, revision):
    return compute(load_audit(path))


def forecasts(path, variant):
    return cached_models(path, revision(path)).get(variant, [])
