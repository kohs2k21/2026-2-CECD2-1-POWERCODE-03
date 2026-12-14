"""RCAEval RE2, Online Boutique cases (Hugging Face `phamquiluan/RCAEval`) -> row-frame unit sets, one per fault kind.

Each case folder `re2ob_<service>_<fault>_<repetition>/` holds `traces.parquet` (one row per span) and
`inject_time.txt` (unix seconds); `cases.parquet` is the case index (root-cause service, fault, repetition). Only the
row frame exists here: a case lasts about 24 minutes (12 normal + 12 after the injection), too short for a 30-minute
window, and cases were recorded on different days, so they cannot be joined in time.

Mapping (`external_protocol.json` datasets.rcaeval_re2):
- one row unit = one span. Key = (serviceName, operationName); adapter kind = serviceName; elapsed = duration / 1000
  (duration is in microseconds); error = statusCode not 0 (empty = 0). The count columns of row input A have no pair
  (one span = one call: always 1 / 1 / 0 / 0) and are left out.
- predecessor gap (input B) = the end of the previous sibling span (same trace, same parent, ordered by start) -> this
  span's start, in ms; none (first child or root) -> gap 0 and `no_predecessor` 1. `data.predecessor_gap` is NOT used:
  it pairs rows by process id, and here one trace calls the same key many times.
- labels: in scope (feature_mismatch) = spans that start at or after the injection AND belong to the root-cause
  service or are the direct parent (caller) of a root-cause span; normal = spans that end at or before the injection;
  excluded = every other span after the injection (indirect effects) and spans crossing the injection time.
- split by repetition: 1 = train, 2 = tune, 3 = eval (a (service, fault) without exactly the three repetitions is left
  out; a case whose index shows fewer than `minMinutesAfterInject` minutes after the injection is left out; both
  counted). Nothing of the evaluation repetition reaches training, centering or thresholds.
- group = fault kind (cpu, mem, disk, delay, loss, socket): the five root-cause services of one fault kind are pooled.
- rows are reduced by seeded samples (caps in the settings, hashed): sample positions are mapped back to row numbers.

Download (public files, no login):

    python -m research.evaluation.model_selection.external.rcaeval_re2 fetch --out <folder> [--list-only]
    python -m research.evaluation.model_selection.external.rcaeval_re2 plan --folder <folder>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.parse
import urllib.request
import zlib
from pathlib import Path, PurePosixPath
from typing import Callable, Mapping, Sequence

import numpy as np
import pandas as pd

from . import common

DATASET = "rcaeval_re2"
SEGMENTS = ("train", "tune", "eval")
READ_COLUMNS = ["traceID", "spanID", "parentSpanID", "serviceName", "operationName", "startTime", "duration", "statusCode"]
FEATURES = ("elapsed_ms", "error_ratio", "elapsed_key_centered", "predecessor_gap_ms", "no_predecessor")
NORMAL, ANOMALY, INDIRECT, CROSSING = 0, 1, 2, 3  # row classes
CLASS_NAMES = {NORMAL: "normal", ANOMALY: "anomaly", INDIRECT: "excludedAfterInjection", CROSSING: "excludedCrossing"}
UID_BASE = {"train": 0, "tune": 1 << 40, "eval": 2 << 40}  # uid = base + row number in the pooled repetition


def settings(xp: Mapping) -> Mapping:
    return xp["datasets"][DATASET]


# ---------------------------------------------------------------- case plan

def load_index(folder: Path, xp: Mapping) -> pd.DataFrame:
    """Case index rows of the configured system (RE2-OB)."""
    path = Path(folder) / settings(xp)["indexFile"]
    if not path.exists():
        raise FileNotFoundError(f"rcaeval_re2_index_missing:{path.name}")
    index = pd.read_parquet(path, columns=["case", "dataset", "root_cause_service", "fault", "repetition", "inject_time",
                                           "time_end", "n_traces"])
    return index[index["dataset"].astype(str) == settings(xp)["indexDataset"]].reset_index(drop=True)


def plan_cases(index: pd.DataFrame, xp: Mapping, faults: Sequence[str] | None = None) -> dict:
    """{fault: {segment: [case, ...]}} by repetition, plus the left-out cases and why. Rules (settings):
    a (service, fault) whose repetitions are not exactly the split's three -> all its cases out ('rounds'); a case with
    time_end - inject_time < minMinutesAfterInject minutes in the index -> out ('short_after_injection')."""
    rule = settings(xp)
    by_round = {int(v): k for k, v in rule["split"].items()}
    wanted = list(faults) if faults else list(rule["faults"])
    unknown = sorted(set(wanted) - set(rule["faults"]))
    if unknown:
        raise ValueError(f"unknown_rcaeval_re2_fault:{','.join(unknown)}")
    assign = {fault: {s: [] for s in SEGMENTS} for fault in wanted}
    dropped = []
    rows = index[index["fault"].astype(str).isin(wanted)]
    for (service, fault), group in rows.groupby(["root_cause_service", "fault"], sort=True):
        reps = sorted(int(r) for r in group["repetition"])
        if reps != sorted(by_round):
            dropped += [{"case": c, "reason": "rounds", "repetitions": reps} for c in group["case"]]
            continue
        for item in group.sort_values("repetition").itertuples(index=False):
            after = (int(item.time_end) - int(item.inject_time)) / 60.0
            if after < float(rule["minMinutesAfterInject"]):
                dropped.append({"case": item.case, "reason": "short_after_injection", "minutesAfterInject": round(after, 1)})
                continue
            assign[str(fault)][by_round[int(item.repetition)]].append(str(item.case))
    return {"assign": assign, "dropped": dropped, "faults": wanted}


def case_files(folder: Path, case: str, xp: Mapping) -> dict[str, Path]:
    rule = settings(xp)
    return {"traces": Path(folder) / case / rule["tracesFile"], "inject": Path(folder) / case / rule["injectFile"]}


def missing_files(folder: Path, plan: Mapping, xp: Mapping) -> list[str]:
    out = []
    for parts in plan["assign"].values():
        for cases in parts.values():
            for case in cases:
                out += [f"{case}/{p.name}" for p in case_files(folder, case, xp).values() if not p.exists()]
    return out


# ---------------------------------------------------------------- one case

def sibling_gap(trace: np.ndarray, parent: np.ndarray, span: np.ndarray, start: np.ndarray, end: np.ndarray
                ) -> tuple[np.ndarray, np.ndarray]:
    """(gap ms, found): previous sibling (same trace, same parent, ordered by start then span id) end -> this start.
    Spans without a parent id have no sibling. Negative gaps (overlapping siblings) are kept as they are."""
    n = len(start)
    gap, found = np.zeros(n, dtype="float64"), np.zeros(n, dtype=bool)
    has_parent = pd.notna(parent) & (pd.Series(parent, dtype="object").fillna("").astype(str).to_numpy() != "")
    rows = np.flatnonzero(has_parent)
    if len(rows) < 2:
        return gap, found
    tr = pd.factorize(pd.Series(trace[rows], dtype="object"))[0]
    pa = pd.factorize(pd.Series(parent[rows], dtype="object"))[0]
    sp = pd.factorize(pd.Series(span[rows], dtype="object"), sort=True)[0]
    order = np.lexsort((sp, start[rows], pa, tr))
    ordered = rows[order]
    same = (tr[order][1:] == tr[order][:-1]) & (pa[order][1:] == pa[order][:-1])
    current, previous = ordered[1:][same], ordered[:-1][same]
    gap[current] = (start[current] - end[previous]) / 1000.0
    found[current] = True
    return gap, found


def read_case(folder: Path, case: str, root_service: str, xp: Mapping, *, gaps: bool = True) -> tuple[pd.DataFrame, dict]:
    """One case -> rows (service, operation, elapsed_ms, error, gap, found, cls) and its counts. Data files are read
    as data only (parquet columns, one integer in the text file)."""
    files = case_files(folder, case, xp)
    inject_s = int(files["inject"].read_text(encoding="ascii").strip())
    raw = pd.read_parquet(files["traces"], columns=READ_COLUMNS)
    inject = inject_s * 1_000_000  # startTime / duration are microseconds
    start = raw["startTime"].to_numpy(dtype=np.int64)
    end = start + raw["duration"].to_numpy(dtype=np.int64)
    service = raw["serviceName"].astype("object").to_numpy()
    span = raw["spanID"].astype("object").to_numpy()
    parent = raw["parentSpanID"].astype("object").to_numpy()
    root = service == root_service
    parent_ids = pd.Series(parent[root], dtype="object").dropna()
    caller = pd.Series(span, dtype="object").isin(set(parent_ids[parent_ids.astype(str) != ""])).to_numpy() & ~root
    after = start >= inject
    crossing = (start < inject) & (end > inject)
    cls = np.full(len(raw), INDIRECT, dtype=np.int8)
    cls[~after] = NORMAL
    cls[crossing] = CROSSING
    cls[after & (root | caller)] = ANOMALY
    status = pd.to_numeric(raw["statusCode"], errors="coerce").fillna(0).to_numpy()
    if gaps:
        gap, found = sibling_gap(raw["traceID"].astype("object").to_numpy(), parent, span, start, end)
    else:
        gap, found = np.zeros(len(raw)), np.zeros(len(raw), dtype=bool)
    rows = pd.DataFrame({"service": pd.Categorical(service), "operation": pd.Categorical(raw["operationName"].astype("object")),
                         "elapsed_ms": raw["duration"].to_numpy(dtype="float64") / 1000.0,
                         "error": (status != 0).astype("float64"), "gap": gap, "found": found, "cls": cls})
    counts = {CLASS_NAMES[k]: int((cls == k).sum()) for k in CLASS_NAMES}
    info = {"case": case, "rows": int(len(raw)), "injectTime": inject_s, **counts,
            "beforeInjection": int((~after).sum()), "rootCauseService": root_service,
            "minutesAfterInject": round(float((start.max() - inject) / 60e6), 2) if len(start) else None,
            "keys": int(rows.groupby(["service", "operation"], observed=True).ngroups)}
    if gaps:
        info["gap"] = {"foundShare": float(found.mean()) if len(found) else None,
                       "negativeShare": float((gap[found] < 0).mean()) if found.any() else None}
    return rows, info


def read_round(folder: Path, cases: Sequence[str], index: pd.DataFrame, xp: Mapping, *, gaps: bool = True
               ) -> tuple[pd.DataFrame, list[dict]]:
    """Cases of one repetition pooled (row order = case order, then file order)."""
    by_case = index.set_index("case")
    frames, infos = [], []
    for case in cases:
        rows, info = read_case(folder, case, str(by_case.loc[case, "root_cause_service"]), xp, gaps=gaps)
        if info["injectTime"] != int(by_case.loc[case, "inject_time"]):
            raise ValueError(f"rcaeval_re2_inject_time_mismatch:{case}")
        frames.append(rows)
        infos.append(info)
    if not frames:
        return pd.DataFrame(columns=["service", "operation", "elapsed_ms", "error", "gap", "found", "cls"]), infos
    pooled = pd.concat([f.astype({"service": "object", "operation": "object"}) for f in frames], ignore_index=True)
    return pooled.astype({"service": "category", "operation": "category"}), infos


# ---------------------------------------------------------------- inputs

def fit_centering(rows: pd.DataFrame) -> dict:
    """Training-only medians: per service (elapsed, error) and per key (elapsed) — input A / B centering."""
    service = rows["service"].astype("object")
    operation = rows["operation"].astype("object")
    return {"serviceElapsed": rows["elapsed_ms"].groupby(service).median().to_dict(),
            "serviceError": rows["error"].groupby(service).median().to_dict(),
            "keyElapsed": {k: float(v) for k, v in rows["elapsed_ms"].groupby([service, operation]).median().items()}}


def features(rows: pd.DataFrame, state: Mapping) -> tuple[np.ndarray, np.ndarray, int]:
    """(matrix in FEATURES order, complete mask, key fallbacks). Unseen service -> missing -> row dropped (as the server
    skips incomplete rows); unseen key -> its service median."""
    service = rows["service"].astype("object")
    keys = list(zip(service, rows["operation"].astype("object")))
    service_elapsed = service.map(state["serviceElapsed"]).astype("float64").to_numpy()
    service_error = service.map(state["serviceError"]).astype("float64").to_numpy()
    key_ref = np.array([state["keyElapsed"].get(k, np.nan) for k in keys], dtype="float64")
    fallback = np.isnan(key_ref) & ~np.isnan(service_elapsed)
    key_ref = np.where(np.isnan(key_ref), service_elapsed, key_ref)
    elapsed = rows["elapsed_ms"].to_numpy(dtype="float64")
    found = rows["found"].to_numpy(dtype=bool)
    matrix = np.column_stack([elapsed - service_elapsed, rows["error"].to_numpy(dtype="float64") - service_error,
                              elapsed - key_ref, np.where(found, rows["gap"].to_numpy(dtype="float64"), 0.0),
                              (~found).astype("float64")])
    complete = np.isfinite(matrix).all(axis=1)
    return matrix, complete, int(fallback.sum())


def pick(mask: np.ndarray, cap: int | None, rng: np.random.Generator) -> np.ndarray:
    """Row numbers of a seeded uniform sample of at most `cap` rows among `mask` (positions mapped back to rows)."""
    rows = np.flatnonzero(mask)
    if cap is not None and len(rows) > cap:
        rows = rows[np.sort(rng.choice(len(rows), size=int(cap), replace=False))]
    return rows


def _rng(seed: int, fault: str, segment: str, part: str) -> np.random.Generator:
    return np.random.default_rng([int(seed), zlib.crc32(fault.encode()), SEGMENTS.index(segment), zlib.crc32(part.encode())])


def _segment(rows: pd.DataFrame, picked: np.ndarray, state: Mapping, fault: str, segment: str, *, blind: bool = False
             ) -> tuple[common.Segment, dict]:
    part = rows.iloc[picked]
    matrix, complete, fallback = features(part, state)
    picked, part, matrix = picked[complete], part[complete], matrix[complete]
    cls = part["cls"].to_numpy()
    label = (cls == ANOMALY).astype(np.int8)
    excluded = np.zeros(len(part), dtype=bool) if blind else np.isin(cls, [INDIRECT, CROSSING])
    n = len(part)
    table = pd.DataFrame({"adapter": part["service"].astype("object").to_numpy(),
                          "process": part["operation"].astype("object").to_numpy(),
                          "tick": np.full(n, -1, dtype=np.int64), "uid": UID_BASE[segment] + picked.astype(np.int64),
                          "label": label, "excluded": excluded,
                          "category": np.where(label == 1, fault, "normal").astype(object)})
    meta = table[["adapter", "process", "tick", "uid"]].assign(end_bin=-1, elapsed_raw=part["elapsed_ms"].to_numpy(),
                                                               status="S")
    info = {"units": int(n), "droppedIncomplete": int((~complete).sum()), "keyFallbackRows": fallback,
            "classes": {CLASS_NAMES[k]: int((cls == k).sum()) for k in CLASS_NAMES}}
    return common.Segment({"row": matrix}, table, meta), info


def identity(folder: Path, cases: Sequence[str], xp: Mapping) -> dict:
    """Cheap data identity: index file size + every used case file name and size (resume refuses other data)."""
    index = Path(folder) / settings(xp)["indexFile"]
    parts = [f"{index.name}:{index.stat().st_size}"]
    for case in sorted(cases):
        parts += [f"{case}/{p.name}:{p.stat().st_size}" for p in case_files(folder, case, xp).values()]
    return {"files": len(parts), "sha256": hashlib.sha256("|".join(parts).encode()).hexdigest()}


def build_set(folder: Path, fault: str, xp: Mapping, train_scope: str = common.MAIN_SCOPE, *,
              cases: Mapping[str, Sequence[str]] | None = None, index: pd.DataFrame | None = None,
              plan_info: Mapping | None = None) -> common.ExternalSet:
    """Row units of one fault kind. `cases` = {segment: [case]} (default: `plan_cases`). Centering medians come from
    the training repetition rows the scope fits (normal_only: normal rows; unlabeled_all: every row). Samples:
    normal_only train / tune = normal rows; unlabeled_all train / tune = every row, labels not read (tune: nothing
    excluded, the threshold sees every tuning unit); eval (both scopes) = normal rows + in-scope rows, excluded rows
    left out and counted."""
    if train_scope not in common.TRAIN_SCOPES:
        raise ValueError(f"unknown_train_scope:{train_scope}")
    rule = settings(xp)
    index = load_index(folder, xp) if index is None else index
    if cases is None:
        plan = plan_cases(index, xp, [fault])
        cases, plan_info = plan["assign"][fault], {"dropped": plan["dropped"]}
    caps, seed = rule["sample"], int(rule["sample"]["seed"])
    rounds, case_info = {}, {}
    for segment in SEGMENTS:
        rounds[segment], case_info[segment] = read_round(folder, cases[segment], index, xp)
    train = rounds["train"]
    blind = train_scope == "unlabeled_all"
    fit_rows = train if blind else train[train["cls"].to_numpy() == NORMAL]
    state = fit_centering(fit_rows)
    picks = {}
    if blind:
        picks["train"] = pick(np.ones(len(train), bool), caps["trainRows"], _rng(seed, fault, "train", train_scope))
        picks["tune"] = pick(np.ones(len(rounds["tune"]), bool), caps["tuneRows"], _rng(seed, fault, "tune", train_scope))
    else:
        picks["train"] = pick(train["cls"].to_numpy() == NORMAL, caps["trainRows"], _rng(seed, fault, "train", train_scope))
        picks["tune"] = pick(rounds["tune"]["cls"].to_numpy() == NORMAL, caps["tuneRows"],
                             _rng(seed, fault, "tune", train_scope))
    eval_cls = rounds["eval"]["cls"].to_numpy()
    picks["eval"] = np.union1d(pick(eval_cls == NORMAL, caps["evalNormalRows"], _rng(seed, fault, "eval", "normal")),
                               pick(eval_cls == ANOMALY, caps["evalAnomalyRows"], _rng(seed, fault, "eval", "anomaly")))
    segments, sample_info = {}, {}
    for segment in SEGMENTS:
        segments[segment], sample_info[segment] = _segment(rounds[segment], picks[segment], state, fault, segment,
                                                           blind=blind and segment == "tune")
    used = [c for s in SEGMENTS for c in cases[s]]
    info = {"fault": fault, "split": {s: list(cases[s]) for s in SEGMENTS}, "splitRule": dict(rule["split"]),
            "trainScope": train_scope, "trainRowsFit": int(len(fit_rows)),
            "rows": {s: int(len(rounds[s])) for s in SEGMENTS}, "cases": case_info, "sample": sample_info,
            "caps": dict(caps), "keys": len(state["keyElapsed"]), "features": list(FEATURES),
            "leftOutColumns": rule["leftOutColumns"], "droppedCases": list((plan_info or {}).get("dropped", []))}
    return common.ExternalSet(DATASET, fault, "row", segments["train"], segments["tune"], segments["eval"],
                              {s: None for s in SEGMENTS}, 0, {}, identity(folder, used, xp), info,
                              train_scope=train_scope)


def groups(folder: Path, xp: Mapping, wanted: Sequence[str] | None = None) -> tuple[list[str], dict, pd.DataFrame]:
    """(fault kinds with a case in every segment, plan, index). Missing case files stop the run (FileNotFoundError)."""
    index = load_index(folder, xp)
    plan = plan_cases(index, xp, wanted)
    missing = missing_files(folder, plan, xp)
    if missing:
        raise FileNotFoundError(f"rcaeval_re2_files_missing:{len(missing)}:{','.join(missing[:5])}")
    ready = [f for f in plan["faults"] if all(plan["assign"][f][s] for s in SEGMENTS)]
    return ready, plan, index


# ---------------------------------------------------------------- RQ3

def rq3_sample(folder: Path, xp: Mapping, faults: Sequence[str] | None = None) -> dict:
    """RQ3 delay sample (feature_mismatch, reference source): evaluation-repetition elapsed of in-scope spans and of
    normal spans, each divided by its key's median over the TRAINING repetition's normal spans of the same fault kind
    (fault kinds pooled after that; keys without a positive training median left out and counted)."""
    ready, plan, index = groups(folder, xp, faults)
    anomaly, normal, dropped = [], [], 0
    for fault in ready:
        cases = plan["assign"][fault]
        train, _ = read_round(folder, cases["train"], index, xp, gaps=False)
        test, _ = read_round(folder, cases["eval"], index, xp, gaps=False)
        base = fit_centering(train[train["cls"].to_numpy() == NORMAL])["keyElapsed"]
        keys = list(zip(test["service"].astype("object"), test["operation"].astype("object")))
        ref = np.array([base.get(k, np.nan) for k in keys], dtype="float64")
        usable = np.isfinite(ref) & (ref > 0)
        dropped += int((~usable).sum())
        ratio = test["elapsed_ms"].to_numpy(dtype="float64") / np.where(usable, ref, 1.0)
        cls = test["cls"].to_numpy()
        anomaly.append(ratio[usable & (cls == ANOMALY)])
        normal.append(ratio[usable & (cls == NORMAL)])
    join = lambda parts: np.concatenate(parts) if parts else np.zeros(0)
    return {"feature_mismatch": {"anomaly": join(anomaly), "normal": join(normal),
                                 "info": {"source": DATASET, "role": "reference",
                                          "statistic": "span elapsed / key median of the training repetition's normal spans",
                                          "faults": ready, "rowsDroppedNoKeyMedian": dropped,
                                          "droppedCases": plan["dropped"]}}}


# ---------------------------------------------------------------- download

def _api(base: str, repo: str, revision: str, kind: str) -> str:
    return f"{base}/api/datasets/{repo}/{kind}/{urllib.parse.quote(revision, safe='')}"


def list_files(fetch: Mapping, revision: str, opener: Callable = urllib.request.urlopen) -> tuple[list[dict], str | None]:
    """Every file entry of the dataset at `revision` (paged tree API) and the resolved commit id."""
    base, repo = fetch["endpoint"], fetch["repo"]
    with opener(f"{base}/api/datasets/{repo}/revision/{urllib.parse.quote(revision, safe='')}", timeout=60) as response:
        commit = json.load(response).get("sha")
    url, items = _api(base, repo, commit or revision, "tree") + "?recursive=true", []
    while url:
        with opener(url, timeout=60) as response:
            items += json.load(response)
            link = response.headers.get("Link") if hasattr(response, "headers") else None
        url = None
        if link and 'rel="next"' in link:
            url = link.split(";")[0].strip("<> ")
    return [i for i in items if i.get("type") == "file"], commit


def select_files(items: Sequence[Mapping], xp: Mapping) -> list[dict]:
    """The index (+ card) and, for every case of the configured prefix, the traces and inject-time files only."""
    rule = settings(xp)
    names = {rule["tracesFile"], rule["injectFile"]}
    out = []
    for item in items:
        path = PurePosixPath(item["path"])
        if path.is_absolute() or ".." in path.parts:
            raise ValueError(f"rcaeval_re2_bad_path:{item['path']}")
        top = str(path) in rule["fetch"]["topFiles"]
        case = len(path.parts) == 2 and path.parts[0].startswith(rule["casePrefix"]) and path.name in names
        if top or case:
            lfs = item.get("lfs") or {}
            out.append({"path": str(path), "size": int(lfs.get("size", item.get("size", 0))),
                        "sha256": lfs.get("oid"), "gitOid": None if lfs else item.get("oid")})
    return sorted(out, key=lambda f: f["path"])


def _digest(path: Path) -> tuple[str, str]:
    """(sha256, git blob sha1) of a file."""
    sha, blob = hashlib.sha256(), hashlib.sha1(f"blob {path.stat().st_size}\0".encode())
    with open(path, "rb") as handle:
        while chunk := handle.read(1 << 20):
            sha.update(chunk)
            blob.update(chunk)
    return sha.hexdigest(), blob.hexdigest()


def _matches(path: Path, entry: Mapping) -> bool:
    if not path.exists() or path.stat().st_size != entry["size"]:
        return False
    sha, blob = _digest(path)
    return sha == entry["sha256"] if entry["sha256"] else blob == entry["gitOid"]


def fetch(out: Path, xp: Mapping, *, revision: str | None = None, max_bytes: int | None = None, list_only: bool = False,
          opener: Callable = urllib.request.urlopen, log=print) -> dict:
    """Download the selected public files into `out` (standard library only; no login, no token, no extra header).
    The total size is printed first and the download stops before writing anything when it exceeds `max_bytes`.
    Every file is checked against the listed sha256 (LFS) or git blob id; files already there and matching are skipped."""
    rule = settings(xp)["fetch"]
    revision = revision or rule["revision"]
    max_bytes = int(max_bytes if max_bytes is not None else rule["maxBytes"])
    items, commit = list_files(rule, revision, opener)
    files = select_files(items, xp)
    total = sum(f["size"] for f in files)
    cases = len({f["path"].split("/")[0] for f in files if "/" in f["path"]})
    summary = {"revision": revision, "commit": commit, "files": len(files), "cases": cases, "bytes": total,
               "maxBytes": max_bytes}
    log(json.dumps(summary))
    if total > max_bytes:
        raise SystemExit(f"rcaeval_re2_too_big: {total} bytes > {max_bytes}")
    if list_only:
        return {**summary, "status": "listed"}
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    done = skipped = 0
    for entry in files:
        target = out.joinpath(*PurePosixPath(entry["path"]).parts)
        if out.resolve() not in target.resolve().parents:
            raise ValueError(f"rcaeval_re2_bad_path:{entry['path']}")
        if _matches(target, entry):
            skipped += 1
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(target.name + ".part")
        url = f"{rule['endpoint']}/datasets/{rule['repo']}/resolve/{commit or revision}/{urllib.parse.quote(entry['path'])}"
        with opener(url, timeout=300) as response, open(partial, "wb") as handle:
            while chunk := response.read(1 << 20):
                handle.write(chunk)
        if not _matches(partial, entry):
            partial.unlink()
            raise ValueError(f"rcaeval_re2_checksum_mismatch:{entry['path']}")
        partial.replace(target)
        done += 1
    manifest = {**summary, "downloaded": done, "skipped": skipped,
                "fileList": [{k: f[k] for k in ("path", "size", "sha256", "gitOid")} for f in files]}
    (out / "_fetch_manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    log(json.dumps({"downloaded": done, "skipped": skipped}))
    return {**summary, "status": "ok", "downloaded": done, "skipped": skipped}


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="step", required=True)
    get = sub.add_parser("fetch", help="download the Online Boutique traces + inject times + index (public, no login)")
    get.add_argument("--out", type=Path, required=True)
    get.add_argument("--revision", help="dataset revision (default: settings fetch.revision)")
    get.add_argument("--max-bytes", type=int, help="stop when the total is larger (default: settings fetch.maxBytes)")
    get.add_argument("--list-only", action="store_true", help="print the file count and total size, download nothing")
    show = sub.add_parser("plan", help="print the split by repetition and the left-out cases of a downloaded folder")
    show.add_argument("--folder", type=Path, required=True)
    args = parser.parse_args(argv)
    xp = common.load_external_protocol()
    if args.step == "fetch":
        fetch(args.out, xp, revision=args.revision, max_bytes=args.max_bytes, list_only=args.list_only)
        return
    ready, plan, _ = groups(args.folder, xp)
    print(json.dumps({"faults": ready, "cases": {f: {s: len(v) for s, v in p.items()} for f, p in plan["assign"].items()},
                      "dropped": plan["dropped"]}, indent=1))


if __name__ == "__main__":
    sys.exit(main())
