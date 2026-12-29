"""Direct, per-horizon forecasts. Each origin is fitted on a physical prefix of one entity."""

import math
from datetime import date, timedelta

from dataforge.training import recipes


def _fit(history, width, horizon):
    # Purge H-1 origins from the end of the fit set, even for shorter leads.
    ends = range(width - 1, len(history) - horizon)

    def trend(i):
        return (history[i] - history[i - width + 1]) / (width - 1)

    x = [trend(i) for i in ends]
    n = len(x)
    center = math.fsum(x) / n
    variance = math.fsum((v - center) ** 2 for v in x)
    current = trend(len(history) - 1)
    fitted = []
    for lead in range(1, horizon + 1):
        y = [history[i + lead] - history[i] for i in ends]
        mean = math.fsum(y) / n
        slope = (
            math.fsum((v - center) * (d - mean) for v, d in zip(x, y)) / variance if variance > 1e-10 else 0.0
        )
        fitted.append(
            dict(
                intercept=mean - slope * center,
                slope=slope,
                prediction=history[-1] + mean + slope * (current - center),
            )
        )
    return fitted


def run(text, columns, width, horizon, folds):
    header, rows = recipes.read_csv(text.encode())
    if not set(columns) <= set(header):
        raise ValueError('请重新选择实体、日期和目标列。')
    positions = [header.index(c) for c in columns]
    groups = {}
    for row in rows:
        key, raw, value = (row[i] for i in positions)
        try:
            day = date.fromisoformat(raw)
            number = float(value)
            if (
                not key.strip()
                or len(key) > 100
                or not key.isprintable()
                or day.isoformat() != raw
                or not abs(number) <= 1e12
                or day in groups.get(key, {})
                or (date.max - day).days < horizon
            ):
                raise ValueError()
        except ValueError:
            raise ValueError(
                '每个实体每天仅限一行。请检查实体、YYYY-MM-DD 日期、重复记录和数值目标。'
            ) from None
        groups.setdefault(key, {})[day] = number
    if not 1 <= len(groups) <= 50:
        raise ValueError('每次可回测 1–50 个实体。')
    minimum = width + horizon * (folds + 1) + 4
    windows = []
    losses = [[] for _ in range(horizon)]
    for key, series in sorted(groups.items()):
        dates = sorted(series)
        if len(dates) < minimum or len(dates) != (dates[-1] - dates[0]).days + 1:
            raise ValueError(f'每个实体至少需要连续 {minimum} 天，缺日请先按业务规则处理。')
        values = [series[d] for d in dates]
        for k in range(folds, -1, -1):
            end = len(dates) - 1 - horizon * k
            origin = dates[end]
            fitted = _fit(values[: end + 1], width, horizon)
            steps = []
            for lead, item in enumerate(fitted, 1):
                actual = values[end + lead] if k else None
                prediction = item['prediction']
                error = prediction - actual if k else None
                if k:
                    losses[lead - 1].append(error)
                steps.append(
                    dict(
                        lead=lead,
                        date=(origin + timedelta(days=lead)).isoformat(),
                        actual=actual,
                        prediction=prediction,
                        error=error,
                    )
                )
            windows.append(
                dict(
                    entity=key,
                    origin=origin.isoformat(),
                    future=not k,
                    input_start=dates[end - width + 1].isoformat(),
                    train_start=dates[0].isoformat(),
                    last_train_origin=dates[end - horizon].isoformat(),
                    train_end=origin.isoformat(),
                    samples=end - width - horizon + 2,
                    gap=horizon - 1,
                    fit=fitted,
                    steps=steps,
                )
            )
    scores = [
        dict(
            lead=i,
            n=len(errors),
            mae=math.fsum(map(abs, errors)) / len(errors),
            rmse=math.sqrt(math.fsum(v * v for v in errors) / len(errors)),
        )
        for i, errors in enumerate(losses, 1)
    ]
    return dict(windows=windows, scores=scores, method='daily-drift-v1')
