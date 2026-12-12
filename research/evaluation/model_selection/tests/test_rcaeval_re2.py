"""RCAEval RE2 (Online Boutique) row units on invented parquet cases: labels, sibling gaps, split by repetition,
no leakage from the evaluation repetition, capped samples mapped back to row numbers, resume, the run guards, the
download guards and the RQ3 / RQ4 additions."""
from __future__ import annotations

import copy
import dataclasses
import hashlib
import io
import json

import numpy as np
import pandas as pd
import pytest

from research.evaluation.model_selection import _paths, models, run_eval
from research.evaluation.model_selection.external import common, rcaeval_re2 as re2, rq34
from research.evaluation.model_selection.external import run as external_run
from research.evaluation.model_selection.tests.test_external import RULES, _rank_results, _write_external

US = 1_000_000
INJECT_OFFSET = 600  # seconds after the case start
SERVICES = ("svca", "svcb")


def _case_rows(root: str, start_s: int, traces: int, rng: np.random.Generator, slow: float) -> pd.DataFrame:
    """Each trace: frontend root -> two caller spans (frontend) -> one server span each (svca / svcb). Spans of the
    root-cause service and their callers get `slow` x longer after the injection."""
    rows = []
    inject = (start_s + INJECT_OFFSET) * US
    for t in range(traces):
        begin = (start_s + int(rng.integers(0, 2 * INJECT_OFFSET - 5))) * US + int(rng.integers(0, US))
        tid, root_id = f"t{start_s}_{t}", f"r{start_s}_{t}"
        cursor = begin + 100
        children = []
        for service in SERVICES:
            server = int(rng.integers(900, 1100)) * (slow if service == root and begin >= inject else 1)
            caller = server + 200
            children.append((f"c{start_s}_{t}_{service}", "frontend", f"hipstershop.{service}/Do", root_id, cursor, caller))
            children.append((f"s{start_s}_{t}_{service}", service, f"grpc.{service}/Do", children[-1][0], cursor + 100, server))
            cursor += caller + 30  # the next caller starts 30 us after the previous one ends
        rows.append((root_id, "frontend", "HTTP GET", None, begin, cursor - begin + 50))
        rows += children
    frame = pd.DataFrame(rows, columns=["spanID", "serviceName", "operationName", "parentSpanID", "startTime", "duration"])
    frame["traceID"] = frame["spanID"].str.extract(r"^[a-z](\d+_\d+)", expand=False)
    frame["statusCode"] = np.where(frame["parentSpanID"].isna(), np.nan, 0.0)
    frame["duration"] = frame["duration"].astype(np.int64)
    frame["time"] = "00:00"
    return frame


def _write_re2(folder, *, traces=60, short=(("svcb", "cpu", 2),), partial=(("svcb", "delay"),), slow=20.0, seed=0):
    """Invented RE2-OB folder: faults delay / cpu x services svca / svcb x repetitions 1-3. `short` cases end 3 minutes
    after the injection (index), `partial` (service, fault) pairs lack repetition 3."""
    rng = np.random.default_rng(seed)
    index = []
    start = 1_000_000
    for fault in ("delay", "cpu"):
        for service in SERVICES:
            for rep in (1, 2, 3):
                if (service, fault) in partial and rep == 3:
                    continue
                case = f"re2ob_{service}_{fault}_{rep}"
                (folder / case).mkdir(parents=True)
                _case_rows(service, start, traces, rng, slow).to_parquet(folder / case / "traces.parquet")
                (folder / case / "inject_time.txt").write_text(str(start + INJECT_OFFSET))
                end = start + INJECT_OFFSET + (180 if (service, fault, rep) in short else 720)
                index.append({"case": case, "dataset": "RE2-OB", "root_cause_service": service, "fault": fault,
                              "repetition": rep, "inject_time": start + INJECT_OFFSET, "time_end": end, "n_traces": 0})
                start += 10_000
    index.append({"case": "re2tt_x_delay_1", "dataset": "RE2-TT", "root_cause_service": "x", "fault": "delay",
                  "repetition": 1, "inject_time": 0, "time_end": 0, "n_traces": 0})
    pd.DataFrame(index).to_parquet(folder / "cases.parquet")
    return folder


def _xp(**sample):
    xp = copy.deepcopy(common.load_external_protocol())
    block = xp["datasets"]["rcaeval_re2"]
    block["faults"] = ["delay", "cpu"]
    block["sample"].update(sample)
    return xp


@pytest.fixture(scope="module")
def folder(tmp_path_factory):
    return _write_re2(tmp_path_factory.mktemp("re2"))


def test_sibling_gap_by_hand():
    trace = np.array(["t", "t", "t", "t", "t", "u"], dtype=object)
    parent = np.array([None, "r", "r", "r", "a", "r"], dtype=object)
    span = np.array(["r", "a", "b", "c", "x", "z"], dtype=object)
    start = np.array([0, 10, 50, 40, 12, 5], dtype=np.int64)
    end = np.array([100, 30, 70, 60, 20, 9], dtype=np.int64)
    gap, found = re2.sibling_gap(trace, parent, span, start, end)
    # siblings under r in trace t by start: a (10-30), c (40-60), b (50-70); x is alone under a; z is in another trace
    assert found.tolist() == [False, False, True, True, False, False]
    assert gap[3] == pytest.approx((40 - 30) / 1000) and gap[2] == pytest.approx((50 - 60) / 1000)  # negative kept


def test_read_case_classes_units_and_gaps(folder):
    xp = _xp()
    rows, info = re2.read_case(folder, "re2ob_svca_delay_3", "svca", xp)
    raw = pd.read_parquet(folder / "re2ob_svca_delay_3" / "traces.parquet")
    inject = int((folder / "re2ob_svca_delay_3" / "inject_time.txt").read_text()) * US
    end = raw["startTime"] + raw["duration"]
    after, crossing = raw["startTime"] >= inject, (raw["startTime"] < inject) & (end > inject)
    root = raw["serviceName"] == "svca"
    caller = raw["spanID"].isin(raw.loc[root, "parentSpanID"])
    expected = np.where(crossing, re2.CROSSING, np.where(~after, re2.NORMAL,
                        np.where(root | caller, re2.ANOMALY, re2.INDIRECT)))
    assert rows["cls"].tolist() == expected.tolist()
    assert info["anomaly"] == int((after & (root | caller)).sum()) > 0 and info["excludedCrossing"] == int(crossing.sum())
    assert info["keys"] == 5 and info["normal"] + info["excludedCrossing"] == info["beforeInjection"]
    assert rows["elapsed_ms"].tolist() == (raw["duration"] / 1000).tolist()  # microseconds -> ms
    # second caller of each trace starts 30 us after the first one ends; server spans and roots have no previous sibling
    second = raw["spanID"].str.endswith("_svcb") & (raw["serviceName"] == "frontend")
    assert np.allclose(rows.loc[second, "gap"], 0.03) and rows.loc[second, "found"].all()
    assert rows.loc[~second, "found"].sum() == 0
    assert rows["error"].sum() == 0


def test_plan_by_repetition_drops_short_and_incomplete_cases(folder):
    xp = _xp()
    index = re2.load_index(folder, xp)
    assert set(index["dataset"]) == {"RE2-OB"}
    plan = re2.plan_cases(index, xp)
    assert plan["assign"]["delay"] == {"train": ["re2ob_svca_delay_1"], "tune": ["re2ob_svca_delay_2"],
                                       "eval": ["re2ob_svca_delay_3"]}
    assert plan["assign"]["cpu"] == {"train": ["re2ob_svca_cpu_1", "re2ob_svcb_cpu_1"], "tune": ["re2ob_svca_cpu_2"],
                                     "eval": ["re2ob_svca_cpu_3", "re2ob_svcb_cpu_3"]}
    reasons = {d["case"]: d["reason"] for d in plan["dropped"]}
    assert reasons == {"re2ob_svcb_delay_1": "rounds", "re2ob_svcb_delay_2": "rounds",
                       "re2ob_svcb_cpu_2": "short_after_injection"}
    with pytest.raises(ValueError, match="unknown_rcaeval_re2_fault"):
        re2.plan_cases(index, xp, ["nope"])


def test_build_set_centering_and_thresholds_never_see_the_evaluation_repetition(folder, tmp_path):
    xp = _xp()
    xs = re2.build_set(folder, "delay", xp)
    assert xs.dataset == "rcaeval_re2" and xs.group == "delay" and xs.frame == "row" and not xs.has_time
    assert xs.eval.inputs["row"].shape[1] == len(re2.FEATURES) and xs.info["keys"] == 5
    assert xs.eval.table["label"].sum() > 0 and not xs.eval.table["excluded"].any()
    assert set(xs.eval.table.loc[xs.eval.table["label"] == 1, "category"]) == {"delay"}
    # the evaluation repetition 100x slower and its normal spans changed: training, tuning and centering stay the same
    other = tmp_path / "other"
    _write_re2(other)
    path = other / "re2ob_svca_delay_3" / "traces.parquet"
    frame = pd.read_parquet(path)
    frame["duration"] = frame["duration"] * 100
    frame.to_parquet(path)
    changed = re2.build_set(other, "delay", xp)
    for segment in ("train", "tune"):
        assert np.array_equal(getattr(xs, segment).inputs["row"], getattr(changed, segment).inputs["row"])
        assert getattr(xs, segment).table.equals(getattr(changed, segment).table)
    assert not np.array_equal(xs.eval.inputs["row"], changed.eval.inputs["row"])
    assert xs.identity != changed.identity


def test_capped_samples_map_back_to_rows_normal_only_takes_normal_spans_only(folder):
    xp = _xp(trainRows=50, tuneRows=40, evalNormalRows=30, evalAnomalyRows=7)
    index = re2.load_index(folder, xp)
    cases = re2.plan_cases(index, xp)["assign"]["cpu"]
    train_rows, _ = re2.read_round(folder, cases["train"], index, xp)
    tune_rows, _ = re2.read_round(folder, cases["tune"], index, xp)
    assert (train_rows["cls"] != re2.NORMAL).sum() > 50  # the cap is hit and other classes are there to leak
    xs = re2.build_set(folder, "cpu", xp)
    train_classes = train_rows["cls"].to_numpy()[xs.train.table["uid"].to_numpy() - re2.UID_BASE["train"]]
    tune_classes = tune_rows["cls"].to_numpy()[xs.tune.table["uid"].to_numpy() - re2.UID_BASE["tune"]]
    assert len(train_classes) == 50 and set(train_classes) == {re2.NORMAL}  # no anomaly / excluded span
    assert len(tune_classes) == 40 and set(tune_classes) == {re2.NORMAL}
    # the drawn positions are mapped back to row numbers (not used as row numbers)
    normal = np.flatnonzero(train_rows["cls"].to_numpy() == re2.NORMAL)
    picked = np.sort(re2._rng(20261210, "cpu", "train", "normal_only").choice(len(normal), size=50, replace=False))
    assert np.array_equal(xs.train.table["uid"].to_numpy(), normal[picked])
    assert (xs.eval.table["label"] == 1).sum() == 7 and (xs.eval.table["label"] == 0).sum() == 30
    # a model cap on top keeps normal rows only too
    capped = dataclasses.replace(models.REGISTRY["lof"], train_cap=20)
    sample = common.train_inputs(xs, capped, 3)
    assert len(sample.X) == 20 and set(sample.meta["uid"]) <= set(xs.train.table["uid"])
    # unlabeled_all: uniform among every span (labels not read), tuning units never excluded
    blind = re2.build_set(folder, "cpu", xp, "unlabeled_all")
    blind_classes = train_rows["cls"].to_numpy()[blind.train.table["uid"].to_numpy()]
    assert len(blind_classes) == 50 and len(set(blind_classes)) > 1
    assert not blind.tune.table["excluded"].any() and blind.info["trainRowsFit"] == len(train_rows)
    assert np.array_equal(blind.eval.table["uid"], xs.eval.table["uid"])  # the same evaluation units in both scopes


def test_run_external_resumes_refuses_other_settings_and_guards(folder, tmp_path, monkeypatch):
    xp = _xp(trainRows=200, tuneRows=100, evalNormalRows=100, evalAnomalyRows=50)
    monkeypatch.setattr(common, "load_external_protocol", lambda path=None: xp)
    monkeypatch.setattr(common, "external_sha", lambda name, path=None: f"sha-{name}-{xp['datasets'][name]['sample']['trainRows']}")
    kwargs = dict(runs=tmp_path, datasets=["rcaeval_re2"], re2_dir=folder, model_names=["row_rule", "ecod"], seeds=[1],
                  threads=1, log=lambda *a: None)
    dry = external_run.run_external(dry_run=True, **kwargs)
    assert dry["status"] == "dry_run" and len(dry["sets"]) == 4 and "rcaevalRe2" in dry["notes"]
    assert {(s["group"], s["trainScope"]) for s in dry["sets"]} == {(g, s) for g in ("delay", "cpu")
                                                                    for s in common.TRAIN_SCOPES}
    one = external_run.run_external(re2_faults=["delay"], train_scopes=["normal_only"], **kwargs)
    assert one["status"] == "ok" and one["sets"][0]["counts"] == {"done": 2, "skipped": 0, "failed": 0}
    folder_out = common.result_dir(tmp_path / "external", "rcaeval_re2", "row", "delay", "normal_only")
    result = json.loads((folder_out / "row__X__ecod__default__s1.json").read_text(encoding="utf-8"))
    assert result["thresholds"]["main"] == "normalRate1pct" and result["eval"]["positiveUnits"] > 0
    assert result["runSettings"]["split"]["eval"] == ["re2ob_svca_delay_3"]
    again = external_run.run_external(re2_faults=["delay"], train_scopes=["normal_only"], **kwargs)
    assert again["sets"][0]["counts"] == {"done": 0, "skipped": 2, "failed": 0}
    xp["datasets"]["rcaeval_re2"]["sample"]["trainRows"] = 150  # other settings: stop (exit 2 in run_eval)
    with pytest.raises(run_eval.SettingsMismatch):
        external_run.run_external(re2_faults=["delay"], train_scopes=["normal_only"], **kwargs)
    # guards: never an empty success
    for extra, message in ((dict(re2_dir=None), "rcaeval_re2_folder_missing"),
                           (dict(re2_faults=["nope"]), "unknown_rcaeval_re2_fault"),
                           (dict(frames=["window"]), "rcaeval_re2_row_frame_only"),
                           (dict(re2_dir=tmp_path / "empty"), "rcaeval_re2_index_missing")):
        with pytest.raises(external_run.ExternalArgumentError, match=message):
            external_run.run_external(**{**kwargs, **extra})
    with pytest.raises(external_run.ExternalArgumentError, match="rcaeval_re2_not_selected"):
        external_run.run_external(runs=tmp_path, re2_dir=folder)
    with pytest.raises(SystemExit) as stop:
        run_eval.main(["--bundle", "external", "--runs", str(tmp_path), "--datasets", "rcaeval_re2"])
    assert stop.value.code == 2


def test_no_groups_stops(tmp_path, monkeypatch):
    xp = _xp()
    folder = _write_re2(tmp_path / "d", short=(("svca", "delay", 2), ("svca", "cpu", 2), ("svcb", "cpu", 2)))
    monkeypatch.setattr(common, "load_external_protocol", lambda path=None: xp)
    with pytest.raises(external_run.ExternalArgumentError, match="rcaeval_re2_no_groups"):
        external_run.run_external(runs=tmp_path, datasets=["rcaeval_re2"], re2_dir=folder, dry_run=True, log=lambda *a: None)


# ---------------------------------------------------------------- download

class _Response(io.BytesIO):
    def __init__(self, body: bytes, link: str | None = None):
        super().__init__(body)
        self.headers = {"Link": link} if link else {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _fake_hub(files: dict[str, bytes], page_two: bool = True):
    def entry(path, body):
        sha = hashlib.sha256(body).hexdigest()
        if path.endswith(".parquet"):
            return {"type": "file", "path": path, "size": len(body), "oid": "x", "lfs": {"oid": sha, "size": len(body)}}
        return {"type": "file", "path": path, "size": len(body),
                "oid": hashlib.sha1(f"blob {len(body)}\0".encode() + body).hexdigest()}

    items = [entry(p, b) for p, b in files.items()] + [{"type": "directory", "path": "re2ob_a_cpu_1"}]
    calls = []

    def opener(url, timeout=None):
        calls.append(url)
        if "/revision/" in url:
            return _Response(json.dumps({"sha": "c0ffee"}).encode())
        if "/tree/" in url and "page=2" not in url:
            half = len(items) // 2 if page_two else len(items)
            return _Response(json.dumps(items[:half]).encode(), '<https://hub/tree/c0ffee?page=2>; rel="next"' if page_two else None)
        if "page=2" in url:
            return _Response(json.dumps(items[len(items) // 2:]).encode())
        path = url.split("/resolve/c0ffee/")[1]
        return _Response(files[path.replace("%2F", "/")])

    return opener, calls


def test_fetch_lists_checks_and_skips(tmp_path):
    xp = _xp()
    files = {"cases.parquet": b"index", "README.md": b"card", "re2ob_a_cpu_1/traces.parquet": b"t" * 50,
             "re2ob_a_cpu_1/inject_time.txt": b"1700000000", "re2ob_a_cpu_1/logs.parquet": b"l" * 999,
             "re2ob_a_cpu_1/metrics.parquet": b"m" * 999, "re2tt_b_cpu_1/traces.parquet": b"x" * 999}
    opener, calls = _fake_hub(files)
    listed = re2.fetch(tmp_path / "out", xp, list_only=True, opener=opener, log=lambda *a: None)
    assert listed["files"] == 4 and listed["bytes"] == 5 + 4 + 50 + 10 and listed["commit"] == "c0ffee"
    assert not (tmp_path / "out").exists()
    with pytest.raises(SystemExit, match="too_big"):
        re2.fetch(tmp_path / "out", xp, max_bytes=60, opener=opener, log=lambda *a: None)
    assert not (tmp_path / "out").exists()  # nothing written before the size check
    done = re2.fetch(tmp_path / "out", xp, opener=opener, log=lambda *a: None)
    assert done["downloaded"] == 4 and (tmp_path / "out" / "re2ob_a_cpu_1" / "traces.parquet").read_bytes() == b"t" * 50
    assert not (tmp_path / "out" / "re2ob_a_cpu_1" / "logs.parquet").exists()
    assert all("/resolve/c0ffee/" in c for c in calls if "/resolve/" in c)
    assert re2.fetch(tmp_path / "out", xp, opener=opener, log=lambda *a: None)["skipped"] == 4
    manifest = json.loads((tmp_path / "out" / "_fetch_manifest.json").read_text(encoding="utf-8"))
    assert manifest["commit"] == "c0ffee" and len(manifest["fileList"]) == 4
    # a changed file on the hub side: the download is checked and refused
    (tmp_path / "out" / "re2ob_a_cpu_1" / "traces.parquet").unlink()
    original, _ = _fake_hub(files)

    def tampered(url, timeout=None):
        if url.endswith("traces.parquet") and "/resolve/" in url:
            return _Response(b"T" * 50)
        return original(url, timeout)

    with pytest.raises(ValueError, match="checksum_mismatch"):
        re2.fetch(tmp_path / "out", xp, opener=tampered, log=lambda *a: None)
    assert not (tmp_path / "out" / "re2ob_a_cpu_1" / "traces.parquet").exists()


def test_select_files_refuses_paths_outside():
    with pytest.raises(ValueError, match="bad_path"):
        re2.select_files([{"type": "file", "path": "../re2ob_a/traces.parquet", "size": 1}], _xp())


# ---------------------------------------------------------------- RQ3 / RQ4

def test_rq3_sample_divides_by_the_training_normal_key_median(folder):
    xp = _xp()
    sample = re2.rq3_sample(folder, xp)["feature_mismatch"]
    assert sample["info"]["role"] == "reference" and sample["info"]["faults"] == ["delay", "cpu"]
    assert np.median(sample["anomaly"]) > 3 and 0.7 < np.median(sample["normal"]) < 1.3
    assert RULES["rq3"]["realSources"]["feature_mismatch"]["primary"] == "flowbench"  # RE2 never decides
    assert "rcaeval_re2" in RULES["rq3"]["realSources"]["feature_mismatch"]["reference"]


def test_rq4_rcaeval_pair_main_over_all_groups_and_group_sensitivity(tmp_path):
    points = [("iforest", "a"), ("iforest", "b"), ("ecod", "default"), ("lof", "c")]
    results = _rank_results({"feature_mismatch": dict(zip(points, (0.9, 0.7, 0.5, 0.3)))})
    for group in ("delay", "socket", "mem", "loss"):  # same order as synthetic
        _write_external(tmp_path, "rcaeval_re2", "row", dict(zip(points, (0.8, 0.6, 0.4, 0.2))), group=group)
    for group in ("cpu", "disk"):  # reversed, strong enough to flip the six-group mean
        _write_external(tmp_path, "rcaeval_re2", "row", dict(zip(points, (0.0, 0.5, 1.0, 1.0))), group=group)
    report = rq34.rq4_report(results, tmp_path, RULES)
    main = {(p["frame"], p["dataset"]): p for p in report["main"]["pairs"]}
    assert main[("row", "rcaeval_re2")]["typeMatched"] == ["feature_mismatch"]
    assert main[("row", "rcaeval_re2")]["externalRuns"]["runs"] == 6 and main[("row", "rcaeval_re2")]["verdict"] != "yes"
    subset = report["sensitivityGroups"]["row/rcaeval_re2"]
    assert subset["groups"] == ["delay", "socket", "mem", "loss"] and subset["externalRuns"]["runs"] == 4
    assert subset["spearman"] == pytest.approx(1.0) and subset["verdict"] == "yes"
    # FlowBench without results: its pair cannot judge, the RE2 pair keeps its own value
    assert main[("row", "flowbench")]["verdict"] == "cannot_judge"
    assert report["main"]["medianSpearman"] == main[("row", "rcaeval_re2")]["spearman"]


def test_external_settings_hash_of_flowbench_ignores_the_re2_block():
    xp = common.load_external_protocol()
    assert "rcaeval_re2" in xp["datasets"] and common.external_sha("flowbench") != common.external_sha("rcaeval_re2")
    protocol = _paths.load_protocol()
    assert protocol["rqRules"]["rq4"]["typeMatched"]["rcaeval_re2"] == {"row": ["feature_mismatch"]}
