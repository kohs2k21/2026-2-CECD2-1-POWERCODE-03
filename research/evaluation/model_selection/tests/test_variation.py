"""Stage 2: time-of-day variation (`variation`) and the time-of-day robust z (`hour_rule`)."""
import numpy as np
import pandas as pd

from research.evaluation.model_selection import models, variation

# hour_rule registers `robust_z_hour` in the shared registry when imported: imported inside the test only, so the
# other test files (collected first) see the default registry


def _frame(transactions: int = 2000, rows_per_tx: int = 2) -> pd.DataFrame:
    rng = np.random.default_rng(0)
    start = pd.Timestamp("2026-01-05 00:00:00") + pd.to_timedelta(rng.integers(0, 86_400, transactions), unit="s")
    records = []
    for i, s in enumerate(start):
        for j in range(rows_per_tx):
            begin = s + pd.Timedelta(seconds=3 * j)
            records.append({"transactionId": f"T{i}", "adapterType": "A", "processId": f"P{j}", "status": "S",
                            "startTime": begin, "endTime": begin + pd.Timedelta(milliseconds=1000)})
    frame = pd.DataFrame(records)
    frame["elapsed_ms"] = (frame["endTime"] - frame["startTime"]).dt.total_seconds() * 1000
    frame["day"] = frame["startTime"].dt.strftime("%Y-%m-%d")
    return frame


def test_strength_zero_returns_the_same_frame():
    frame = _frame(50)
    out, counts = variation.apply(frame, 1, 1)
    assert out is frame and counts["rowsOut"] == len(frame)


def test_variation_keeps_transactions_whole_and_follows_the_day_curve():
    frame = _frame()
    out, counts = variation.apply(frame, 10, 2.25, seed=3)
    # whole transactions: every kept / copied transaction id still has both rows
    assert (out.groupby("transactionId").size() == 2).all()
    assert any("#v1" in t for t in out["transactionId"])
    hour = out["startTime"].dt.hour
    peak, low = (hour.between(12, 15)).sum(), (hour.between(0, 3)).sum()
    assert peak > 4 * low  # peak / low arrivals ratio 10 at the centres, smoothed over 4 hours
    assert 0.8 < len(out) / len(frame) < 1.2  # the day's total stays about the same
    peak_elapsed = out.loc[out["startTime"].dt.hour == 14, "elapsed_ms"].median()
    low_elapsed = out.loc[out["startTime"].dt.hour == 2, "elapsed_ms"].median()
    assert 2.0 < peak_elapsed / low_elapsed < 2.3  # elapsed peak / low ratio 2.25
    # the transaction is stretched as a whole: the second row still starts after the first one ends
    ordered = out.sort_values(["transactionId", "processId"])
    first, second = ordered[ordered["processId"] == "P0"], ordered[ordered["processId"] == "P1"]
    assert (second["startTime"].to_numpy() >= first["endTime"].to_numpy()).all()
    original = variation.original_transaction(pd.Series(["T1#v2", "T3", None]))
    assert original.iloc[:2].tolist() == ["T1", "T3"] and pd.isna(original.iloc[2])


def _ticks(hours_values):
    """Window ticks of one key: for each (hour, arrivals) 30 ticks in that KST hour."""
    rows = []
    for hour, arrivals in hours_values:
        for minute in range(30):
            tick = (hour - 9) % 24 * 60 + minute  # UTC epoch minute of that KST hour on 1970-01-01
            rows.append({"adapter": "A", "process": "P", "tick": tick, "arrivals_w": arrivals, "arrivals_5": arrivals / 6,
                         "backlog_w": 0.0, "fail_rate_w": 0.0, "elapsed_p95_w": 1000.0, "elapsed_shift": 0.0})
    return pd.DataFrame(rows)


def test_hour_rule_uses_hour_reference_and_falls_back_to_key_reference():
    from research.evaluation.model_selection import hour_rule

    assert list(hour_rule.kst_hour(np.array([0, 15 * 60]))) == [9, 0]
    train = _ticks([(14, 300.0), (2, 30.0)])
    reference = {"k": {"adapterType": "A", "processId": "P", "median": [np.log1p(100.0), np.log1p(100 / 6), 0, 0,
                                                                         np.log1p(1000.0), 0], "mad": [0.1] * 6}}
    adapter = models.REGISTRY["robust_z_hour"]
    model = adapter.fit(models.Inputs(np.zeros((len(train), 6)), train, {"referenceTable": reference}), {}, 0, 1)
    test = pd.concat([_ticks([(14, 300.0)]).head(1), _ticks([(2, 30.0)]).head(1), _ticks([(8, 300.0)]).head(1)],
                     ignore_index=True)
    scores = models.checked_scores(adapter, model, models.Inputs(np.zeros((3, 6)), test))
    assert scores[0] == 0 and scores[1] == 0  # each hour's own normal level -> z 0
    assert scores[2] > 5  # hour 8 has no training ticks -> the key's one reference (100) -> 300 is far


def test_cascade_event_puts_the_drop_right_after_the_creep():
    from research.evaluation.model_selection import cascade

    def fake_make(series, plan, basis, elapsed_mode, record):  # creep: elapsed 60 bins, drop: arrivals 10 bins
        n = 60 if plan["type"] == cascade.CREEP else 10
        bins = np.arange(int(plan["start_bin"]), int(plan["start_bin"]) + n)
        column = "elapsed_p95" if plan["type"] == cascade.CREEP else "arrivals"
        target = pd.DataFrame({"event_id": plan["event_id"], "bin": bins, "arrivals": np.nan, "elapsed_p95": np.nan,
                               "completions": np.nan, "failures": np.nan})
        target[column] = 1.0
        event = {"event_id": plan["event_id"], "type": plan["type"], "changed": True, "start_bin": int(bins[0]),
                 "end_bin": int(bins[-1]), "note": "", "g7_target_arrivals": 1.0, "target_multiple": 0.33,
                 "zero_minute_share": 0.0, "capped_minutes": 0}
        return event, target

    event, target = cascade.make_cascade_event(None, {"event_id": "e", "type": cascade.CASCADE_TYPE, "start_bin": 100},
                                               {}, _make=fake_make)
    assert (event["start_bin"], event["drop_start_bin"], event["end_bin"]) == (100, 160, 169)
    assert target["bin"].tolist() == list(range(100, 170))
    assert target.loc[target["bin"] < 160, "elapsed_p95"].notna().all() and target.loc[target["bin"] < 160, "arrivals"].isna().all()
    assert target.loc[target["bin"] >= 160, "arrivals"].notna().all()
    protocol = cascade.patched_protocol({"injection": {"cells": [{"generator": "gutentag", "type": cascade.CREEP,
                                                                  "role": "aux", "points": ["hard"]}],
                                                       "transactionUnit": {"types": ["x"]}}})
    assert protocol["injection"]["cells"][-1]["type"] == cascade.CASCADE_TYPE
    assert cascade.CASCADE_TYPE in protocol["injection"]["transactionUnit"]["types"]
