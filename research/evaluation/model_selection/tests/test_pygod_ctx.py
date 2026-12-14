"""4-b attempt 5: PyGOD contextual outliers (generators/pygod_ctx.py) and their row realization (injection)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from research.evaluation.model_selection import _paths, injection, validity, windows
from research.evaluation.model_selection.generators import pygod_ctx


def test_substitute_takes_the_farthest_candidate_in_order():
    x = np.array([5.0, 1.0, 9.0, 6.0, 2.0])
    # node 0 (5): candidates 1 (1) and 3 (6) -> farthest 1; node 3 (6): candidates 0 (now 1) and 2 (9) -> 0 (dist 5)
    out = pygod_ctx.substitute(x, [0, 3], [[1, 3], [0, 2]])
    assert out.tolist() == [1.0, 1.0, 9.0, 1.0, 2.0]
    assert x.tolist() == [5.0, 1.0, 9.0, 6.0, 2.0]  # the input is not changed
    two = pygod_ctx.substitute(np.array([[0.0, 0.0], [3.0, 4.0], [1.0, 1.0]]), [2], [[0, 1]])
    assert two[2].tolist() == [3.0, 4.0]  # Euclidean over attribute columns
    assert pygod_ctx.substitute(np.array([2.0, 2.0, 2.0]), [0], [[1, 2]]).tolist() == [2.0, 2.0, 2.0]  # ties: first


def test_substitute_source_matches_substitute_and_standardize():
    rng = np.random.default_rng(3)
    for _ in range(20):
        x = np.column_stack([rng.normal(size=15), rng.integers(0, 2, 15)])
        outliers = rng.permutation(15)[:6]
        candidates = [rng.permutation(15)[:4] for _ in outliers]
        z = pygod_ctx.standardize(x)
        assert np.allclose(z[pygod_ctx.substitute_source(z, outliers, candidates)], pygod_ctx.substitute(z, outliers, candidates))
    z = pygod_ctx.standardize(np.array([[1.0, 0.0], [3.0, 0.0]]))
    assert z[:, 1].tolist() == [0.0, 0.0] and z[:, 0].tolist() == [-1.0, 1.0]  # a constant column -> 0


def test_points_follow_the_written_rule():
    import re

    protocol = _paths.load_protocol()
    entries = {c["type"]: c for c in protocol["injection"]["cells"] if c["generator"] == "pygod"}
    recorded = {"feature_mismatch_contextual": {2: 0.32, 3: 0.998, 4: 1.0, 5: 1.0, 6: 1.0, 7: 0.94, 8: 0.53, 10: 0.008,
                                                20: 0.0, 50: 0.0},
                pygod_ctx.RESULT_TYPE: {2: 0.322, 3: 0.998, 4: 1.0, 5: 1.0, 6: 1.0, 7: 0.932, 8: 0.496, 10: 0.004,
                                        20: 0.0, 50: 0.0}}
    assert set(entries) == set(recorded) == set(pygod_ctx.TYPES)
    for cell_type, entry in entries.items():
        assert entry["subType"] == "4-b" and entry["frame"] == "row" and entry["role"] == "candidate"
        assert "BEFORE" in entry["pointChoice"] and entry["causeCard"] in protocol["injection"]["causeCards"]
        assert entry["definitionFitUnconfirmed"] is True and entry["definitionFitText"]
        assert validity.DIRECTIONS[cell_type] == "both"
        assert injection.Cell("pygod", cell_type, "hard").length == injection.FEATURE_MISMATCH_LENGTH
        # the training-simulation shares written in pointChoice, with the written rule applied, give K_POINTS
        text = entry["pointChoice"].split("Training simulation:")[1].split("->")[0]
        shares: dict[int, float] = {}
        for ks, share in re.findall(r"k?\s*((?:\d+\s*/\s*)*\d+)\s+(\d+(?:\.\d+)?)", text.replace("4~6", "4 1.0, 5 1.0, 6")):
            for k in re.findall(r"\d+", ks):
                shares[int(k)] = float(share)
        assert shares == recorded[cell_type], cell_type
        passing = sorted(k for k, share in shares.items() if share >= 0.95)
        assert passing == list(range(passing[0], passing[-1] + 1))  # one run of k, so the middle is well defined
        assert pygod_ctx.K_POINTS == {"hard": passing[0], "medium": passing[(len(passing) - 1) // 2], "easy": passing[-1]}
    assert "partly shown" in entries["feature_mismatch_contextual"]["definitionFitText"]

def test_realize_contextual_changes_only_interval_rows_keeps_start():
    start = pd.Timestamp("2025-12-28 10:00:00")
    n = 12
    times = [start + pd.Timedelta(minutes=i, seconds=5) for i in range(n)]
    elapsed = [100.0 * (i + 1) for i in range(n)]
    rows = pd.DataFrame({"uid": range(n), "adapter": ["a"] * n, "process": ["p"] * n,
                         "status": ["S"] * (n - 1) + ["F"], "startTime": times,
                         "endTime": [t + pd.Timedelta(milliseconds=e) for t, e in zip(times, elapsed)],
                         "elapsed_ms": elapsed, "event_id": pd.Series([None] * n, dtype="object"), "changed": [""] * n})
    rows["start_bin"] = windows.epoch_minutes(rows["startTime"])
    rows["end_bin"] = windows.epoch_minutes(rows["endTime"])
    timing = pd.DataFrame({"tx_rows": [2] * n, "tx_offset": [50.0] * n}, index=rows.index)
    timing.loc[11, "tx_offset"] = 50.0

    class FakeBase:
        def __init__(self):
            self._cache = {}

        def time_values(self, segment):
            return timing

    from pathlib import Path

    context = injection.BuildContext(base=FakeBase(), protocol={}, out=Path("."), gen_python=None, seed=11, segment="tune")
    plan = pd.DataFrame({"event_id": ["e1"], "adapter": ["a"], "process": ["p"], "start_bin": [int(rows["start_bin"][0])]})
    cell = injection.Cell("pygod", "feature_mismatch_contextual", "hard")
    out = injection.realize_contextual(context, cell, plan, rows)
    got = out.rows.set_index("uid")
    changed = got.index[got["event_id"].notna()].tolist()
    assert changed == list(range(10))  # minutes 0..9 of the interval, S rows; row 10 outside, row 11 failed
    for uid in changed:
        assert got.loc[uid, "startTime"] == times[uid]
        assert got.loc[uid, "elapsed_ms"] in elapsed[:11]  # a real value of the key's eligible rows
    assert got.loc[10, "endTime"] == rows.loc[10, "endTime"] and got.loc[11, "endTime"] == rows.loc[11, "endTime"]
    assert out.events["candidates_k"].iloc[0] == 3 and out.events["nodes"].iloc[0] == 11
    # same seed, same result
    again = injection.realize_contextual(context, cell, plan, rows).rows.set_index("uid")
    assert (again["elapsed_ms"] == got["elapsed_ms"]).all()


def test_realize_contextual_result_copies_the_result_block():
    start = pd.Timestamp("2025-12-28 10:00:00")
    n = 12
    times = [start + pd.Timedelta(minutes=i, seconds=5) for i in range(n)]
    elapsed = [100.0] * n
    elapsed[11] = 5000.0
    status = ["S"] * n
    status[11] = "F"  # the only failed row, far from every other node: every outlier that draws it takes it
    rows = pd.DataFrame({"uid": range(n), "adapter": ["a"] * n, "process": ["p"] * n, "status": status,
                         "startTime": times, "endTime": [t + pd.Timedelta(milliseconds=e) for t, e in zip(times, elapsed)],
                         "elapsed_ms": elapsed, "successCount": ["1"] * 11 + ["0"], "errorCount": ["0"] * 11 + ["1"],
                         "totalCount": ["1"] * n, "event_id": pd.Series([None] * n, dtype="object"), "changed": [""] * n})
    rows["start_bin"] = windows.epoch_minutes(rows["startTime"])
    rows["end_bin"] = windows.epoch_minutes(rows["endTime"])
    timing = pd.DataFrame({"tx_rows": [2] * n, "tx_offset": [50.0] * n}, index=rows.index)

    class FakeBase:
        def __init__(self):
            self._cache = {}

        def time_values(self, segment):
            return timing

    from pathlib import Path

    context = injection.BuildContext(base=FakeBase(), protocol={}, out=Path("."), gen_python=None, seed=11, segment="tune")
    plan = pd.DataFrame({"event_id": ["e1"], "adapter": ["a"], "process": ["p"], "start_bin": [int(rows["start_bin"][0])]})
    out = injection.realize_contextual(context, injection.Cell("pygod", pygod_ctx.RESULT_TYPE, "easy"), plan, rows)
    got = out.rows.set_index("uid")
    changed = got.index[got["event_id"].notna()].tolist()
    assert changed == list(range(10))
    took_f = [u for u in changed if got.loc[u, "status"] == "F"]
    assert took_f, "with k = 6 of 12 nodes some outlier draws the failed row"
    for uid in changed:  # elapsed and result block come from the same source row
        if uid in took_f:
            assert got.loc[uid, "elapsed_ms"] == 5000.0 and got.loc[uid, "errorCount"] == "1" and got.loc[uid, "successCount"] == "0"
            assert "status" in got.loc[uid, "changed"]
        else:
            assert got.loc[uid, "status"] == "S" and got.loc[uid, "errorCount"] == "0" and "status" not in got.loc[uid, "changed"]
    assert out.events["rows_status_changed"].iloc[0] == len(took_f)


def test_realize_contextual_result_marks_count_only_changes():
    """A source row with the same status but other counts: the counts move and are marked, the status is not."""
    start = pd.Timestamp("2025-12-28 10:00:00")
    n = 12
    times = [start + pd.Timedelta(minutes=i, seconds=5) for i in range(n)]
    elapsed = [100.0] * 11 + [5000.0]
    rows = pd.DataFrame({"uid": range(n), "adapter": ["a"] * n, "process": ["p"] * n, "status": ["S"] * n,
                         "startTime": times, "endTime": [t + pd.Timedelta(milliseconds=e) for t, e in zip(times, elapsed)],
                         "elapsed_ms": elapsed, "successCount": ["1"] * 11 + ["2"], "errorCount": ["0"] * n,
                         "totalCount": ["1"] * 11 + ["2"], "event_id": pd.Series([None] * n, dtype="object"), "changed": [""] * n})
    rows["start_bin"] = windows.epoch_minutes(rows["startTime"])
    rows["end_bin"] = windows.epoch_minutes(rows["endTime"])
    timing = pd.DataFrame({"tx_rows": [2] * n, "tx_offset": [50.0] * n}, index=rows.index)

    class FakeBase:
        def __init__(self):
            self._cache = {}

        def time_values(self, segment):
            return timing

    from pathlib import Path

    context = injection.BuildContext(base=FakeBase(), protocol={}, out=Path("."), gen_python=None, seed=11, segment="tune")
    plan = pd.DataFrame({"event_id": ["e1"], "adapter": ["a"], "process": ["p"], "start_bin": [int(rows["start_bin"][0])]})
    out = injection.realize_contextual(context, injection.Cell("pygod", pygod_ctx.RESULT_TYPE, "easy"), plan, rows)
    got = out.rows.set_index("uid")
    took = [u for u in range(10) if got.loc[u, "elapsed_ms"] == 5000.0]
    assert took
    for uid in range(10):
        marks = set(got.loc[uid, "changed"].split(";"))
        assert "status" not in marks
        if uid in took:
            assert got.loc[uid, "totalCount"] == "2" and {"totalCount", "successCount"} <= marks and "errorCount" not in marks
        else:
            assert got.loc[uid, "totalCount"] == "1" and not marks & {"totalCount", "successCount", "errorCount"}
    assert out.events["rows_status_changed"].iloc[0] == 0
    assert out.events["rows_result_block_changed"].iloc[0] == len(took)


def test_pygod_rule_equals_upstream_file():
    """The upstream file (PYGOD_UPSTREAM_FILE, pinned hash) run in memory with torch (its own draws) and stub
    `torch_geometric.data.Data` / `check_parameter`; the same draws replayed into `substitute` give the same values."""
    import hashlib
    import os
    import sys
    import types
    from pathlib import Path

    path = os.environ.get("PYGOD_UPSTREAM_FILE")
    if not path or not Path(path).is_file():
        pytest.skip("PYGOD_UPSTREAM_FILE not set (upstream file not present)")
    torch = pytest.importorskip("torch")
    assert hashlib.sha256(Path(path).read_bytes()).hexdigest() == \
        "5d68585454ddb1a84987055c80328d14c1266b01a25b375e21f0d5ebc8760855"
    names = ("pygod", "pygod.generator", "pygod.utils", "pygod.utils.utility", "torch_geometric", "torch_geometric.data")
    saved = {k: sys.modules[k] for k in names if k in sys.modules}

    class Data:
        def __init__(self, x):
            self.x = x

        @property
        def num_nodes(self):
            return self.x.shape[0]

    try:
        for name in names:
            mod = types.ModuleType(name)
            mod.__path__ = []
            sys.modules[name] = mod
        sys.modules["torch_geometric.data"].Data = Data
        sys.modules["pygod.utils.utility"].check_parameter = lambda *a, **k: True
        mod = types.ModuleType("pygod.generator.outlier_generator")
        mod.__package__ = "pygod.generator"
        exec(compile(Path(path).read_text(encoding="utf-8"), path, "exec"), mod.__dict__)
        for seed in (1, 7, 11, 23):
            for nodes, dims, n, k in ((40, 1, 10, 3), (40, 1, 12, 6), (30, 3, 8, 5)):
                x = torch.randn(nodes, dims, generator=torch.Generator().manual_seed(1000 + seed), dtype=torch.float64)
                data, label = mod.gen_contextual_outlier(Data(x.clone()), n, k, seed=seed)
                torch.manual_seed(seed)  # replay upstream's draws
                outliers = torch.randperm(nodes)[:n].tolist()
                candidates = [torch.randperm(nodes)[:k].tolist() for _ in outliers]
                mine = pygod_ctx.substitute(x.numpy() if dims > 1 else x.numpy()[:, 0], outliers, candidates)
                theirs = data.x.numpy() if dims > 1 else data.x.numpy()[:, 0]
                assert np.array_equal(mine, theirs), (seed, nodes, dims, n, k)
                assert label.sum().item() == n
    finally:
        for name in names:
            sys.modules.pop(name, None)
        sys.modules.update(saved)
