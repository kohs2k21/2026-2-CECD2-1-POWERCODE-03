"""Stage 2 difficulty: time-of-day variation laid on the clean PROCESS rows before anything else is built.

The customer training day has almost no hour-of-day shape (arrivals within a few % every hour, measured by
`hourly_profile`), so the shape here is an ASSUMPTION, not a copy of the data: a smooth day curve with its peak at
PEAK_HOUR (14:00 KST) and its low 12 hours later (02:00 KST),

    m(t) = exp(A cos(2 pi (t - peak) / 1440)) / mean over the day     (arrival multiplier, t = minute of day KST)
    g(t) = exp(B cos(2 pi (t - peak) / 1440))                         (elapsed multiplier)

with A = ln(count_ratio) / 2 and B = ln(elapsed_ratio) / 2, so count_ratio = peak / low arrivals and elapsed_ratio =
peak / low elapsed (busier hours are slower). m is clipped to [COUNT_MIN, COUNT_MAX].

- arrivals: each transaction (all its rows together) is kept 0..k times so the expected count at its first START minute
  is multiplied by m(t). Copies get the transaction id `<id>#v<j>` (j >= 1), the same times and rows.
- elapsed: each transaction's timeline is stretched by g(its first START minute) around that first START: every
  row's elapsed and every gap between its rows become x g, and the rows keep their order.
- count_ratio = elapsed_ratio = 1 returns the frame unchanged (the same object): strength 0 = the earlier results' data.

The same rule (same curve, same variation seed) is applied to every loaded day: training, tuning, evaluation and
context days. Only counts and ratios leave this module (no key names, no row values).
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping

import numpy as np
import pandas as pd

COUNT_MIN, COUNT_MAX = 0.05, 4.0
SUFFIX = "#v"


def minute_of_day(times: pd.Series) -> np.ndarray:
    """Naive KST times -> minute of the day (NaT -> -1)."""
    out = (times.dt.hour * 60 + times.dt.minute).to_numpy(dtype="float64")
    return np.where(np.isnan(out), -1, out).astype(np.int64)


@dataclass
class Profile:
    count_ratio: np.ndarray  # (24,) hour count / mean hour count
    elapsed_ratio: np.ndarray  # (24,) hour median elapsed / day median elapsed (S rows)
    info: dict

    def to_json(self) -> dict:
        return {"countRatio": [round(float(v), 4) for v in self.count_ratio],
                "elapsedRatio": [round(float(v), 4) for v in self.elapsed_ratio], **self.info}


def hourly_profile(frame: pd.DataFrame, days: Iterable[str]) -> Profile:
    """Hour-of-day shape of the rows started on `days` (all keys together). Hours without rows get ratio 0 (count)
    and 1 (elapsed)."""
    days = set(days)
    rows = frame[frame["day"].isin(days).to_numpy() & frame["startTime"].notna().to_numpy()]
    hour = rows["startTime"].dt.hour.to_numpy()
    counts = np.bincount(hour, minlength=24).astype("float64")
    count_ratio = counts / counts.mean() if counts.sum() else np.ones(24)
    ok = ((rows["status"].astype("object") == "S").to_numpy() & rows["elapsed_ms"].notna().to_numpy()
          & (rows["elapsed_ms"].to_numpy(dtype="float64") >= 0))
    elapsed = rows["elapsed_ms"].to_numpy(dtype="float64")[ok]
    day_median = float(np.median(elapsed)) if len(elapsed) else 0.0
    elapsed_ratio = np.ones(24)
    hour_median = np.full(24, np.nan)
    for h in range(24):
        values = elapsed[hour[ok] == h]
        if len(values) and day_median > 0:
            hour_median[h] = float(np.median(values))
            elapsed_ratio[h] = max(hour_median[h], 1.0) / max(day_median, 1.0)
    # per-key spread of the hourly arrival shape (keys with >= 240 rows in these days): counts only
    keyed = pd.DataFrame({"k": rows["adapterType"].astype(str) + "|" + rows["processId"].astype(str), "h": hour})
    sizes = keyed.groupby("k").size()
    big = sizes[sizes >= 240].index
    per_key = keyed[keyed["k"].isin(big)].groupby(["k", "h"]).size().unstack(fill_value=0).reindex(columns=range(24),
                                                                                                    fill_value=0)
    key_peak_to_mean = (per_key.max(axis=1) / per_key.mean(axis=1)).to_numpy() if len(per_key) else np.zeros(0)
    key_active_hours = (per_key > 0).sum(axis=1).to_numpy() if len(per_key) else np.zeros(0)
    info = {"rows": int(len(rows)), "sRowsWithElapsed": int(ok.sum()), "days": len(days),
            "hourCounts": [int(v) for v in counts], "dayMedianElapsedMs": round(day_median, 1),
            "hourMedianElapsedMs": [None if np.isnan(v) else round(float(v), 1) for v in hour_median],
            "keysWith240Rows": int(len(per_key)),
            "keyPeakHourToMeanHour": {q: round(float(np.quantile(key_peak_to_mean, p)), 2) for q, p in
                                      (("p10", .1), ("p50", .5), ("p90", .9))} if len(per_key) else None,
            "keyActiveHours": {q: int(np.quantile(key_active_hours, p)) for q, p in
                               (("p10", .1), ("p50", .5), ("p90", .9))} if len(per_key) else None}
    return Profile(count_ratio, elapsed_ratio, info)


PEAK_HOUR = 14


def day_curve(minutes: np.ndarray, ratio: float) -> np.ndarray:
    """exp(ln(ratio)/2 * cos(2 pi (t - peak) / 1440)): peak value sqrt(ratio), low value 1/sqrt(ratio)."""
    amplitude = np.log(ratio) / 2.0
    return np.exp(amplitude * np.cos(2 * np.pi * (np.asarray(minutes, dtype="float64") - PEAK_HOUR * 60) / 1440.0))


def count_multiplier(minutes: np.ndarray, count_ratio: float) -> np.ndarray:
    """m(t): the day curve divided by its mean over the 1440 minutes (the day's total stays about the same), clipped."""
    mean = float(day_curve(np.arange(1440), count_ratio).mean())
    return np.clip(day_curve(minutes, count_ratio) / mean, COUNT_MIN, COUNT_MAX)


def elapsed_multiplier(minutes: np.ndarray, elapsed_ratio: float) -> np.ndarray:
    return day_curve(minutes, elapsed_ratio)


def apply(frame: pd.DataFrame, count_ratio: float, elapsed_ratio: float, seed: int = 7) -> tuple[pd.DataFrame, dict]:
    """(varied frame, counts). Both ratios 1 -> the same frame object, counts say so."""
    if count_ratio == 1 and elapsed_ratio == 1:
        return frame, {"countRatio": 1, "elapsedRatio": 1, "rowsIn": int(len(frame)), "rowsOut": int(len(frame))}
    if count_ratio < 1 or elapsed_ratio < 1:
        raise ValueError("ratios_below_1")
    rng = np.random.default_rng(seed)
    # one draw per transaction (rows without a transaction id are their own group), at its first START minute
    tx = frame["transactionId"].astype("object")
    group = tx.where(tx.notna(), pd.Series("__row" + frame.index.astype(str), index=frame.index))
    first = frame.groupby(group.to_numpy(), sort=True)["startTime"].min()
    minutes = minute_of_day(first)
    m = np.where(minutes >= 0, count_multiplier(minutes, count_ratio), 1.0)
    copies = np.floor(m).astype(np.int64) + (rng.random(len(m)) < (m - np.floor(m))).astype(np.int64)
    copies_by_group = pd.Series(copies, index=first.index)
    per_row = copies_by_group.reindex(group.to_numpy()).to_numpy()
    parts = []
    for j in range(int(copies.max()) if len(copies) else 0):
        part = frame[per_row > j]
        if j > 0:
            part = part.copy()
            part["transactionId"] = part["transactionId"].astype("object").map(
                lambda v: None if v is None or (isinstance(v, float) and np.isnan(v)) else f"{v}{SUFFIX}{j}")
        parts.append(part)
    out = pd.concat(parts, ignore_index=True) if parts else frame.iloc[0:0].copy()
    # elapsed: the whole transaction's timeline is stretched by g(first START minute) around its first START, so every
    # row's elapsed and every gap between its rows become x g and the order of the rows (who ends before whom starts)
    # is kept (stretching rows one by one would make a row start before its predecessor ends)
    tx = out["transactionId"].astype("object")
    group = tx.where(tx.notna(), pd.Series("__row" + out.index.astype(str), index=out.index)).to_numpy()
    t0 = out.groupby(group)["startTime"].transform("min")
    first_minute = minute_of_day(t0)
    g = np.where(first_minute >= 0, elapsed_multiplier(first_minute, elapsed_ratio), 1.0)
    for column in ("startTime", "endTime"):
        dtype = out[column].dtype
        unit = np.datetime_data(out[column].to_numpy().dtype)[0]  # pandas 3 may hold 'us' or 'ms': stay in it
        has = out[column].notna().to_numpy() & t0.notna().to_numpy()
        offset = (out.loc[has, column] - t0[has]).to_numpy().astype(f"timedelta64[{unit}]").astype("int64")
        moved = t0[has] + pd.to_timedelta(np.round(offset.astype("float64") * g[has]).astype("int64"), unit=unit)
        out.loc[has, column] = moved.astype(dtype)
    out["elapsed_ms"] = (out["endTime"] - out["startTime"]).dt.total_seconds() * 1000
    hours = np.arange(24) * 60 + 30
    counts = {"countRatio": count_ratio, "elapsedRatio": elapsed_ratio, "seed": seed, "rowsIn": int(len(frame)),
              "rowsOut": int(len(out)),
              "transactions": int(len(copies)), "transactionsDropped": int((copies == 0).sum()),
              "transactionsCopied": int((copies > 1).sum()), "maxCopies": int(copies.max()) if len(copies) else 0,
              "countMultiplierAtHourCentres": [round(float(v), 3) for v in count_multiplier(hours, count_ratio)],
              "elapsedMultiplierAtHourCentres": [round(float(v), 3) for v in elapsed_multiplier(hours, elapsed_ratio)]}
    return out, counts


def original_transaction(ids: pd.Series) -> pd.Series:
    """`<id>#v<j>` -> `<id>` (the transaction-failure rule then marks copies like their original)."""
    return ids.astype("object").map(lambda v: v.rsplit(SUFFIX, 1)[0] if isinstance(v, str) and SUFFIX in v else v)


def write_json(path: Path, payload: Mapping) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
