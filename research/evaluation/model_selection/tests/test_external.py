"""External data (plan 4) and the RQ3 / RQ4 links on small invented data only (no downloaded file is read):
FlowBench sentence parsing and unit sets, IoT-SFC label classes / zip streaming / server binning / window and row
units / events, the external runner (thresholds, resume), RQ4 points and verdicts, RQ3 samples (cache, IoT-SFC,
customer burst) by hand, and the two recommendation advices (status names, speed sources)."""
import copy
import io
import json
import zipfile

import numpy as np
import pandas as pd
import pytest

from research.evaluation.model_selection import _paths, aggregate, dataset, metrics, models, run_eval, windows
from research.evaluation.model_selection.external import common, flowbench, iot_sfc, rq34
from research.evaluation.model_selection.tests.fixtures import process_frame

_paths.ensure()
import trend_aggregation as ta  # noqa: E402

RULES = _paths.load_protocol()["rqRules"]
DAYS = ["2000-01-03", "2000-01-04", "2000-01-05"]
SPLIT = {"train": [DAYS[0]], "tune": [DAYS[1]], "eval": [DAYS[2]]}


# ---------------------------------------------------------------- FlowBench

def _sentence(values: dict) -> str:
    names = {"wms_delay": "wms delay", "queue_delay": "queue delay", "runtime": "runtime",
             "post_script_delay": "post script delay", "stage_in_delay": "stage in delay", "stage_out_delay": "stage out delay"}
    return "".join(f"{names[k]} is {v} " for k, v in values.items())


def _write_flowbench(folder, workflow="wf_a", rows=(40, 10, 20), seed=0):
    rng = np.random.default_rng(seed)
    for split, count in zip(("train", "validation", "test"), rows):
        records = []
        for i in range(count):
            label = int(i % 5 == 0)
            runtime = 100.0 * (3 if label else 1) + i
            values = {"wms_delay": 5.0, "queue_delay": float(i % 3), "runtime": runtime, "post_script_delay": 5.0,
                      "stage_in_delay": "nan" if i == 1 else float(rng.integers(0, 4)), "stage_out_delay": 2.0}
            records.append({"text": _sentence(values), "label": label})
        path = folder / workflow / f"{split}-00000-of-00001.parquet"
        path.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(records).to_parquet(path, index=False)


def test_flowbench_sentences_become_centered_row_units(tmp_path):
    xp = common.load_external_protocol()
    parsed = flowbench.parse_text(pd.Series(["wms delay is 6.0 queue delay is 1006.0 runtime is 808.0 post script delay "
                                             "is 5.0 stage in delay is nan stage out delay is 4.0 "]),
                                  xp["datasets"]["flowbench"]["columns"])
    assert parsed.iloc[0]["runtime"] == 808.0 and parsed.iloc[0]["queue_delay"] == 1006.0
    assert np.isnan(parsed.iloc[0]["stage_in_delay"]) and parsed.iloc[0]["stage_out_delay"] == 4.0
    _write_flowbench(tmp_path)
    xs = flowbench.build_set(tmp_path, "wf_a", {**xp, "datasets": {**xp["datasets"], "flowbench": {
        **xp["datasets"]["flowbench"], "workflows": ["wf_a"]}}})
    assert xs.frame == "row" and xs.days == {"train": None, "tune": None, "eval": None} and xs.events == {}
    columns = xp["datasets"]["flowbench"]["columns"]
    train = flowbench.read_workflow(tmp_path, "wf_a", xp)["train"]
    runtime = columns.index("runtime")
    # normal_only (main): centered by the median of the label-0 TRAINING rows, NaN -> that median (centered 0);
    # unlabeled_all: by the median of every training row
    test_runtime = flowbench.read_workflow(tmp_path, "wf_a", xp)["eval"]["runtime"]
    assert xs.train_scope == "normal_only" and xs.info["trainRowsFit"] == 32
    assert np.allclose(xs.eval.inputs["row"][:, runtime] + train.loc[train["label"] == 0, "runtime"].median(), test_runtime)
    blind = flowbench.build_set(tmp_path, "wf_a", xp, "unlabeled_all")
    assert np.allclose(blind.eval.inputs["row"][:, runtime] + train["runtime"].median(), test_runtime)
    assert blind.train_scope == "unlabeled_all" and blind.info["trainRowsFit"] == 40
    stage_in = columns.index("stage_in_delay")
    assert xs.train.inputs["row"][1, stage_in] == 0.0
    # label 1 = in scope (feature mismatch), nothing excluded; meta carries runtime for the row rule
    assert xs.eval.table["label"].tolist() == [int(i % 5 == 0) for i in range(20)]
    assert not xs.eval.table["excluded"].any()
    assert xs.eval.meta["elapsed_raw"].iloc[5] == 305.0
    assert xs.info["rows"] == {"train": 40, "tune": 10, "eval": 20}
    assert flowbench.workflows(tmp_path, {**xp, "datasets": {**xp["datasets"], "flowbench": {
        **xp["datasets"]["flowbench"], "workflows": ["wf_a", "missing"]}}}) == ["wf_a"]


def test_flowbench_rq3_sample_divides_by_the_training_normal_median(tmp_path):
    xp = common.load_external_protocol()
    _write_flowbench(tmp_path)
    sample = flowbench.rq3_sample(tmp_path, ["wf_a"], xp)["feature_mismatch"]
    train = flowbench.read_workflow(tmp_path, "wf_a", xp)["train"]
    base = train.loc[train["label"] == 0, "runtime"].median()
    test = flowbench.read_workflow(tmp_path, "wf_a", xp)["eval"]
    assert np.allclose(np.sort(sample["anomaly"]), np.sort(test.loc[test["label"] == 1, "runtime"] / base))
    assert np.allclose(np.sort(sample["normal"]), np.sort(test.loc[test["label"] == 0, "runtime"] / base))


# ---------------------------------------------------------------- IoT-SFC labels

def test_label_classes_map_flood_and_dos_in_scope_and_attacks_out():
    xp = common.load_external_protocol()
    rules = common.label_rules(xp["datasets"]["iot_sfc"]["labelClasses"])
    table = common.classify_labels(pd.Series(["normal", "Benign", "SYN_Flood", "http flood", "mqtt_dos", "DDoS_botnet",
                                              "Slowloris", "port_scan", "ssh_brute_force", "arp_spoofing", "kudos", None]),
                                   rules)
    assert table["label_class"].tolist() == ["normal", "normal", "in_scope", "in_scope", "in_scope", "in_scope",
                                             "in_scope", "out_of_scope", "out_of_scope", "out_of_scope", "unmapped",
                                             "unmapped"]
    assert table["design_type"].tolist()[2:6] == ["sudden_spike_count"] * 4
    assert pd.isna(table["design_type"].iloc[6])  # Slowloris: in scope, no design type
    assert table["label_name"].iloc[6] == "slowloris"
    head = pd.DataFrame({"label": ["0", "1"], "attack_type": ["normal", "syn_flood"]})
    assert iot_sfc.pick_label_column(["label", "attack_type"], head, ["label", "attack_type"]) == "attack_type"
    assert iot_sfc.pick_label_column(["label"], head[["label"]], ["label", "attack_type"]) is None


# ---------------------------------------------------------------- IoT-SFC invented zip

def _kst_epoch(day: str, minute: int, second: float) -> float:
    start = pd.Timestamp(day).tz_localize(ta.TIMEZONE).tz_convert("UTC")
    return start.value / 1e9 + minute * 60 + second


def _iot_rows() -> pd.DataFrame:
    rng = np.random.default_rng(3)
    records = []

    def add(day, minute, second, proto, service, duration, state, attack, label):
        records.append({"ts": round(_kst_epoch(day, minute, second), 6), "uid": f"C{len(records)}", "proto": proto,
                        "service": service, "duration": duration, "orig_bytes": int(rng.integers(10, 500)),
                        "resp_bytes": int(rng.integers(10, 900)), "orig_pkts": int(rng.integers(1, 8)),
                        "resp_pkts": int(rng.integers(1, 8)), "conn_state": state, "id.orig_h": "10.0.0.1",
                        "label": label, "attack_type": attack})

    for day in DAYS:
        for minute in range(1440):
            for i in range(6):
                for proto, service in (("tcp", "http"), ("udp", "dns")):
                    duration = round(float(rng.uniform(0.05, 2.0)), 3) if i != 5 else "-"
                    add(day, minute, 2.5 + 10 * i, proto, service, duration, "SF", "normal", 0)
            if minute % 60 == 0:
                add(day, minute, 30.25, "tcp", "-", 0.5, "SF", "normal", 0)
    for minute in range(600, 610):  # flood on the evaluation day, key (tcp, http)
        for i in range(60):
            add(DAYS[2], minute, 1.0 + i * 0.9, "tcp", "http", 0.0 if i % 2 else "-", "S0", "SYN_Flood", 1)
    for minute in range(300, 305):  # scan on the tuning day: out of scope
        for i in range(5):
            add(DAYS[1], minute, 4.0 + i * 9, "tcp", "http", 0.001, "REJ", "port_scan", 1)
    add(DAYS[1], 700, 12.5, "udp", "dns", 0.3, "SF", "weird_thing", 1)  # unmapped label
    return pd.DataFrame(records)


def _iot_zip(path, rows):
    buffer = io.StringIO()
    rows.to_csv(buffer, index=False)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("data/conn_complete.csv", buffer.getvalue())
        archive.writestr("data/readme.txt", "invented")


def _iot_xp(**sample):
    xp = copy.deepcopy(common.load_external_protocol())
    settings = xp["datasets"]["iot_sfc"]
    settings["sample"] = {**settings["sample"], "rate": 1.0, **sample}
    settings["chunkRows"] = 7000
    settings["estimateRows"] = 5000
    settings["maxDerivedMB"] = 500
    return xp


@pytest.fixture(scope="module")
def iot(tmp_path_factory):
    folder = tmp_path_factory.mktemp("iot")
    rows = _iot_rows()
    _iot_zip(folder / "iot.zip", rows)
    xp = _iot_xp()
    manifest = iot_sfc.reduce(folder / "iot.zip", folder / "reduced", xp, log=lambda *a: None)
    reduced = iot_sfc.load_reduced(folder / "reduced")
    sets = iot_sfc.build_sets(reduced, xp, explicit_split=SPLIT)
    return {"rows": rows, "xp": xp, "manifest": manifest, "reduced": reduced, "sets": sets, "folder": folder}


def _process_like(rows: pd.DataFrame, failure_states) -> pd.DataFrame:
    start = pd.to_datetime(rows["ts"], unit="s", utc=True).dt.tz_convert(ta.TIMEZONE).dt.tz_localize(None)
    duration = pd.to_numeric(rows["duration"], errors="coerce")
    end = start + pd.to_timedelta(duration, unit="s")
    service = rows["service"].where(rows["service"] != "-", "none")
    return pd.DataFrame({"adapterType": rows["proto"], "processId": service, "startTime": start, "endTime": end,
                         "status": np.where(rows["conn_state"].isin(failure_states), "F", "S")})


def test_reduce_streams_the_zip_and_counts_every_row(iot):
    rows, manifest, reduced = iot["rows"], iot["manifest"], iot["reduced"]
    assert manifest["status"] == "ok" and manifest["labelColumn"] == "attack_type"
    assert manifest["entries"] == ["data/conn_complete.csv"]  # the text file is not a CSV entry
    assert manifest["totals"]["rows"] == len(rows) and manifest["totals"]["sampleRows"] == len(rows)
    assert manifest["totals"]["byClass"] == {"normal": len(rows) - 600 - 25 - 1, "in_scope": 600, "out_of_scope": 25,
                                             "unmapped": 1}
    counts = reduced.counts
    assert int(counts["arrivals"].sum()) == len(rows) == int(counts["completions"].sum())
    assert int(counts["failures"].sum()) == int(rows["conn_state"].isin(["S0", "REJ"]).sum())
    assert int(counts["n_in_scope"].sum()) == 600 and set(counts["adapter"]) == {"tcp", "udp"}
    assert ("tcp", "none") in set(zip(counts["adapter"], counts["process"]))  # Zeek '-' service -> 'none'
    assert set(reduced.labels["label_class"]) == {"in_scope", "out_of_scope", "unmapped"}


def test_reduced_bins_equal_the_server_binning_of_the_same_rows(iot):
    """With a sample rate of 1 the bins built from the reduced data equal `aggregate_fast` (server rule) on the same
    conns as PROCESS-like rows (START = ts, END = ts + duration, F when conn_state is a failure state)."""
    rows, reduced, xp = iot["rows"], iot["reduced"], iot["xp"]
    ours = iot_sfc.aggregation(reduced.counts, iot_sfc._sample_keys(reduced.sample))
    server = windows.aggregate_fast(_process_like(rows, xp["datasets"]["iot_sfc"]["failureConnStates"]))
    assert set(ours.bins) == set(server.bins)
    for key, by_bin in server.bins.items():
        assert set(ours.bins[key]) == set(by_bin)
        for index, item in by_bin.items():
            mine = ours.bins[key][index]
            assert (mine.arrivals, mine.completions, mine.failures) == (item.arrivals, item.completions, item.failures)
            assert np.allclose(mine.elapsed_ms, item.elapsed_ms, rtol=0, atol=1e-3)  # within 1 us (float ts)


def test_window_units_labels_events_and_target_keys(iot):
    sets = iot["sets"]
    window = sets["window"]
    flood_first = int(pd.Timestamp(f"{DAYS[2]} 10:00").tz_localize(ta.TIMEZONE).value // 60_000_000_000)
    events = window.events["eval"]
    assert len(events) == 1 and window.events["tune"].empty  # the scan is out of scope: no event
    event = events.iloc[0]
    assert (event["adapter"], event["process"], event["start_bin"], event["end_bin"]) == ("tcp", "http", flood_first,
                                                                                          flood_first + 9)
    assert event["design_type"] == "sudden_spike_count"
    table = window.eval.table
    positive = table[table["label"] == 1]
    # ticks whose [t-30, t) holds a flood minute: t in [first + 1, first + 9 + 30]
    assert set(positive["tick"]) == set(range(flood_first + 1, flood_first + 40))
    assert (positive["adapter"] == "tcp").all() and not table["excluded"].any()
    tune = window.tune.table
    scan_first = int(pd.Timestamp(f"{DAYS[1]} 05:00").tz_localize(ta.TIMEZONE).value // 60_000_000_000)
    excluded = tune[tune["excluded"]]
    assert set(excluded.loc[excluded["process"] == "http", "tick"]) == set(range(scan_first + 1, scan_first + 35))
    assert len(excluded[excluded["process"] == "dns"]) == 30  # the one unmapped row
    assert tune["label"].sum() == 0
    # (tcp, none) has about one conn per hour: expected window arrivals < 5 -> never a target key
    assert set(zip(table["adapter"], table["process"])) == {("tcp", "http"), ("udp", "dns")}
    assert window.eval.inputs["sequence"].shape == (len(table), 30, 4)
    assert window.train_all_keys is not None and "sequence" not in window.train_all_keys.inputs
    row = sets["row"]
    rows = row.eval.table
    assert int(rows["label"].sum()) == 600 and not rows["excluded"].any()
    assert int(row.tune.table["excluded"].sum()) == 26  # 25 scan rows + 1 unmapped row
    assert set(zip(rows["adapter"], rows["process"])) == {("tcp", "http"), ("udp", "dns")}  # target keys only
    assert ("tcp", "none") in set(zip(row.train.table["adapter"], row.train.table["process"]))  # training: every row
    assert row.eval.inputs["row"].shape[1] == 5


def test_normal_only_fits_normal_units_and_unlabeled_all_fits_every_unit(iot):
    """IoT-SFC has no attack on the training day: add a flood to the training units by hand and check which units each
    scope gives the model (labels only pick normal units)."""
    window = iot["sets"]["window"]
    blind = iot_sfc.build_sets(iot["reduced"], iot["xp"], explicit_split=SPLIT, train_scope="unlabeled_all")
    assert window.train_scope == "normal_only" and blind["window"].train_scope == "unlabeled_all"
    assert blind["row"].train_scope == "unlabeled_all"
    adapter = models.REGISTRY["trend_iforest"]
    marked = copy.copy(window)
    table = window.train.table.copy()
    table.loc[table.index[:7], "label"] = 1
    table.loc[table.index[7:10], "excluded"] = True
    marked.train = common.Segment(window.train.inputs, table, window.train.meta, window.train.extra)
    assert len(common.train_inputs(marked, adapter, 11).X) == len(table) - 10
    marked.train_scope = "unlabeled_all"
    assert len(common.train_inputs(marked, adapter, 11).X) == len(table)
    # the all-keys training ticks carry window labels too (the tuning-day scan is not on a training day: all normal)
    assert window.train_all_keys.table["label"].sum() == 0 and "excluded" in window.train_all_keys.table
    # row frame: tune / eval units are the same in both scopes; only the training rows and centering differ
    assert np.array_equal(window.eval.inputs["features"], blind["window"].eval.inputs["features"])
    assert len(iot["sets"]["row"].eval.table) == len(blind["row"].eval.table)


def test_estimate_stops_before_writing_when_the_derived_size_is_too_big(iot, tmp_path):
    xp = _iot_xp()
    xp["datasets"]["iot_sfc"]["maxDerivedMB"] = 0.0001
    out = iot_sfc.reduce(iot["folder"] / "iot.zip", tmp_path / "reduced", xp, log=lambda *a: None)
    assert out["status"] == "stopped_size_estimate" and out["estimate"]["derivedMB"] > 0.0001
    assert not (tmp_path / "reduced").exists()


def test_iot_rq3_sample_by_hand(iot):
    """Normal: 6 rows / minute -> arrivals_5 = 30 (median of the training day). Flood: 66 rows / minute for 10 minutes ->
    the 6 ticks whose 5-minute span is inside the flood have arrivals_5 = 330 -> 11 x."""
    sample = iot_sfc.rq3_sample(iot["reduced"], iot["xp"], explicit_split=SPLIT)["sudden_spike_count"]
    assert np.allclose(sample["anomaly"], 11.0) and len(sample["anomaly"]) == 6
    assert np.allclose(sample["normal"], 1.0)


# ---------------------------------------------------------------- external runner

def test_fit_thresholds_label_blind_and_label_aware_by_hand():
    xp = common.load_external_protocol()
    normal = pd.DataFrame({"score": np.arange(200, dtype=float), "label": 0, "excluded": False})
    attack = pd.DataFrame({"score": 1000.0 + np.arange(10), "label": 1, "excluded": False})
    other = pd.DataFrame({"score": 5000.0 + np.arange(5), "label": 0, "excluded": True})
    table = pd.concat([normal, attack, other], ignore_index=True)
    table = table.assign(adapter="k", process="p", tick=np.arange(len(table)) * 100)
    out = common.fit_thresholds(table, 1.0, xp, "unlabeled_all")
    # label-blind: 210 kept units, 1% -> 2 alerts -> the second highest kept score; label-aware: 200 normal -> 198
    assert out["rate1pct"]["threshold"] == 1008.0 and out["normalRate1pct"]["threshold"] == 198.0
    assert out["budget24"]["threshold"] == 1008.0 and out["budget24"]["stoppedBy"] == "share"
    assert out["normalBudget24"]["threshold"] == 198.0
    assert [k for k, v in out.items() if v["main"]] == ["rate1pct"]
    main = common.fit_thresholds(table, 1.0, xp, "normal_only")  # main scope: the normal tuning units decide
    assert [k for k, v in main.items() if v["main"]] == ["normalRate1pct"] and main["normalRate1pct"]["threshold"] == 198.0
    assert "budget24" not in common.fit_thresholds(table, None, xp)  # no time: no grouped budget


def test_evaluate_segment_event_recall_delay_and_per_label_recall():
    units = pd.DataFrame({"adapter": "k", "process": "p", "tick": np.arange(90, 150), "uid": np.arange(60),
                          "label": 0, "excluded": False, "category": "normal", "score": 0.1})
    units.loc[units["tick"].between(100, 109), ["label", "category"]] = [1, "syn_flood"]
    units.loc[units["tick"] == 105, "score"] = 0.9
    events = pd.DataFrame({"event_id": ["e1"], "adapter": ["k"], "process": ["p"], "start_bin": [100], "end_bin": [109]})
    out = common.evaluate_segment(units, {"t": {"threshold": 0.5}}, 1.0, events, 30)
    assert out["t"]["eventRecall"] == 1.0 and out["t"]["medianDelay"] == 5.0
    assert out["t"]["unitRecall"] == pytest.approx(0.1) and out["t"]["unitRecallByLabel"] == {"syn_flood": 0.1}
    assert out["t"]["precision"] == 1.0 and out["t"]["alertShareNormal"] == 0.0 and out["t"]["normalEpisodesPerDay"] == 0


def test_minute_intervals_use_the_server_gap_rule():
    minutes = pd.DataFrame({"adapter": "a", "process": "p", "bin": [1, 2, 3, 14, 30, 30]})
    out = common.minute_intervals(minutes, 10)
    assert out[["start_bin", "end_bin", "minutes"]].values.tolist() == [[1, 14, 4], [30, 30, 1]]


def test_external_run_set_scores_resumes_and_refuses_other_settings(iot, tmp_path):
    xp = iot["xp"]
    window = iot["sets"]["window"]
    adapters = [models.REGISTRY[n] for n in ("trend_iforest", "window_rule", "robust_z", "trend_iforest_allkeys")]
    kwargs = dict(threads=1, root=tmp_path, xp=xp, xp_sha="x", protocol_sha="p", prov={}, log=lambda *a: None)
    total = sum(len(a.settings) for a in adapters)
    counts = common.run_set(window, adapters, [11], **kwargs)
    assert counts == {"done": total, "skipped": 0, "failed": 0}
    folder = common.result_dir(tmp_path, "iot_sfc", "window", "all", "normal_only")
    assert folder.parts[-2:] == ("normal_only", "all")
    result = json.loads((folder / "window__X__robust_z__default__s11.json").read_text(encoding="utf-8"))
    scores = np.load(folder / "window__X__robust_z__default__s11.scores.npz")
    tune = window.tune.table.assign(score=scores["tune"])
    kept = ~tune["excluded"].to_numpy()
    assert result["thresholds"]["values"]["rate1pct"]["threshold"] == metrics.threshold_at_rate(
        tune.loc[kept, "score"].to_numpy(dtype="float64"), 0.01)
    assert 0 <= result["eval"]["prAuc"] <= 1 and result["eval"]["positiveUnits"] == 39
    assert "eventRecall" in result["eval"]["rate1pct"] and result["config"]["input"] == "X"
    assert result["thresholds"]["main"] == "normalRate1pct" and result["config"]["trainScope"] == "normal_only"
    assert result["runSettings"]["trainScope"] == "normal_only"
    assert common.run_set(window, adapters, [11], **kwargs) == {"done": 0, "skipped": total, "failed": 0}
    with pytest.raises(run_eval.SettingsMismatch):
        common.run_set(window, adapters, [11], **{**kwargs, "xp_sha": "other"})
    row = iot["sets"]["row"]
    counts = common.run_set(row, [models.REGISTRY[n] for n in ("ecod", "row_rule", "row_random")], [11], **kwargs)
    assert counts["done"] == 3 and counts["failed"] == 0
    table = common.load_results(tmp_path, "iot_sfc", "row")
    assert set(table["model"]) == {"ecod", "row_rule", "row_random"} and table["prAuc"].between(0, 1).all()


def test_external_bundle_without_data_writes_a_status(tmp_path, capsys):
    run_eval.main(["--bundle", "external", "--runs", str(tmp_path)])
    files = list((tmp_path / "external").glob("external_status_*.json"))
    status = json.loads(files[0].read_text(encoding="utf-8"))
    assert len(files) == 1 and status["status"] == "not_available" and "invented zip" in status["notes"]["iotSfc"]


# ---------------------------------------------------------------- RQ4

def _write_external(root, dataset, frame, values, group="all", scope="normal_only", seed=11):
    folder = common.result_dir(root, dataset, frame, group, scope)
    folder.mkdir(parents=True, exist_ok=True)
    for (model, setting), auc in values.items():
        adapter = models.REGISTRY[model]
        result = {"status": "ok", "config": {"group": group, "model": model, "setting": setting, "seed": seed,
                                             "trainScope": scope,
                                             "baseline": adapter.baseline, "sensitivity": adapter.sensitivity},
                  "thresholds": {"main": "rate1pct"}, "eval": {"prAuc": auc, "rate1pct": {"unitRecall": auc}},
                  "timing": {}}
        (folder / f"{frame}__X__{model}__{setting}__s{seed}.json").write_text(json.dumps(result), encoding="utf-8")


def _rank_results(values_by_type):
    """Row input B: one config per (model, setting); cell PR-AUC per design type from `values_by_type`."""
    configs, records, auc = [], [], []
    for (model, setting) in values_by_type[next(iter(values_by_type))]:
        cid = f"{model}-{setting}"
        configs.append({"id": cid, "frame": "row", "input": "B", "model": model, "setting": setting, "seed": 11,
                        "baseline": False, "sensitivity": False})
        for design, values in values_by_type.items():
            cell = f"custom/{design}/medium"
            records.append({"event_id": f"{cid}-{design}", "config": cid, "cell": cell, "design_type": design,
                            "claim": True})
            auc.append({"config": cid, "cell": cell, "prAuc": values[(model, setting)], "events": 30})
    return {"configs": pd.DataFrame(configs), "eval": pd.DataFrame(records), "tune": pd.DataFrame(),
            "cellPrAuc": pd.DataFrame(auc)}


def test_rq4_report_type_matched_main_and_all_cells_sensitivity(tmp_path):
    points = [("iforest", "a"), ("iforest", "b"), ("ecod", "default"), ("lof", "c")]
    fm = dict(zip(points, (0.9, 0.7, 0.5, 0.3)))
    spike = dict(zip(points, (0.1, 0.3, 0.5, 0.95)))
    results = _rank_results({"feature_mismatch": fm, "sudden_spike_count_elapsed": spike})
    # FlowBench (feature mismatch) external ranking = the feature-mismatch synthetic ranking
    _write_external(tmp_path, "flowbench", "row", {p: v for p, v in zip(points, (0.8, 0.6, 0.4, 0.2))}, group="wf_a")
    _write_external(tmp_path, "flowbench", "row", {p: v for p, v in zip(points, (0.7, 0.5, 0.3, 0.1))}, group="wf_b")
    # a baseline in the external results is not a point
    _write_external(tmp_path, "flowbench", "row", {("row_rule", "default"): 0.99}, group="wf_a")
    # IoT-SFC row ranking = the reverse of the spike ranking (a reference pair: never in the main value)
    _write_external(tmp_path, "iot_sfc", "row", {p: v for p, v in zip(points, (0.9, 0.6, 0.3, 0.1))})
    # label-blind FlowBench runs (sensitivity) rank the other way round: they never change the main verdict
    _write_external(tmp_path, "flowbench", "row", {p: v for p, v in zip(points, (0.1, 0.2, 0.3, 0.4))}, group="wf_a",
                    scope="unlabeled_all")
    report = rq34.rq4_report(results, tmp_path, RULES)
    blind = {(p["frame"], p["dataset"]): p for p in report["sensitivityUnlabeledAll"]["pairs"]}
    assert blind[("row", "flowbench")]["spearman"] == pytest.approx(-1.0) and report["trainScopeMain"] == "normal_only"
    assert rq34.external_points(tmp_path, "flowbench", "row", "unlabeled_all")["lof__c"] == 0.4
    pairs = {(p["frame"], p["dataset"]): p for p in report["main"]["pairs"]}
    assert pairs[("row", "flowbench")]["spearman"] == pytest.approx(1.0) and pairs[("row", "flowbench")]["sameTop"]
    assert pairs[("row", "flowbench")]["verdict"] == "yes" and pairs[("row", "flowbench")]["points"] == 4
    assert ("row", "iot_sfc") not in pairs and report["main"]["medianSpearman"] == pytest.approx(1.0)
    reference = {(p["frame"], p["dataset"]): p for p in report["referenceOnly"]["pairs"]}
    assert reference[("row", "iot_sfc")]["spearman"] == pytest.approx(-1.0) and reference[("row", "iot_sfc")]["verdict"] == "no"
    assert reference[("row", "iot_sfc")]["typeMatched"] == ["sudden_spike_count_elapsed"]  # the count-only cell is left out
    assert ("row", "iot_sfc") not in {(p["frame"], p["dataset"]) for p in report["sensitivityUnlabeledAll"]["pairs"]}
    assert pairs[("window", "iot_sfc")]["verdict"] == "cannot_judge"
    assert pairs[("window", "iot_sfc")]["reason"] == "not_run_this_time"
    assert pairs[("window", "flowbench")]["reason"] == "no_mapping"
    assert pairs[("row", "flowbench")]["externalRuns"]["runs"] == 2  # wf_a / wf_b, seed 11
    # sensitivity: synthetic = mean over both types -> (0.5, 0.5, 0.5, 0.625): lof is first, the external first is iforest
    sensitivity = {(p["frame"], p["dataset"]): p for p in report["sensitivityAllClaimCells"]["pairs"]}
    assert sensitivity[("row", "flowbench")]["sameTop"] is False
    assert aggregate.synthetic_rank_points(results, "row", "B", design_types=["feature_mismatch"]) == {
        f"{m}__{s}": v for (m, s), v in fm.items()}


# ---------------------------------------------------------------- RQ3

def _fake_cache(root, adapter="A", process="P"):
    """cache/<plan>/s11/eval with one Numalogic spike batch and one custom elapsed-shift batch. Real batch shape: the
    rows file holds only the rows the batch changed, and every not-injected row in it is marked excluded
    (`injection.py`: excluded = indirect | not injected | real failure)."""
    segment = root / "s11" / "eval"
    (segment / "_numalogic").mkdir(parents=True)
    bins = pd.DataFrame({"adapter": adapter, "process": process, "bin": np.arange(200), "arrivals": 6,
                         "elapsed_p50": 1000.0})
    bins.to_parquet(segment / "_numalogic" / "segment_bins.parquet", index=False)
    manifest = {"batches": {"spike_b0": {"cell": "numalogic/sudden_spike_count/medium", "status": "ok"},
                            "delay_b0": {"cell": "custom/feature_mismatch_elapsed/medium", "status": "ok"},
                            "native_b0": {"cell": "numalogic/sudden_spike_count_elapsed/medium/native", "status": "ok"}}}
    (segment / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    for name in manifest["batches"]:
        (segment / name).mkdir()
        pd.DataFrame({"event_id": [name], "adapter": [adapter], "process": [process], "start_bin": [100], "end_bin": [109],
                      "claim": [name != "native_b0"]}).to_parquet(segment / name / "events.parquet", index=False)
    ticks = np.arange(101, 140)
    pd.DataFrame({"adapter": adapter, "process": process, "tick": ticks, "arrivals_5": 60.0, "injected": True,
                  "excluded": False}).to_parquet(segment / "spike_b0" / "window.parquet", index=False)
    pd.DataFrame({"uid": np.arange(6), "adapter": adapter, "process": process,
                  "elapsed_raw": [3000.0] * 3 + [1000.0] * 3, "injected": [True] * 3 + [False] * 3,
                  "excluded": [False] * 3 + [True] * 3, "status": "S"}).to_parquet(
        segment / "delay_b0" / "rows_B.parquet", index=False)


def test_synthetic_samples_from_the_injection_cache_by_hand(tmp_path):
    _fake_cache(tmp_path)
    asked = []

    def clean_rows(keys):
        asked.append(sorted(keys))
        return pd.DataFrame({"adapter": ["A"] * 4 + ["B"], "process": ["P"] * 4 + ["P"],
                             "elapsed_raw": [900.0, 1000.0, 1000.0, 1100.0, 99999.0]})

    samples = rq34.synthetic_samples(tmp_path, [11], clean_rows=clean_rows)
    spike = samples["sudden_spike_count"]
    # clean arrivals_5 = 30 everywhere (196 ticks); injected ticks fully inside [100, 109]: 105..110 -> 60 / 30 = 2
    assert np.allclose(spike["anomaly"], 2.0) and len(spike["anomaly"]) == 6
    assert np.allclose(spike["normal"], 1.0) and len(spike["normal"]) == 196
    delay = samples["feature_mismatch"]
    # anomaly: the 3 injected rows / 1000; normal: the CLEAN rows of the event key (A, P) only — the batch's
    # not-injected rows are all excluded and the other key's row is not used
    assert np.allclose(delay["anomaly"], 3.0) and len(delay["anomaly"]) == 3
    assert np.allclose(np.sort(delay["normal"]), [0.9, 1.0, 1.0, 1.1]) and asked == [[("A", "P")]]
    assert delay["info"]["normalKeys"] == 1
    # without the clean rows the normal side is empty: the batch files alone never give it (old behaviour gave 0 rows)
    alone = rq34.synthetic_samples(tmp_path, [11])["feature_mismatch"]
    assert len(alone["normal"]) == 0 and alone["info"]["normalSource"] == "not_given"


def test_clean_row_loader_reads_the_main_evaluation_clean_rows_of_the_asked_keys():
    """Same rows as the main evaluation's clean row units of that key (full load), real-failure windows left out."""
    frame = process_frame(minutes=3 * 1440, per_minute=1, extras=False, start="2000-01-03 00:00:00", seed=5)
    bad = frame.index[(frame["processId"] == "P_A") & (frame["startTime"] >= pd.Timestamp("2000-01-05 12:00:00"))][0]
    frame["status"] = frame["status"].astype("object")
    frame.loc[bad, "status"] = "N"
    split = {"train": ["2000-01-03"], "tune": ["2000-01-04"], "eval": ["2000-01-05"]}
    loader = rq34.clean_row_loader(None, split, "fx", lookback=30, frame=frame)
    out = loader([("DB.READER", "P_A")])
    assert set(zip(out["adapter"], out["process"])) == {("DB.READER", "P_A")}
    base = dataset.load(None, split, "fx", frame=frame)
    units = run_eval.UnitSource(base).row("eval", "A")
    mine = (units.meta["process"] == "P_A").to_numpy()
    kept = mine & ~units.table["excluded"].to_numpy(dtype=bool)
    assert (mine & units.table["excluded"].to_numpy(dtype=bool)).any()  # the N row's window is left out
    assert np.array_equal(np.sort(out["elapsed_raw"].to_numpy()), np.sort(units.meta.loc[kept, "elapsed_raw"].to_numpy()))
    assert len(loader([])) == 0


def test_rq3_report_similar_not_similar_and_no_counterpart(tmp_path):
    _fake_cache(tmp_path)
    synthetic = rq34.synthetic_samples(tmp_path, [11])
    rng = np.random.default_rng(0)
    spike = {"anomaly": 2.0 + rng.normal(0, 0.05, 400), "normal": 1.0 + rng.normal(0, 0.05, 2000)}
    synthetic["sudden_spike_count"] = {"anomaly": 2.0 + rng.normal(0, 0.05, 400), "normal": 1.0 + rng.normal(0, 0.05, 2000)}
    far = {"anomaly": 50.0 + rng.normal(0, 0.05, 400), "normal": 1.0 + rng.normal(0, 0.05, 2000),
           "info": {"cause": "unconfirmed"}}
    out = rq34.rq3_report(synthetic, {"iot_sfc": {"sudden_spike_count": spike},
                                      "customer_burst": {"sudden_spike_count": far}}, RULES)
    sources = out["sudden_spike_count"]["sources"]
    assert sources["iot_sfc"]["verdict"] == "similar" and sources["iot_sfc"]["agreeing"] == 4
    # the primary source (IoT-SFC) answers; the customer burst is a reference only
    assert out["sudden_spike_count"]["verdict"] == "similar" and out["sudden_spike_count"]["primary"] == "iot_sfc"
    assert sources["iot_sfc"]["role"] == "primary" and sources["customer_burst"]["role"] == "reference"
    # 50x vs 2x: both are above every normal p95 and fully separated (share, AUC agree), median multiple and KS / W do not
    assert sources["customer_burst"]["verdict"] == "not_similar" and sources["customer_burst"]["agreeing"] == 2
    assert "unconfirmed" in sources["customer_burst"]["note"]
    assert out["gradual_drift"] == {"verdict": "cannot_judge", "reason": "no_real_counterpart", "primary": None}
    assert out["feature_mismatch"]["verdict"] == "cannot_judge"  # no FlowBench sample given
    # without IoT-SFC the spike answer is 'cannot_judge' even though the reference source is compared
    alone = rq34.rq3_report(synthetic, {"customer_burst": {"sudden_spike_count": far}}, RULES)["sudden_spike_count"]
    assert alone["verdict"] == "cannot_judge" and alone["reason"] == "no_primary_real_source"
    assert alone["sources"]["customer_burst"]["verdict"] == "not_similar"


def test_customer_burst_sample_by_hand():
    """Normal day: 3 rows / minute per key -> arrivals_5 = 15. Burst day 10:00-10:30, plus 30 N rows / minute on P_A in
    10:10-10:20: the 7 ticks whose 5-minute span lies inside [10:10, 10:21) give 165 / 15 = 11 (P_A) and 1 (P_B)."""
    normal = process_frame(minutes=1440, per_minute=3, extras=False, start="2000-01-03 00:00:00", seed=1)
    burst = process_frame(minutes=30, per_minute=3, extras=False, start="2000-01-04 10:00:00", seed=2)
    extra = []
    for minute in range(10, 21):
        for i in range(30):
            extra.append({"adapterType": "DB.READER", "processId": "P_A", "status": "N", "endTime": pd.NaT,
                          "startTime": pd.Timestamp("2000-01-04 10:00:00") + pd.Timedelta(minutes=minute, seconds=1 + i)})
    frame = pd.concat([normal, burst, pd.DataFrame(extra)], ignore_index=True)
    for column in ("adapterType", "processId", "status"):
        frame[column] = frame[column].astype("object")
    multiple = RULES["rq3"]["customerBurstKeyMinMultiple"]
    sample = rq34.customer_burst_sample(frame, ["2000-01-03"], "2000-01-04", "10:10-10:20", multiple)
    # P_B (1 x its normal median) is below 2 x: only P_A is kept
    assert np.round(sample["anomaly"], 6).tolist() == [11.0] * 7
    assert np.allclose(sample["normal"], 1.0) and sample["info"]["keysActiveInBurst"] == 2
    assert sample["info"]["keysKept"] == 1 and sample["info"]["keysBelowMultiple"] == 1
    assert sample["info"]["cause"] == "unconfirmed"


# ---------------------------------------------------------------- recommendation advices (5th check)

def test_recommendation_status_names_the_reason_after_beating_the_baselines():
    beat = lambda *reasons: {"beatsBaseline": True, "excludedBecause": list(reasons)}
    lost = {"beatsBaseline": False, "excludedBecause": ["baseline_not_beaten", "cost_over_limit"]}
    assert aggregate.recommendation_status([lost]) == "none_baseline_is_not_beaten"
    assert aggregate.recommendation_status([lost, beat("eval_alerts_over_cap")]) == "none_over_alert_budget"
    assert aggregate.recommendation_status([beat("cost_over_limit"), lost]) == "none_over_cost_limit"
    assert aggregate.recommendation_status([beat("cost_over_limit", "eval_alerts_over_cap")]) == \
        "none_over_alert_budget_and_cost"
    assert aggregate.recommendation_status([beat("cost_over_limit"), beat("eval_alerts_over_cap")]) == \
        "none_over_alert_budget_and_cost"


def _speed_results(*, cost, alerts=20.0, sources=None):
    """Row candidates iforest (reference) and ecod vs baseline row_rule (recall 0.5); iforest and ecod catch every
    event. `cost` = {model: p95 us per unit}; `sources` = {model: speedSource} (absent = no speed bundle)."""
    from research.evaluation.model_selection.tests.test_harness import _event, _results

    configs, records = [], []
    for model in ("iforest", "ecod", "row_rule"):
        for seed in (11, 23, 37):
            cid = f"{model}-s{seed}"
            configs.append({"id": cid, "frame": "row", "input": "B", "model": model,
                            "setting": models.setting_id(models.REGISTRY[model].settings[0]), "seed": seed,
                            "baseline": model == "row_rule", "sensitivity": False, "noUsable_budget24": False,
                            "evalEpisodesPerDay_budget24": alerts if model == "ecod" else 20.0,
                            "p95UsPerUnit": cost.get(model, np.nan)})
            for segment in ("tune", "eval"):
                for i in range(30):
                    hit = True if model != "row_rule" else i < 15
                    records.append(_event(segment, cid, "custom/feature_mismatch/medium", "custom", "feature_mismatch",
                                          "medium", hit, i))
    results = _results(records, configs)
    for column in ("noUsable_budget24", "evalEpisodesPerDay_budget24", "sensitivity", "p95UsPerUnit"):
        results["configs"][column] = [c[column] for c in configs]
    if sources is not None:
        results["configs"]["speedSource"] = results["configs"]["model"].map(sources).fillna("main_run")
    return results


def test_detection_pattern_puts_synthetic_and_external_recall_side_by_side(tmp_path):
    results = _speed_results(cost={})
    setting = models.setting_id(models.REGISTRY["iforest"].settings[0])
    _write_external(tmp_path, "flowbench", "row", {("iforest", setting): 0.4}, group="wf_a")
    rows = {(r["dataset"], r["model"]): r for r in rq34.detection_pattern(results, tmp_path, RULES)}
    # feature mismatch medium: iforest catches every synthetic event; external unit recall = the stored main value
    assert rows[("flowbench", "iforest")]["syntheticEventRecall"] == 1.0
    assert rows[("flowbench", "iforest")]["externalUnitRecall"] == 0.4
    assert rows[("flowbench", "ecod")]["externalUnitRecall"] is None
    assert rows[("iot_sfc", "iforest")]["syntheticEventRecall"] is None  # no spike cell in these results


def test_recommend_cost_status_and_speed_sources():
    # ecod costs 120 us per unit (> 50 us and > 2 x iforest's 10): left out for cost only; iforest itself is fine
    out = aggregate.recommend(_speed_results(cost={"iforest": 10.0, "ecod": 120.0, "row_rule": 1.0}), RULES, "row")
    ecod = next(c for c in out["candidates"] if c["model"] == "ecod")
    assert out["recommended"] == "iforest" and ecod["excludedBecause"] == ["cost_over_limit"]
    assert ecod["speedSource"] == "main_run" and out["speedSourcesMixed"] is False
    assert out["excludedAfterBeatingBaseline"] == {"ecod": ["cost_over_limit"]}
    # both candidates over the cost limit -> none_over_cost_limit (was none_baseline_is_not_beaten before)
    out = aggregate.recommend(_speed_results(cost={"iforest": 60.0, "ecod": 60.0}), RULES, "row")
    assert out["recommended"] is None and out["status"] == "none_over_cost_limit"
    # one over the alert cap, one over the cost limit -> both reasons
    out = aggregate.recommend(_speed_results(cost={"iforest": 60.0, "ecod": 10.0}, alerts=49.0), RULES, "row")
    assert out["status"] == "none_over_alert_budget_and_cost"
    # iforest measured alone, ecod from the main run: the cost comparison mixes the two sources
    out = aggregate.recommend(_speed_results(cost={"iforest": 10.0, "ecod": 12.0},
                                             sources={"iforest": "measured_alone"}), RULES, "row")
    sources = {c["model"]: c["speedSource"] for c in out["candidates"]}
    assert sources == {"iforest": "measured_alone", "ecod": "main_run"} and out["referenceSpeedSource"] == "measured_alone"
    assert out["speedSourcesMixed"] is True and out["speedSources"] == ["main_run", "measured_alone"]


# ---------------------------------------------------------------- review fixes (per-dataset hash, FlowBench only, RQ3 / RQ4 rules)

def test_external_sha_is_per_dataset(tmp_path):
    """A dataset's run setting hashes the shared sections and its own block only: editing IoT-SFC text never blocks
    resuming FlowBench runs (and the other way round); the shared threshold rules move both."""
    xp = common.load_external_protocol()

    def sha(content, dataset):
        path = tmp_path / f"xp_{len(list(tmp_path.iterdir()))}.json"
        path.write_text(json.dumps(content), encoding="utf-8")
        return common.external_sha(dataset, path)

    flow, iot = sha(xp, "flowbench"), sha(xp, "iot_sfc")
    assert flow == common.external_sha("flowbench") and flow != iot
    edited = copy.deepcopy(xp)
    edited["datasets"]["iot_sfc"]["teamResult"] = "other text"
    edited["typeMap"]["zero_drop"]["iot_sfc"] = "other text"
    assert sha(edited, "flowbench") == flow and sha(edited, "iot_sfc") != iot
    edited = copy.deepcopy(xp)
    edited["datasets"]["flowbench"]["columns"] = edited["datasets"]["flowbench"]["columns"][:-1]
    assert sha(edited, "flowbench") != flow and sha(edited, "iot_sfc") == iot
    edited = copy.deepcopy(xp)
    edited["thresholds"]["alertRate"] = 0.02
    assert sha(edited, "flowbench") != flow and sha(edited, "iot_sfc") != iot
    with pytest.raises(ValueError):
        common.external_sha("other")


def test_external_bundle_runs_flowbench_only_unless_iot_is_asked(tmp_path):
    from research.evaluation.model_selection.external import run as external_run

    # an IoT-SFC folder without --datasets iot_sfc stops (exit 2) instead of running IoT-SFC
    with pytest.raises(SystemExit) as stop:
        run_eval.main(["--bundle", "external", "--runs", str(tmp_path), "--iot-sfc", str(tmp_path / "none")])
    assert stop.value.code == 2
    with pytest.raises(ValueError, match="iot_sfc_not_selected"):
        external_run.run_external(runs=tmp_path, iot_dir=tmp_path / "none")
    _write_flowbench(tmp_path / "fb")
    xp = common.load_external_protocol()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(common, "load_external_protocol", lambda path=None: {**xp, "datasets": {**xp["datasets"], "flowbench": {
            **xp["datasets"]["flowbench"], "workflows": ["wf_a"]}}})
        out = external_run.run_external(runs=tmp_path, flowbench_dir=tmp_path / "fb", dry_run=True, log=lambda *a: None)
    assert {s["dataset"] for s in out["sets"]} == {"flowbench"} and out["notes"]["datasets"] == ["flowbench"]
    assert "not run" in out["notes"]["iotSfc"] and "unit (job) recall" in out["notes"]["metrics"]


def test_rq4_external_points_average_the_shared_runs_only(tmp_path):
    """Reviewer case: two models 0.60 / 0.55 on two workflows, a third model only on one workflow (0.20; its other run
    failed). Every point is averaged over the one shared run, the missing run is listed; no shared run -> nothing."""
    a, b, c = ("iforest", "a"), ("ecod", "default"), ("lof", "c")
    _write_external(tmp_path, "flowbench", "row", {a: 0.60, b: 0.55, c: 0.20}, group="wf_a")
    _write_external(tmp_path, "flowbench", "row", {a: 0.90, b: 0.95}, group="wf_b")
    points, info = rq34.external_points_info(tmp_path, "flowbench", "row")
    assert points == {"iforest__a": 0.60, "ecod__default": 0.55, "lof__c": 0.20}  # wf_b left out for everyone
    assert info["missingRuns"] == {"lof__c": ["wf_b/s11"]} and info["runs"] == 1 and info["leftOutRuns"] == ["wf_b/s11"]
    # the same runs everywhere: plain mean over groups and seeds
    _write_external(tmp_path, "flowbench", "row", {c: 0.40}, group="wf_b")
    points, info = rq34.external_points_info(tmp_path, "flowbench", "row")
    assert points["iforest__a"] == pytest.approx(0.75) and points["lof__c"] == pytest.approx(0.30) and not info["missingRuns"]
    # no run shared by every point -> empty points, RQ4 cannot judge
    other = tmp_path / "other"
    _write_external(other, "flowbench", "row", {a: 0.6, b: 0.5}, group="wf_a")
    _write_external(other, "flowbench", "row", {c: 0.2}, group="wf_b")
    points, info = rq34.external_points_info(other, "flowbench", "row")
    assert points == {} and info["status"] == "no_common_runs"
    results = _rank_results({"feature_mismatch": {a: 0.9, b: 0.5, c: 0.3}})
    pair = next(p for p in rq34.rq4_report(results, other, RULES)["main"]["pairs"] if p["dataset"] == "flowbench"
                and p["frame"] == "row")
    assert pair["verdict"] == "cannot_judge" and pair["reason"] == "no_common_runs"


def test_rq4_all_equal_scores_cannot_judge():
    points = {f"m{i}__s": float(i) for i in range(4)}
    flat = {k: 0.5 for k in points}
    out = aggregate.rq4({("row", "x"): (points, flat), ("row", "y"): (points, points)}, RULES)
    first, second = out["pairs"]
    assert first["verdict"] == "cannot_judge" and first["reason"] == "constant_scores" and first["spearman"] is None
    assert second["verdict"] == "yes" and out["medianSpearman"] == pytest.approx(1.0)  # the NaN never enters the median


def test_rq3_report_reasons_never_empty():
    rng = np.random.default_rng(1)
    sample = lambda m: {"anomaly": m + rng.normal(0, 0.05, 300), "normal": 1.0 + rng.normal(0, 0.05, 1500)}
    synthetic = {"feature_mismatch": sample(3.0), "sudden_spike_count": sample(2.0)}
    out = rq34.rq3_report(synthetic, {"flowbench": {"feature_mismatch": sample(3.0)},
                                      "customer_burst": {"sudden_spike_count": sample(2.0)}}, RULES, not_run=["iot_sfc"])
    assert out["feature_mismatch"]["verdict"] == "similar" and "flowbench" in out["feature_mismatch"]["reason"]
    assert out["sudden_spike_count"]["verdict"] == "cannot_judge"
    assert out["sudden_spike_count"]["reason"] == "primary_source_not_run"
    assert out["sudden_spike_count"]["sources"]["customer_burst"]["role"] == "reference"
    no_normal = rq34.rq3_report({"feature_mismatch": {"anomaly": np.ones(10) * 3, "normal": np.zeros(0)}},
                                {"flowbench": {"feature_mismatch": sample(3.0)}}, RULES)
    assert no_normal["feature_mismatch"]["reason"] == "no_synthetic_normal_sample"
    assert all(entry.get("reason") for entry in no_normal.values())


def test_rq34_report_full_path_on_invented_results(tmp_path):
    """`rq34_report` end to end: FlowBench parquet (invented), FlowBench results, an injection cache in the real batch
    shape and an invented PROCESS frame for the clean normal rows; IoT-SFC not run."""
    from research.evaluation.model_selection.external import run as external_run

    frame = process_frame(minutes=3 * 1440, per_minute=1, extras=False, start="2000-01-03 00:00:00", seed=5)
    split = {"train": ["2000-01-03"], "tune": ["2000-01-04"], "eval": ["2000-01-05"]}
    splits = tmp_path / "splits.json"
    splits.write_text(json.dumps({"plans": {"main": split}}), encoding="utf-8")
    _fake_cache(tmp_path / "cache" / "main", adapter="DB.READER", process="P_A")
    _write_flowbench(tmp_path / "fb")
    points = [("iforest", "a"), ("iforest", "b"), ("ecod", "default"), ("lof", "c")]
    _write_external(tmp_path / "runs" / "external", "flowbench", "row", dict(zip(points, (0.8, 0.6, 0.4, 0.2))),
                    group="wf_a")
    xp = common.load_external_protocol()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(common, "load_external_protocol", lambda path=None: {**xp, "datasets": {**xp["datasets"], "flowbench": {
            **xp["datasets"]["flowbench"], "workflows": ["wf_a"]}}})
        report = external_run.rq34_report(runs=tmp_path / "runs", plan="main", cache=tmp_path / "cache",
                                          flowbench_dir=tmp_path / "fb", splits=splits, clean_frame=frame)
    json.dumps(report, default=str)  # what run_eval writes
    summary = external_run.rq34_summary(report)
    fm = report["rq3"]["feature_mismatch"]
    assert fm["verdict"] in ("similar", "not_similar") and fm["reason"] and fm["synthetic"]["normalValues"] > 0
    assert fm["synthetic"]["info"]["normalKeys"] == 1
    assert report["rq3"]["sudden_spike_count"]["reason"] == "primary_source_not_run"
    assert "iot_sfc" in report["notRunThisTime"] and "unit (job) recall" in report["metricNote"]
    assert report["realSources"] == ["flowbench"]
    # no main-evaluation results here: every RQ4 pair cannot be judged, each with a reason
    assert all(p["verdict"] == "cannot_judge" and p["reason"] for p in summary["rq4"])
    assert {(p["frame"], p["dataset"]) for p in summary["rq4ReferenceOnly"]} == {("row", "iot_sfc")}
    assert not any("79" in text for text in report["limits"])


def test_capped_training_sample_keeps_normal_only_rows(tmp_path):
    """A capped model's seeded sample is drawn among the normal training rows (positions mapped back to row numbers):
    no label-1 row, exactly `train_cap` rows. unlabeled_all keeps the same sample as before (rows = 0..n-1)."""
    import dataclasses

    xp = common.load_external_protocol()
    xp = {**xp, "datasets": {**xp["datasets"], "flowbench": {**xp["datasets"]["flowbench"], "workflows": ["wf_a"]}}}
    _write_flowbench(tmp_path, rows=(400, 10, 20))
    capped = dataclasses.replace(models.REGISTRY["lof"], train_cap=50)
    xs = flowbench.build_set(tmp_path, "wf_a", xp)
    train = common.train_inputs(xs, capped, 11)
    labels = xs.train.table.set_index("uid").loc[train.meta["uid"], "label"]
    assert len(train.X) == 50 and int(labels.sum()) == 0  # the old code took positions as rows: label-1 rows got in
    normal_rows = np.flatnonzero(xs.train.table["label"].to_numpy() == 0)
    picked = np.sort(np.random.default_rng(11).choice(len(normal_rows), size=50, replace=False))
    assert np.array_equal(train.meta["uid"].to_numpy(), xs.train.table["uid"].to_numpy()[normal_rows[picked]])
    blind = flowbench.build_set(tmp_path, "wf_a", xp, "unlabeled_all")
    sample = common.train_inputs(blind, capped, 11)
    expected = np.sort(np.random.default_rng(11).choice(400, size=50, replace=False))
    assert np.array_equal(sample.meta["uid"].to_numpy(), blind.train.table["uid"].to_numpy()[expected])


def test_forecast_follows_threads_and_scores_do_not_change():
    rng = np.random.default_rng(0)
    X = rng.normal(size=(3000, 30, 4))
    adapter = models.REGISTRY["forecast_residual"]
    setting = adapter.settings[0]
    scores = {}
    for threads in (1, 4):
        model = adapter.fit(models.Inputs(X[:2000], pd.DataFrame(index=range(2000)), {}), setting, 11, threads)
        assert model["threads"] == threads
        scores[threads] = adapter.score(model, models.Inputs(X[2000:], pd.DataFrame(index=range(1000)), {}))
    assert np.array_equal(scores[1], scores[4])


def test_re2_keeps_the_earlier_verdict_read_from_the_earlier_report(tmp_path):
    rng = np.random.default_rng(2)
    sample = lambda m: {"anomaly": m + rng.normal(0, 0.05, 200), "normal": 1.0 + rng.normal(0, 0.05, 800),
                        "info": {"cases": 4}}
    synthetic = {"feature_mismatch": sample(3.0)}
    earlier = tmp_path / "rq34.json"
    earlier.write_text(json.dumps({"rq3": {"feature_mismatch": {"sources": {"rcaeval_re2": {
        "verdict": "similar", "agreeing": 3}}}}}), encoding="utf-8")
    out = rq34.rq3_report(synthetic, {"rcaeval_re2": {"feature_mismatch": sample(3.0)}}, RULES,
                          earlier=rq34.earlier_verdicts(earlier))
    entry = out["feature_mismatch"]["sources"]["rcaeval_re2"]
    assert entry["verdict"] == "similar" and entry["earlier"]["agreeing"] == 3
    assert entry["samples"]["realAnomalyValues"] == 200 and entry["samples"]["realCases"] == 4
    missing = rq34.rq3_report(synthetic, {"rcaeval_re2": {"feature_mismatch": sample(3.0)}}, RULES)
    assert missing["feature_mismatch"]["sources"]["rcaeval_re2"]["verdict"] == "earlier_value_missing"
