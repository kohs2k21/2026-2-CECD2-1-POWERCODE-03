"""Transaction-unit clones and removals of the Spike count and Zero-Drop cells (protocol injection.transactionUnit):
the server relation rules see no new violation, partner-key changes are excluded (never a normal false alarm), other
cells are realized as before. Invented two-step transactions only."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from research.evaluation.model_selection import _paths, dataset, injection, realize
from research.evaluation.model_selection import protocol_effect as pe
from research.evaluation.model_selection.tests.fixtures import process_frame

SPLIT = {"train": ["2000-01-03"], "tune": ["2000-01-04"], "eval": ["2000-01-05"]}
KEY_A, KEY_B = ("DB.READER", "P_A"), ("DB.WRITER", "P_B")  # P_A -> P_B in every transaction


@pytest.fixture(scope="module")
def world():
    rows = realize.prepare_rows(process_frame(minutes=40, extras=False))
    clean = pe.segment_clean(rows)
    rules = pe.mine_rules(pe.tx_rows(rows), {tx: "IF1" for tx in clean["tx"]})
    return rows, clean, pe.transaction_index(clean), rules


def _event(key, start, length=5):
    return pd.DataFrame([{"event_id": "e1", "adapter": key[0], "process": key[1], "start_bin": start,
                          "end_bin": start + length - 1}])


def _targets(start, length, arrivals, elapsed=np.nan):
    return pd.DataFrame({"event_id": "e1", "bin": np.arange(start, start + length), "arrivals": float(arrivals),
                         "completions": np.nan, "fail_rate": np.nan, "elapsed_p95": elapsed})


def _effect(world, realized):
    rows, clean, index, rules = world
    changed = realized.rows[realized.rows["event_id"].notna()].assign(batch="b1")
    removed = (pd.DataFrame({"uid": realized.removed["uid"].to_numpy(dtype=np.int64), "batch": "b1"})
               if len(realized.removed) else pd.DataFrame(columns=["uid", "batch"]))
    return pe.cell_effect(changed, removed, clean, index, rules, max_units=500)


def _start(rows, key, minute=15):
    return int(rows.loc[rows["process"] == key[1], "start_bin"].min()) + minute


@pytest.mark.parametrize("key", [KEY_A, KEY_B])
def test_spike_clones_whole_transactions_and_adds_no_new_violation(world, key):
    rows = world[0]
    start = _start(rows, key)
    events, targets = _event(key, start), _targets(start, 5, 15)
    unit = injection.realize_window_targets(rows, events, targets, seed=3, transaction_unit=True)
    per_row = injection.realize_window_targets(rows, events, targets, seed=3)
    clones = unit.rows[unit.rows["origin"] == "clone"]
    partners = unit.rows[unit.rows["origin"] == injection.PARTNER]
    assert len(clones) and len(partners) == len(clones)  # one partner step per two-step transaction
    assert set(partners["transactionId"]) == set(clones["transactionId"])
    assert set(zip(partners["adapter"], partners["process"])) == ({KEY_A, KEY_B} - {key})
    assert not partners["injected"].any() and (partners["event_id"] == "e1").all()
    # the step gaps of the source transaction are kept (the same START move for every step)
    source = rows.set_index("uid")
    for tx, group in pd.concat([clones, partners]).groupby("transactionId"):
        moved = group["startTime"].to_numpy() - source.loc[group["clone_of"].astype("int64"), "startTime"].to_numpy()
        assert len(set(moved)) == 1 and len(group) == 2
    # the event key's clones and its G7 bins are the same as with row clones
    pd.testing.assert_frame_equal(unit.bins, per_row.bins)
    assert unit.log["transactionUnit"]["partnerClones"] == len(partners)
    before, after = _effect(world, per_row), _effect(world, unit)
    assert before["unitsWithNewServerViolation"] > 0  # row clones: the one-step transaction breaks the rules
    assert after["unitsWithNewServerViolation"] == 0 and after["unitsWithNewViolation"] == 0
    assert after["bySource"]["clone"]["units"] == len(clones)


@pytest.mark.parametrize("key", [KEY_A, KEY_B])
def test_zero_drop_removes_whole_transactions_and_adds_no_new_violation(world, key):
    rows = world[0]
    start = _start(rows, key)
    events, targets = _event(key, start), _targets(start, 5, 0)
    unit = injection.realize_window_targets(rows, events, targets, seed=3, transaction_unit=True)
    per_row = injection.realize_window_targets(rows, events, targets, seed=3)
    removed_tx = set(per_row.removed["transactionId"])
    assert len(removed_tx) and set(unit.removed["transactionId"]) == removed_tx
    assert len(unit.removed) == 2 * len(per_row.removed)  # both steps of every stopped transaction
    gone = rows[rows["transactionId"].isin(removed_tx)]
    assert set(gone["uid"]) == set(unit.removed["uid"])
    assert not unit.rows["uid"].isin(gone["uid"]).any()
    pd.testing.assert_frame_equal(unit.bins, per_row.bins)  # G7 (zero minutes) stays on the event key
    before, after = _effect(world, per_row), _effect(world, unit)
    assert before["unitsWithNewServerViolation"] == len(removed_tx)  # the other step loses its partner
    assert after["unitsWithNewServerViolation"] == 0 and after["unitsWithNewViolation"] == 0


def test_spike_elapsed_keeps_the_elapsed_change_on_the_event_key(world):
    rows = world[0]
    start = _start(rows, KEY_A)
    events = _event(KEY_A, start)
    targets = _targets(start, 5, 15, elapsed=50_000.0)
    unit = injection.realize_window_targets(rows, events, targets, seed=3, transaction_unit=True)
    partners = unit.rows[unit.rows["origin"] == injection.PARTNER]
    source = rows.set_index("uid")
    assert len(partners)
    # partner steps keep their source elapsed; only the event key's rows are stretched
    assert np.allclose(partners["elapsed_ms"].to_numpy(),
                       source.loc[partners["clone_of"].astype("int64"), "elapsed_ms"].to_numpy())
    stretched = unit.rows[unit.rows["changed"].str.contains("endTime")]
    assert len(stretched) and set(zip(stretched["adapter"], stretched["process"])) == {KEY_A}
    effect = _effect(world, unit)
    assert effect["unitsWithNewServerViolation"] == 0  # the time-order flags may move with the stretch; rules do not


def test_realize_rows_keep_their_columns_and_other_types_stay_per_row(world):
    rows = world[0]
    start = _start(rows, KEY_A)
    done = realize.realize(rows[rows["process"] == "P_A"], _event(KEY_A, start), _targets(start, 5, 15), seed=3)
    assert "clone_shift" not in done.rows and "clone_shift" not in done.removed
    assert done.clone_shift is not None and set(done.clone_shift.index) == set(done.rows.loc[done.rows["origin"] == "clone", "uid"])
    protocol = _paths.load_protocol()
    unit_types = injection.transaction_unit_types(protocol)
    assert unit_types == {"sudden_spike_count", "sudden_spike_count_elapsed", "zero_drop_global", "zero_drop",
                          "spike_amplitude", "zero_drop_platform", "sharp_drop_platform", "throughput_decline_creep",
                          "throughput_decline_amplitude", "sudden_spike_count_elapsed_mean"}
    assert not unit_types & {"gradual_drift", "feature_mismatch_window", "partial_drop"}
    assert not unit_types & {c["type"] for c in protocol["injection"]["cells"]
                             if c["generator"] not in ("numalogic", "gutentag")}
    # a drift-like target (elapsed only) gives the same rows either way: no clone, no removal, nothing spread
    drift = _targets(start, 5, np.nan, elapsed=50_000.0)
    one = injection.realize_window_targets(rows, _event(KEY_A, start), drift, seed=3, transaction_unit=True)
    two = injection.realize_window_targets(rows, _event(KEY_A, start), drift, seed=3)
    pd.testing.assert_frame_equal(one.rows, two.rows)
    assert one.log["transactionUnit"]["partnerClones"] == one.log["transactionUnit"]["partnerRemoved"] == 0


@pytest.fixture(scope="module")
def base():
    frame = process_frame(minutes=3 * 1440, per_minute=1, extras=False, start="2000-01-03 00:00:00", seed=8)
    return dataset.load(None, SPLIT, "fx", frame=frame)


@pytest.mark.parametrize("cell_type,arrivals", [("sudden_spike_count", 8), ("zero_drop", 0)])
def test_partner_key_changes_are_excluded_never_normal(base, tmp_path, cell_type, arrivals):
    context = injection.BuildContext(base, _paths.load_protocol(), tmp_path, None, 11, "eval")
    rows = base.segment_rows("eval")
    start = int(rows.loc[rows["process"] == "P_A", "start_bin"].iloc[len(rows) // 4])
    realized = injection.realize_window_targets(rows, _event(KEY_A, start, 10), _targets(start, 10, arrivals), seed=11,
                                                transaction_unit=True)
    realized.events = injection._event_frame(injection.Cell("numalogic", cell_type, "medium"), 0, realized.events)
    patch = injection._patch(context, realized)
    window = patch.window
    partner = window[(window["process"] == "P_B").to_numpy()]
    assert len(partner) and partner["changed"].any()  # the partner key's windows did change
    assert not partner["injected"].any()
    assert partner.loc[partner["changed"], "excluded"].all()  # changed partner ticks never count as normal
    target = window[(window["process"] == "P_A").to_numpy()]
    assert target["injected"].any()
    # the clean partner ticks are replaced by the patch (so the unchanged clean values cannot be scored as well)
    replaced = patch.window_removed[patch.window_removed["process"] == "P_B"]
    assert set(partner.loc[partner["changed"], "tick"]) <= set(replaced["tick"])
    for kind, table in patch.rows.items():  # row frame: partner rows are touched, not labelled
        on_b = table[(table["process"] == "P_B").to_numpy()]
        assert not on_b["injected"].any() and on_b["excluded"].all()


@pytest.mark.parametrize("arrivals", [15, 0])
def test_partner_rows_on_another_event_of_the_batch_are_counted(world, arrivals):
    rows = world[0]
    start = _start(rows, KEY_A)
    events = pd.concat([_event(KEY_A, start), _event(KEY_B, start).assign(event_id="e2")], ignore_index=True)
    targets = pd.concat([_targets(start, 5, arrivals), _targets(start, 5, arrivals).assign(event_id="e2")],
                        ignore_index=True)
    unit = injection.realize_window_targets(rows, events, targets, seed=3, transaction_unit=True)
    info = unit.log["transactionUnit"]
    if arrivals:  # clones of each key land inside the other event's interval
        assert info["partnerRowsInEventInterval"] > 0 and info["eventsHitByPartnerRows"] == 2
    else:  # both stops: a step already removed by its own event is not removed twice
        assert info["partnerRemoved"] < len(unit.removed)
    assert unit.rows["uid"].is_unique and not unit.removed["uid"].duplicated().any()
    assert _effect(world, unit)["unitsWithNewServerViolation"] == 0


def test_rows_of_the_event_key_in_the_source_transaction_are_never_partner_clones(world):
    rows = world[0]
    start = _start(rows, KEY_A)
    # every transaction gets a second (failed) P_A row: a retry of the event key's step
    retry = rows[rows["process"] == "P_A"].copy()
    retry["uid"] = retry["uid"] + 10_000_000
    retry["status"] = "F"
    retry["startTime"] = retry["startTime"] + pd.Timedelta(milliseconds=1)
    with_retry = pd.concat([rows, retry], ignore_index=True)
    unit = injection.realize_window_targets(with_retry, _event(KEY_A, start), _targets(start, 5, 15), seed=3,
                                            transaction_unit=True, lookback=10)
    clones = unit.rows[unit.rows["origin"] == "clone"]
    partners = unit.rows[unit.rows["origin"] == injection.PARTNER]
    assert len(clones) and len(partners) == len(clones)  # one P_B step per clone, no P_A retry
    assert set(zip(partners["adapter"], partners["process"])) == {KEY_B}
    on_key = unit.rows[(unit.rows["process"] == "P_A").to_numpy() & unit.rows["event_id"].notna().to_numpy()]
    assert len(on_key) == len(clones)  # the event key's injected rows are the clones only
    assert not (partners["status"] == "F").any()


def test_delayed_completions_are_recorded_at_their_landing_minute(world):
    """A completions decrease moves END of rows to just after the event (realize note 3): `landing_bins` records that
    minute with the rows that landed there and the key's realized completions / elapsed p95 (validity GR judges it)."""
    rows = world[0]
    start = _start(rows, KEY_A)
    targets = _targets(start, 5, np.nan).assign(completions=0.0)
    out = injection.realize_window_targets(rows, _event(KEY_A, start), targets, seed=3)
    delayed = sum(e["completionsDelayed"] for e in out.log["realize"])
    assert delayed > 0
    landing = out.landing
    assert list(landing["bin"]) == [start + 5] and int(landing["rows_landed"].sum()) == delayed
    assert landing["completions"].iloc[0] >= delayed and landing["completions"].iloc[0] > landing["completions_before"].iloc[0]
    assert landing["elapsed_p95"].iloc[0] > landing["elapsed_p95_before"].iloc[0]
    # an arrivals-only spike lands nothing outside its interval when the clones end inside it
    none = injection.realize_window_targets(rows, _event(KEY_A, start), _targets(start, 5, np.nan, elapsed=50_000.0), seed=3)
    assert list(none.landing.columns) == injection.LANDING_COLUMNS and not len(none.landing)


def test_multiply_elapsed_uses_the_multiplied_rows_not_a_matched_p95(world):
    """1-b attempt 3: rows completing in each event minute get elapsed x factor; END held in its minute and START moved
    earlier when needed (startTime then in `changed`); the window p95 is not forced to a target."""
    rows = world[0]
    start = _start(rows, KEY_A)
    event = _event(KEY_A, start)
    factors = pd.DataFrame({"event_id": "e1", "bin": np.arange(start, start + 5), "factor": [1.0, 2.0, 3.0, 2.0, 1.0]})
    subset = rows[rows["process"] == "P_A"]
    done = realize.multiply_elapsed(subset, event, factors)
    before = subset.set_index("uid")
    after = done.rows.set_index("uid")
    hit = after[after["event_id"].notna()]
    assert len(hit) and set(hit["end_bin"]) <= {start + 1, start + 2, start + 3}
    want = before.loc[hit.index, "end_bin"].map({start + 1: 2.0, start + 2: 3.0, start + 3: 2.0})
    assert np.allclose(hit["elapsed_ms"].to_numpy(), np.round(before.loc[hit.index, "elapsed_ms"].to_numpy() * want.to_numpy()))
    assert (hit["end_bin"].to_numpy() == before.loc[hit.index, "end_bin"].to_numpy()).all()  # END minute kept
    moved = hit["startTime"].to_numpy() != before.loc[hit.index, "startTime"].to_numpy()
    assert (hit.loc[moved, "changed"].str.contains("startTime")).all()
    assert not (hit.loc[~moved, "changed"].str.contains("startTime")).any()
