"""WhatIfEngine._closes (one reindex) must equal the per-day _close rule exactly."""

from __future__ import annotations

import math
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from scenario.engine import WhatIfEngine

DAYS = [date(2024, 1, 1) + timedelta(days=i) for i in range(40)]
DATES = [*DAYS[:30], None, DAYS[35], date(2030, 1, 1)]  # a None and a day outside the series
OBSERVED = [i % 7 != 3 for i in range(len(DATES) - 3)] + [False, True, True]


def _expected(series, dates, observed):
    return np.array([WhatIfEngine._close(series, d) if ok else math.nan for d, ok in zip(dates, observed)])


def _series(kind: str) -> pd.Series | None:
    index = pd.DatetimeIndex(DAYS[:36])
    values = np.linspace(100.0, 135.0, 36)
    if kind == "none":
        return None
    if kind == "float":
        return pd.Series(values, index=index)
    if kind == "with_nan":
        values = values.copy(); values[[2, 9]] = np.nan
        return pd.Series(values, index=index)
    if kind == "gaps":
        return pd.Series(values, index=index).drop(index[[4, 5, 20]])
    if kind == "seconds_resolution":
        return pd.Series(values, index=index.as_unit("s"))
    if kind == "int":
        return pd.Series(np.arange(36), index=index)
    if kind == "duplicate_index":
        return pd.Series(np.r_[values, 1.0], index=index.append(index[:1]))
    if kind == "object_dtype":
        return pd.Series([str(v) if i % 5 else "n/a" for i, v in enumerate(values)], index=index, dtype=object)
    if kind == "tz_aware":
        return pd.Series(values, index=index.tz_localize("America/New_York"))
    raise AssertionError(kind)


@pytest.mark.parametrize("kind", ["none", "float", "with_nan", "gaps", "seconds_resolution", "int",
                                  "duplicate_index", "object_dtype", "tz_aware"])
def test_closes_equals_the_per_day_rule(kind):
    series = _series(kind)
    got = WhatIfEngine._closes(series, DATES, OBSERVED)
    np.testing.assert_array_equal(got, _expected(series, DATES, OBSERVED))


def test_nothing_observed_is_all_nan():
    out = WhatIfEngine._closes(_series("float"), DATES, [False] * len(DATES))
    assert out.shape == (len(DATES),) and np.isnan(out).all()
