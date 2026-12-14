"""realize (targets -> rows -> server aggregation), metrics (budgets, grouped alerts, event recall), difficulty, baselines."""
import math

import numpy as np
import pandas as pd
import pytest

from research.evaluation.model_selection import baselines, data, difficulty, events, metrics, realize, windows
from research.evaluation.model_selection.tests.fixtures import process_frame


def _rows():
    frame = process_frame(minutes=120, per_minute=6, extras=False, keys=(("DB.READER", "P_A"),))
    return realize.prepare_rows(frame)


def _bins(rows):
    return windows.bin_table(windows.aggregate_fast(rows)).set_index("bin")


def test_realize_hits_arrival_zero_and_elapsed_targets():
    rows = _rows()
    bins = _bins(rows)
    first = int(bins.index.min())
    spike = list(range(first + 20, first + 30))
    stop = list(range(first + 50, first + 53))
    slow = list(range(first + 80, first + 90))
    ev = pd.DataFrame([
        {"event_id": "S", "adapter": "DB.READER", "process": "P_A", "start_bin": spike[0], "end_bin": spike[-1]},
        {"event_id": "Z", "adapter": "DB.READER", "process": "P_A", "start_bin": stop[0], "end_bin": stop[-1]},
        {"event_id": "D", "adapter": "DB.READER", "process": "P_A", "start_bin": slow[0], "end_bin": slow[-1]}])
    targets = pd.concat([
        pd.DataFrame({"event_id": "S", "bin": spike, "arrivals": [18.0] * 10}),
        pd.DataFrame({"event_id": "Z", "bin": stop, "arrivals": [0.0] * 3}),
        pd.DataFrame({"event_id": "D", "bin": slow, "elapsed_p95": (bins.loc[slow, "elapsed_p95"] * 3).to_numpy()})],
        ignore_index=True)
    result = realize.realize(rows, ev, targets, seed=1)
    gap = realize.realized_gap(result.rows, ev, targets).set_index(["event_id", "channel"])
    assert gap.loc[("S", "arrivals"), "meanAbsDiff"] == 0
    assert gap.loc[("Z", "arrivals"), "meanAbsDiff"] == 0
    # rows are chosen by END minute (where the server reads p95), so short elapsed values reach the target
    assert gap.loc[("D", "elapsed_p95"), "maxRelDiff"] < 0.05
    log = {entry["event_id"]: entry for entry in result.log}
    assert log["S"]["cloned"] == 120 and log["Z"]["removed"] == 18
    clones = result.rows[result.rows["origin"] == "clone"]
    assert len(clones) == 120 and clones["injected"].all() and clones["transactionId"].str.startswith("clone:").all()
    assert (result.removed["event_id"] == "Z").all() and len(result.removed) == 18
    untouched = result.rows[result.rows["event_id"].isna()]
    assert not untouched["injected"].any()


def test_realize_elapsed_keeps_end_minute_and_stretches_once():
    frame = process_frame(minutes=60, per_minute=3, extras=False, keys=(("DB.READER", "P_A"),))
    frame["endTime"] = frame["startTime"] + pd.Timedelta(seconds=40)  # long rows: stretching END would leave the minute
    frame["elapsed_ms"] = 40_000.0
    rows = realize.prepare_rows(frame)
    bins = _bins(rows)
    first = int(bins.index.min())
    block = list(range(first + 20, first + 30))
    ev = pd.DataFrame([{"event_id": "D", "adapter": "DB.READER", "process": "P_A", "start_bin": block[0], "end_bin": block[-1]}])
    targets = pd.DataFrame({"event_id": "D", "bin": block, "elapsed_p95": [120_000.0] * 10})
    result = realize.realize(rows, ev, targets, seed=1)
    changed = result.rows[result.rows["event_id"] == "D"].set_index("uid")
    original = rows.set_index("uid").loc[changed.index]
    assert (changed["end_bin"] == original["end_bin"]).all()  # END minute kept
    assert np.allclose(changed["elapsed_ms"], 120_000) and changed.index.is_unique  # stretched once, exactly x3
    assert result.log[0]["elapsedStartShifted"] > 0 and (changed["startTime"] < original["startTime"]).all()
    gap = realize.realized_gap(result.rows, ev, targets)
    assert gap.loc[0, "missingRealized"] == 0 and gap.loc[0, "maxRelDiff"] < 1e-6


def test_realize_clones_after_removal_touch_only_their_event():
    frame = process_frame(minutes=120, per_minute=6, extras=False)
    rows = realize.prepare_rows(frame)
    first = int(rows["start_bin"].min())
    stop = list(range(first + 10, first + 13))
    spike = list(range(first + 60, first + 65))
    ev = pd.DataFrame([{"event_id": "Z", "adapter": "DB.READER", "process": "P_A", "start_bin": stop[0], "end_bin": stop[-1]},
                       {"event_id": "S", "adapter": "DB.WRITER", "process": "P_B", "start_bin": spike[0], "end_bin": spike[-1]}])
    targets = pd.concat([pd.DataFrame({"event_id": "Z", "bin": stop, "arrivals": [0.0] * 3}),
                         pd.DataFrame({"event_id": "S", "bin": spike, "arrivals": [20.0] * 5,
                                       "elapsed_p95": [20_000.0] * 5})], ignore_index=True)
    result = realize.realize(rows, ev, targets, seed=1)
    labelled = result.rows[result.rows["event_id"] == "S"]
    # clone labels must not collide with labels of rows kept after the removal (those rows are elsewhere in time)
    assert (labelled["process"] == "P_B").all() and labelled["end_bin"].between(spike[0], spike[-1]).all()
    assert result.rows["uid"].is_unique


def test_realize_completion_backlog_and_failures():
    rows = _rows()
    bins = _bins(rows)
    first = int(bins.index.min())
    block = list(range(first + 40, first + 45))
    ev = pd.DataFrame([{"event_id": "M", "adapter": "DB.READER", "process": "P_A", "start_bin": block[0], "end_bin": block[-1]}])
    targets = pd.DataFrame({"event_id": "M", "bin": block, "completions": [2.0] * 5, "fail_rate": [0.5] * 5})
    result = realize.realize(rows, ev, targets, seed=3)
    after = _bins(result.rows)
    assert (after.loc[block, "completions"] == 2).all()
    assert (after.loc[block, "fail_rate"] == 0.5).all()
    assert (after.loc[block, "arrivals"] == bins.loc[block, "arrivals"]).all()  # arrivals unchanged
    assert result.log[0]["completionsDelayed"] > 0


def test_row_effects_label_only_chosen_rows():
    rows = _rows()
    first = int(rows["start_bin"].min())
    effects = pd.DataFrame([{"event_id": "R", "adapter": "DB.READER", "process": "P_A", "start_bin": first + 10,
                             "end_bin": first + 20, "kind": "elapsed_factor", "value": 3.0, "max_rows": 5},
                            {"event_id": "C", "adapter": "DB.READER", "process": "P_A", "start_bin": first + 60,
                             "end_bin": first + 70, "kind": "count_loss", "value": 0.5, "max_rows": 4}])
    out = realize.apply_row_effects(rows, effects, seed=2)
    changed = out[out["event_id"] == "R"]
    assert len(changed) == 5
    ratio = changed["elapsed_ms"].to_numpy() / rows.loc[changed.index, "elapsed_ms"].to_numpy()
    assert np.allclose(ratio, 3.0, rtol=1e-3)
    assert (out.loc[out["event_id"] == "C", "successCount"] == 5).all()
    assert out["injected"].sum() == 9


def _brute_force_stop(units, budget, share):
    """Reference: walk distinct scores high -> low with the server grouping function, stop before first breach."""
    normal = units[~units["injected"]]
    levels = np.unique(normal["score"])[::-1]
    kept = None
    for level in levels:
        episodes = metrics.count_non_injected_episodes(units, level)
        rate = (normal["score"] >= level).mean()
        if episodes > budget or (share is not None and rate > share):
            return kept, "episodes" if episodes > budget else "share"
        kept = level
    return kept, "none"


def test_budget_search_matches_brute_force_with_share_cap():
    rng = np.random.default_rng(0)
    units = pd.DataFrame({"adapter": "A", "process": np.where(np.arange(600) % 2, "P", "Q"), "tick": np.arange(600) // 2,
                          "score": rng.random(600), "injected": False})
    units.loc[100:109, "injected"] = True
    units.loc[100:109, "score"] = 5.0
    for budget, share in ((3, None), (3, 0.01), (40, 0.05), (1000, 0.02)):
        found = metrics.threshold_for_budget(units, per_day=budget, days=1, max_alert_share=share)
        expected, reason = _brute_force_stop(units, budget, share)
        assert found["threshold"] == expected and found["stoppedBy"] == reason, (budget, share)
        assert found["episodes"] == metrics.count_non_injected_episodes(units, expected)
    loose = metrics.threshold_for_budget(units, per_day=1000, days=1, max_alert_share=0.02)
    assert loose["stoppedBy"] == "share" and not loose["episodeBudgetBinding"]
    assert loose["alertShareNonInjected"] <= 0.02


def test_budget_search_non_monotone_counts():
    # alerts at ticks 0, 30, 60 first (3 intervals), then the ticks between join them into one interval:
    ticks = [0, 30, 60] + list(range(5, 60, 5))
    scores = [10.0, 9.0, 8.0] + [1.0] * 11
    units = pd.DataFrame({"adapter": "A", "process": "P", "tick": ticks, "score": scores, "injected": False})
    assert metrics.count_non_injected_episodes(units, 8.0) == 3
    assert metrics.count_non_injected_episodes(units, 1.0) == 1  # more alerts, fewer intervals
    found = metrics.threshold_for_budget(units, per_day=2, days=1, max_alert_share=None)
    # the walk stops at the first breach (3 > 2 at score 8) even though alerting on everything would give 1
    assert found["threshold"] == 9.0 and found["episodes"] == 2 and found["stoppedBy"] == "episodes"
    everything = metrics.threshold_for_budget(units, per_day=3, days=1, max_alert_share=None)
    assert everything["threshold"] == 1.0 and everything["episodes"] == 1 and everything["stoppedBy"] == "none"


def test_event_recall_window_and_delay():
    ev = pd.DataFrame({"event_id": ["a", "b", "c", "d"], "adapter": "A", "process": "P", "start_tick": [100, 300, 500, 700],
                       "end_tick": [109, 309, 509, 709]})
    alerts = pd.DataFrame({"adapter": "A", "process": "P", "tick": [95, 104, 339, 541, 700]})
    scored = metrics.event_recall(ev, alerts, lookback=30)
    # d: tick 700 is the window ending before bin 700, it cannot contain the event
    assert scored["detected"].tolist() == [True, True, False, False]
    assert scored["delay_minutes"].tolist()[:2] == [4.0, 39.0]


def test_rate_recall_f1_prauc():
    labels = np.array([0] * 100 + [1] * 10)
    scores = np.concatenate([np.linspace(0, 1, 100), np.full(10, 2.0)])
    result = metrics.recall_at_rate(labels, scores, 0.01)
    assert result["recall"] == 1.0 and result["observedRate"] <= 0.01
    assert metrics.pr_auc(labels, scores) == pytest.approx(1.0)
    f1 = metrics.f1_at_threshold(labels, scores, 1.5)
    assert f1["f1"] == 1.0
    assert metrics.seed_range([0.2, 0.5, None]) == {"n": 2, "min": 0.2, "max": 0.5, "mean": 0.35}


def test_difficulty_conversion_and_floor():
    values = np.expm1(np.array([5.0, 5.1, 4.9, 5.2, 4.8] * 20))
    scale = difficulty.robust_scale(values)
    assert scale.center == pytest.approx(5.0)
    assert scale.sigma == pytest.approx(1.4826 * 0.1)
    assert difficulty.multiple_of_median(scale, 3) == pytest.approx(np.expm1(5 + 3 * scale.sigma) / np.expm1(5))
    flat = difficulty.robust_scale(np.full(50, 5000.0))
    assert flat.sigma == difficulty.SIGMA_FLOOR and flat.raw_sigma == 0
    table = difficulty.conversion_table({"g": values})
    assert set(["x_median_2", "x_median_3", "x_median_5", "exceed_3"]).issubset(table.columns)
    few = difficulty.key_scale([1.0] * 5, list(values))
    assert few.basis == "adapter"
    ramp = difficulty.gradual_ramp(scale, 3, 60)
    assert ramp[-1] == pytest.approx(math.exp(3 * scale.sigma)) and ramp[0] < ramp[-1]


def test_baselines_rules():
    adapters = pd.Series(["A"] * 100 + ["B"] * 100)
    elapsed = pd.Series(list(range(100)) + list(range(0, 1000, 10)), dtype="float64")
    rule = baselines.RowRule.fit(adapters, elapsed)
    scores = rule.score(adapters, elapsed)
    assert (scores > 1).sum() == 2  # one row per adapter above its p99
    ticks = pd.DataFrame({"adapter": ["A"] * 3, "process": ["P"] * 3, "not_ready": [None] * 3,
                          "arrivals_w": [0.0, 50.0, 10.0], "elapsed_p95_w": [100.0, 100.0, 900.0]})
    rules = baselines.WindowRules({("A", "P"): {"arrivals_w": 20.0, "elapsed_p95_w": 300.0}}, {("A", "P"): 10.0})
    out = rules.scores(ticks)
    assert out["rule_zero"].tolist() == [2.0, 0.0, 0.0]
    assert out["rule_spike"].iloc[1] > 1 and out["rule_slow"].iloc[2] > 1
    z = pd.DataFrame({f"{n}_z": [1.0, -4.0] for n in ("arrivals_w", "arrivals_5", "backlog_w", "fail_rate_w",
                                                       "elapsed_p95_w", "elapsed_shift")})
    assert baselines.robust_z_max(z).tolist() == [1.0, 4.0]


def test_plan_events_do_not_overlap():
    ticks = pd.DataFrame({"adapter": "A", "process": "P", "tick": np.arange(1000, 3000), "not_ready": None})
    cells = [("sudden_spike_count", "medium"), ("zero_drop", "easy"), ("gradual_drift", "hard")]
    plan = events.plan_events(ticks, cells, ratio=0.05, seed=4)
    assert len(plan) >= 3
    spans = sorted((s, s + events.event_length(t, l) - 1) for s, t, l in zip(plan["start_bin"], plan["type"], plan["level"]))
    for (a, b), (c, d) in zip(spans, spans[1:]):
        assert c > b + events.DEFAULT_GUARD
    assert plan["event_id"].is_unique
    many = pd.concat([ticks.assign(process=f"P{i}") for i in range(6)])
    by_key = events.plan_events(many, cells, ratio=0.01, seed=4, balance="key")
    by_cell = events.plan_events(many, cells, ratio=0.01, seed=4, balance="cell")
    assert len(by_key) == 18 and len(by_cell) == 3  # key balance forces >= 1 per cell per key; cell balance keeps the ratio
    assert by_cell.groupby(["type", "level"]).size().tolist() == [1, 1, 1]
    # minimum per cell raises the count; a cell that cannot be filled reports how many were placed
    floor = events.plan_events(many, cells, ratio=0.01, seed=4, min_per_cell=5)
    assert floor.attrs["requestedPerCell"] == 5 and set(floor.attrs["filledPerCell"].values()) == {5}
    short = ticks[ticks["tick"] < 1100]  # 100 minutes on one key: at most one 30-minute zero drop fits with the guard
    tight = events.plan_events(short, [("zero_drop", "easy")], ratio=0.01, seed=4, min_per_cell=30)
    assert tight.attrs["requestedPerCell"] == 30 and tight.attrs["filledPerCell"]["zero_drop/easy"] < 30


def test_threshold_at_rate_ties_never_exceed_rate():
    scores = np.array([0.0] * 90 + [5.0] * 8 + [9.0] * 2)
    assert metrics.threshold_at_rate(scores, 0.05) == 9.0  # 5.0 would alert 10% (ties), so move up to 9.0
    assert metrics.threshold_at_rate(scores, 0.10) == 5.0
    assert metrics.threshold_at_rate(np.full(50, 3.0), 0.01) > 3.0  # all tied: nothing may alert


def test_event_recall_across_keys():
    ev = pd.DataFrame({"event_id": ["a", "b", "c"], "adapter": ["A", "A", "B"], "process": ["P", "Q", "P"],
                       "start_tick": [100, 100, 100], "end_tick": [109, 109, 109]})
    alerts = pd.DataFrame({"adapter": ["A", "B"], "process": ["Q", "Q"], "tick": [105, 105]})  # B/Q is not B/P
    scored = metrics.event_recall(ev, alerts, lookback=30).set_index("event_id")
    assert scored["detected"].to_dict() == {"a": False, "b": True, "c": False}


def test_exclusion_mask_and_tune_eval_split():
    from research.evaluation.model_selection import evaluate

    rng = np.random.default_rng(5)
    def units(shift):
        frame = pd.DataFrame({"adapter": "A", "process": np.where(np.arange(400) % 2, "P", "Q"), "tick": np.arange(400) // 2,
                              "score": rng.random(400) + shift, "injected": False, "excluded": False})
        frame.loc[10:19, ["injected", "score"]] = [True, 3.0]
        frame.loc[50:59, ["excluded", "score"]] = [True, 9.0]  # real-failure windows with very high scores
        return frame
    tune = units(0.0)
    with_mask = metrics.threshold_for_budget(tune, per_day=1000, days=1, max_alert_share=0.02)
    without = metrics.threshold_for_budget(tune.drop(columns="excluded"), per_day=1000, days=1, max_alert_share=0.02)
    assert with_mask["excludedUnits"] == 10 and with_mask["threshold"] < without["threshold"]
    assert metrics.excluded_alerts(tune, with_mask["threshold"]) == {"excludedUnits": 10, "excludedAlerts": 10}
    labels, scores = tune["injected"].astype(int), tune["score"]
    assert metrics.pr_auc(labels, scores, tune["excluded"]) == pytest.approx(1.0)
    assert metrics.pr_auc(labels, scores) < 1.0
    # thresholds come from the tuning scores and are applied unchanged to evaluation scores
    thresholds = evaluate.fit_thresholds(tune, per_day=1000, days=1, max_alert_share=0.02, rate=0.02)
    shifted = units(0.5)  # evaluation scores drift up: the fixed threshold now alerts more than 2%
    result = evaluate.score_eval(shifted, thresholds, days=1)
    assert result["budget"]["threshold"] == thresholds["budget"]
    assert result["budget"]["alertShareNonInjected"] > 0.02 and result["excludedUnits"] == 10
    assert result["budget"]["excludedAlerts"] == 10 and result["rate"]["recall"] == 1.0
    # events whose interval [start + 1, end + W] meets an excluded tick (ticks 25..29 of process P/Q) are counted
    ev = pd.DataFrame({"event_id": ["x", "y"], "adapter": "A", "process": ["P", "P"], "start_tick": [20, 100],
                       "end_tick": [22, 105]})
    assert evaluate.score_eval(shifted, thresholds, ev, days=1, lookback=5)["eventsTouchingExcluded"] == 1


def test_realize_clones_normal_rows_only_and_skips_non_slowdowns():
    frame = process_frame(minutes=60, per_minute=6, extras=False, keys=(("DB.READER", "P_A"),))
    frame["status"] = frame["status"].astype("object")
    frame.loc[frame.index % 3 == 0, "status"] = "F"
    rows = realize.prepare_rows(frame)
    first = int(rows["start_bin"].min())
    block = list(range(first + 20, first + 25))
    ev = pd.DataFrame([{"event_id": "S", "adapter": "DB.READER", "process": "P_A", "start_bin": block[0], "end_bin": block[-1]},
                       {"event_id": "D", "adapter": "DB.READER", "process": "P_A", "start_bin": first + 40, "end_bin": first + 44}])
    bins = _bins(rows)
    targets = pd.concat([pd.DataFrame({"event_id": "S", "bin": block, "arrivals": [15.0] * 5}),
                         pd.DataFrame({"event_id": "D", "bin": list(range(first + 40, first + 45)),
                                       "elapsed_p95": (bins.loc[first + 40:first + 44, "elapsed_p95"] * 0.5).to_numpy()})],
                        ignore_index=True)
    result = realize.realize(rows, ev, targets, seed=2)
    clones = result.rows[result.rows["origin"] == "clone"]
    assert len(clones) and (clones["status"] == "S").all() and clones["clone_of"].notna().all()
    assert not (result.rows["event_id"] == "D").any()  # factor < 1: nothing changed, nothing labelled
    assert {u["reason"] for u in result.log[1]["unrealized"]} == {"factor_not_above_1"}


def test_realize_lists_rows_touched_only_through_their_predecessor():
    frame = process_frame(minutes=60, per_minute=4, extras=False)  # P_B depends on P_A in the same transaction
    rows = realize.prepare_rows(frame)
    first = int(rows["start_bin"].min())
    stop = [first + 20, first + 21, first + 22]
    ev = pd.DataFrame([{"event_id": "Z", "adapter": "DB.READER", "process": "P_A", "start_bin": stop[0], "end_bin": stop[-1]}])
    targets = pd.DataFrame({"event_id": "Z", "bin": stop, "arrivals": [0.0] * 3})
    result = realize.realize(rows, ev, targets, seed=1)
    removed_tx = set(result.removed["transactionId"].astype("object"))
    successors = result.rows[(result.rows["process"] == "P_B")
                             & result.rows["transactionId"].astype("object").isin(removed_tx)]
    assert len(result.removed) == 12 and len(successors) == 12
    assert set(result.indirect["uid"]) == set(successors["uid"]) and (result.indirect["event_id"] == "Z").all()
    assert not result.rows.loc[result.rows["uid"].isin(result.indirect["uid"]), "injected"].any()
    gap, found = data.predecessor_gap(result.rows)  # their B values really changed: predecessor gone
    assert not found[result.rows["uid"].isin(result.indirect["uid"])].any()
