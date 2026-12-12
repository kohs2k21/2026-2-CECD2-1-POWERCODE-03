"""Event planning (before any score): which key, where, which type and level. No model output is used.

- Positions are drawn only from minutes where the key has a scorable window (tick table), so an event lands in
  normal traffic; events of one key do not overlap and keep `guard` minutes between them (W + grouping gap by default)
- Same number of events per (type, level) cell (default); the ratio of scorable (key, minute) sets the total, raised
  to `min_per_cell` per cell when that is larger
"""
from __future__ import annotations

import hashlib
from typing import Mapping, Sequence

import numpy as np
import pandas as pd

from .generators import gutentag, numalogic_gen

DEFAULT_GUARD = 40  # W 30 + grouping gap 10
KST_OFFSET_MINUTES = 9 * 60  # bins are UTC epoch minutes; the source times are KST


def minute_of_day_kst(bins) -> np.ndarray:
    """KST minute of the day (0 = 00:00) of UTC epoch-minute bins."""
    return (np.asarray(bins, dtype=np.int64) + KST_OFFSET_MINUTES) % 1440


def touches_midnight(start: int, end: int, guard: int) -> bool:
    """True when any minute of [start, end] falls in the first `guard` minutes after midnight (KST)."""
    if guard <= 0:
        return False
    return bool((minute_of_day_kst(np.arange(int(start), int(end) + 1)) < guard).any())


def event_length(event_type: str, level: str) -> int:
    from . import difficulty

    if event_type in ("zero_drop", "zero_drop_global"):
        return difficulty.ZERO_DROP_MINUTES[level]
    if event_type in gutentag.TYPES:
        return gutentag.event_length(event_type, level)
    local = {"time_burst": (5, 8, 12), "input_stop": (5, 10, 20), "gradual_degradation": (20, 30, 40)}
    if event_type in local:  # generators/local_benchmark lengths by level (earlier benchmark's constants)
        return local[event_type][("hard", "medium", "easy").index(level)]
    recipe = numalogic_gen.recipe_of(event_type) if event_type in numalogic_gen.TYPES else {}
    if recipe.get("kind") == "causal":
        columns = len(recipe["columns"])
        return columns * (recipe["length"] + 1) + 20 * (columns - 1) + 21
    return int(recipe.get("length", 10))


def plan_events(ticks: pd.DataFrame, cells: Sequence[tuple[str, str]], *, ratio: float, seed: int,
                guard: int = DEFAULT_GUARD, keys: Sequence[tuple[str, str]] | None = None,
                balance: str = "cell", min_per_cell: int = 0, midnight_guard: int = 0,
                lengths: Mapping[tuple[str, str], int] | None = None) -> pd.DataFrame:
    """ticks: scorable ticks (adapter, process, tick, not_ready). cells: (type, level) list.
    midnight_guard: no event minute in the first `midnight_guard` minutes after midnight KST (protocol
    injection.midnightGuardMinutes; the daily arrival dip there would look like an injected drop).
    lengths: event length per (type, level) when it is not `event_length` (row-interval generators: 10 minutes).
    balance='cell' (default): every (type, level) cell asks for the same number of events,
    max(min_per_cell, ratio-based total / cells); events are spread over keys round-robin and fall back to the next key
    when a key has no free room. balance='key': every key gets the same number per cell (at least 1).
    Returns plan: event_id, adapter, process, start_bin, type, level, seed; `plan.attrs` holds requestedPerCell and
    filledPerCell (cells that could not be filled with the evaluable keys show fewer)."""
    if balance not in ("key", "cell"):
        raise ValueError("invalid_balance")
    columns = ["event_id", "adapter", "process", "start_bin", "type", "level", "seed"]
    ready = ticks[ticks["not_ready"].isna()]
    available = {key: np.sort(group["tick"].to_numpy(dtype=np.int64)) for key, group in ready.groupby(["adapter", "process"])}
    if keys is not None:
        available = {key: value for key, value in available.items() if key in set(keys)}
    if not available:
        return pd.DataFrame(columns=columns)
    scorable = sum(len(v) for v in available.values())
    lengths = dict(lengths or {})

    def length_of(event_type, level):
        return int(lengths.get((event_type, level), event_length(event_type, level)))

    mean_length = float(np.mean([length_of(t, l) for t, l in cells]))
    total = max(len(cells), int(round(ratio * scorable / mean_length)))
    rng = np.random.default_rng(seed)
    ordered_keys = sorted(available)
    minutes = {key: available[key] - 1 for key in ordered_keys}  # a tick t scores bins up to t-1
    taken = {key: [] for key in ordered_keys}
    records = []

    def place(key, event_type, level) -> bool:
        length = length_of(event_type, level)
        pool = minutes[key]
        for _ in range(200):
            start = int(pool[rng.integers(len(pool))])
            end = start + length - 1
            if not np.isin(np.arange(start, end + 1), pool).all():
                continue
            if touches_midnight(start, end, midnight_guard):
                continue
            if any(start <= b + guard and a <= end + guard for a, b in taken[key]):
                continue
            taken[key].append((start, end))
            digest = hashlib.sha256(f"{seed}|{key}|{event_type}|{level}|{start}".encode()).hexdigest()[:12]
            records.append({"event_id": f"E{digest}", "adapter": key[0], "process": key[1], "start_bin": start,
                            "type": event_type, "level": level, "seed": int(rng.integers(0, 2**31 - 1))})
            return True
        return False

    if balance == "key":
        requested = max(1, int(round(total / (len(cells) * len(available))))) * len(available)
        for key in ordered_keys:
            order = [(t, l) for t, l in cells for _ in range(requested // len(available))]
            rng.shuffle(order)
            for event_type, level in order:
                place(key, event_type, level)
    else:
        requested = max(int(min_per_cell), max(1, int(round(total / len(cells)))))
        order = [(t, l) for t, l in cells for _ in range(requested)]
        rng.shuffle(order)
        for position, (event_type, level) in enumerate(order):
            for step in range(len(ordered_keys)):
                if place(ordered_keys[(position + step) % len(ordered_keys)], event_type, level):
                    break
    plan = pd.DataFrame(records, columns=columns)
    filled = plan.groupby(["type", "level"]).size()
    plan.attrs["balance"] = balance
    plan.attrs["requestedPerCell"] = int(requested)
    plan.attrs["filledPerCell"] = {f"{t}/{l}": int(filled.get((t, l), 0)) for t, l in cells}
    return plan


def plan_summary(plan: pd.DataFrame) -> dict:
    if not len(plan):
        return {"events": 0, **{k: plan.attrs[k] for k in ("requestedPerCell", "filledPerCell") if k in plan.attrs}}
    return {"events": int(len(plan)), "balance": plan.attrs.get("balance"),
            "requestedPerCell": plan.attrs.get("requestedPerCell"), "filledPerCell": plan.attrs.get("filledPerCell"), "keys": int(plan[["adapter", "process"]].drop_duplicates().shape[0]),
            "byCell": plan.groupby(["type", "level"]).size().rename("n").reset_index().to_dict("records")}
