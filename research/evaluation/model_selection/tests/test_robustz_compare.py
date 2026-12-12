"""Robust z vs ML on external data (`external/robustz_compare.py`) on small invented data only (no downloaded file):
the row robust z uses the server normalisation constants (no log1p transform), a zero-MAD column saturates at the clip and the tied top makes the
tuning threshold move above it (no alert), and the FlowBench comparison reads saved scores and refuses another order."""
import json

import numpy as np
import pandas as pd
import pytest

from research.evaluation.model_selection import _paths, metrics
from research.evaluation.model_selection.external import common, robustz_compare as rc
from research.evaluation.model_selection.tests.test_external import _write_flowbench

_paths.ensure()
import trend_aggregation as ta  # noqa: E402


def test_row_robust_z_is_the_server_normalisation():
    """Checks the normalisation constants only (1.4826, the clip, the floor rule); the server log1p `transform` is not
    part of the row form and not checked here."""
    train = np.array([[1.0, 0.0], [2.0, 0.0], [3.0, 0.0], [4.0, 0.0], [100.0, 0.0]])
    median, mad, divisor = rc.robust_reference(train)
    assert median.tolist() == [3.0, 0.0] and mad.tolist() == [1.0, 0.0]
    assert divisor.tolist() == [ta.MAD_SCALE * 1.0, rc.ROW_Z_FLOOR]
    z = rc.robust_z(np.array([[3.0, 0.0], [6.0, 0.0], [3.0, 0.5], [np.nan, np.nan]]), median, divisor)
    assert z[0] == 0.0 and z[1] == pytest.approx(3.0 / ta.MAD_SCALE)
    assert z[2] == rc.Z_CLIP == ta.Z_CLIP  # zero MAD: any change hits the clip
    assert z[3] == 0.0  # NaN counts as the median
    unclipped = rc.robust_z(np.array([[3.0, 0.5]]), median, divisor, clip=None)
    assert unclipped[0] == pytest.approx(0.5 / rc.ROW_Z_FLOOR)


def test_saturated_tie_above_the_budget_gives_no_alert():
    # 30% of the normal tuning units sit at the clip: a 1% or 5% budget cannot be met, so the threshold moves above it
    tune_scores = np.r_[np.full(30, 10.0), np.linspace(0, 2, 70)]
    tune_label = np.zeros(100, int)
    eval_scores = np.r_[np.full(10, 10.0), np.full(10, 10.0), np.linspace(0, 2, 80)]
    eval_label = np.r_[np.ones(10, int), np.zeros(90, int)]
    rows = rc.compare_scores(tune_label, tune_scores, eval_label, eval_scores, budgets=(0.01, 0.05, 0.5))
    assert rows[0]["threshold"] > 10.0 and rows[0]["tune_recall"] == 0.0 and rows[0]["tune_alerts"] == 0
    assert rows[1]["tune_recall"] == 0.0
    assert rows[0]["topTieShareTuneNormal"] == pytest.approx(0.30)
    assert rows[2]["tune_recall"] == 1.0  # a budget above the tie share alerts on the whole tie


def _patched_protocol(monkeypatch):
    xp = common.load_external_protocol()
    xp["datasets"]["flowbench"]["workflows"] = ["wf_a"]
    monkeypatch.setattr(common, "load_external_protocol", lambda path=None: xp)
    return xp


def _write_saved(runs, xp, data, scores_of, seed=11):
    from research.evaluation.model_selection.external import flowbench
    xs = flowbench.build_set(data, "wf_a", xp, "normal_only")
    folder = runs / "flowbench" / "row" / "normal_only" / "wf_a"
    folder.mkdir(parents=True, exist_ok=True)
    setting = rc.PICKED["iforest"]
    tune, ev = scores_of(xs.tune), scores_of(xs.eval)
    np.savez(folder / f"row__X__iforest__{setting}__s{seed}.scores.npz", tune=tune, eval=ev)
    prauc = metrics.pr_auc(xs.eval.table["label"].to_numpy(), ev)
    (folder / f"row__X__iforest__{setting}__s{seed}.json").write_text(json.dumps({"eval": {"prAuc": prauc}}))
    return folder, setting


def test_flowbench_compare_reads_saved_scores_and_adds_rules(tmp_path, monkeypatch):
    xp = _patched_protocol(monkeypatch)
    data, runs = tmp_path / "hf", tmp_path / "runs"
    _write_flowbench(data)
    _write_saved(runs, xp, data, lambda seg: seg.meta["elapsed_raw"].to_numpy(dtype="float64"))
    out = rc.flowbench_compare(data, runs, log=lambda *_: None)
    rows = pd.DataFrame(out["rows"])
    assert {"iforest", "robust_z", "robust_z_runtime", "robust_z_noclip", "row_rule", "fixed_p95", "fixed_p99",
            "fixed_robust_z_ge3", "fixed_robust_z_ge10"} <= set(rows["model"])
    assert out["orderCheckMaxRelDiff"] == 0.0
    budget_rows = rows[rows["budget"].notna()]
    assert len(budget_rows) == len(rc.BUDGETS) * budget_rows["model"].nunique()
    # the invented data: wms / post script delays are constant 5.0 (MAD 0) -> listed as zero-MAD columns
    assert {"wms_delay", "post_script_delay", "stage_out_delay"} <= set(out["traits"]["wf_a"]["zeroMadColumnsFit"])


def test_flowbench_compare_refuses_saved_scores_in_another_order(tmp_path, monkeypatch):
    xp = _patched_protocol(monkeypatch)
    data, runs = tmp_path / "hf", tmp_path / "runs"
    _write_flowbench(data)
    folder, setting = _write_saved(runs, xp, data, lambda seg: seg.meta["elapsed_raw"].to_numpy(dtype="float64"))
    with np.load(folder / f"row__X__iforest__{setting}__s11.scores.npz") as saved:
        tune, ev = saved["tune"], saved["eval"][::-1].copy()
    np.savez(folder / f"row__X__iforest__{setting}__s11.scores.npz", tune=tune, eval=ev)
    with pytest.raises(ValueError, match="unit_order_mismatch"):
        rc.flowbench_compare(data, runs, log=lambda *_: None)
