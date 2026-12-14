"""Stage 2 runner: run `run_eval` / `budget_compare` on rows with the time-of-day variation (`variation`) and with the
time-of-day robust z (`hour_rule`) registered. protocol.json and the default modules are not changed: the variation
is laid on `data.read_process`'s output inside this process only, and written next to the results.

    python -m research.evaluation.model_selection.variation_run --count-ratio 3 --elapsed-ratio 1.5 \
        --record <folder> run_eval <run_eval arguments...>
    python -m research.evaluation.model_selection.variation_run --count-ratio 1 --elapsed-ratio 1 \
        --record <folder> budget_compare <budget_compare arguments...>

count-ratio = elapsed-ratio = 1 is strength 0 (rows unchanged).
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path
from typing import Sequence

import numpy as np

from . import data, fixed_rules, hour_rule, models, variation  # noqa: F401  (hour_rule registers robust_z_hour)


def install(count_ratio: float, elapsed_ratio: float, seed: int, record: Path | None) -> None:
    original_read = data.read_process
    original_mark = fixed_rules.mark_transaction_failed

    def read_process(path, *, days=None):
        frame = original_read(path, days=days)
        out, counts = variation.apply(frame, count_ratio, elapsed_ratio, seed)
        if record is not None:
            record.mkdir(parents=True, exist_ok=True)
            with open(record / "variation_counts.jsonl", "a", encoding="utf-8") as handle:
                handle.write(json.dumps({"days": len(set(frame["day"].dropna())), **counts}) + "\n")
        return out

    def mark_transaction_failed(frame, failed):
        out = original_mark(frame, failed)
        if failed and "transactionId" in out:  # copies `<id>#v<j>` are failed when their original is
            out["tx_failed"] = variation.original_transaction(out["transactionId"]).isin(failed).to_numpy()
        return out

    data.read_process = read_process
    fixed_rules.mark_transaction_failed = mark_transaction_failed

    # validity's server relation rules look a transaction's interface up by its ID: copies `<id>#v<j>` get their
    # original's interface (else a copied transaction has no interface and the protocol path rule never judges it)
    from . import protocol_effect

    original_interfaces = protocol_effect.read_interfaces
    copies_max = int(np.ceil(variation.count_multiplier(np.arange(1440), count_ratio).max())) - 1 if count_ratio != 1 else 0

    def read_interfaces(path, days):
        found = original_interfaces(path, days)
        extra = {f"{tx}{variation.SUFFIX}{j}": iface for tx, iface in found.items() for j in range(1, copies_max + 1)}
        return {**found, **extra}

    protocol_effect.read_interfaces = read_interfaces


def main(argv: Sequence[str] | None = None) -> None:
    argv = list(sys.argv[1:] if argv is None else argv)
    tools = [i for i, a in enumerate(argv) if a in ("run_eval", "budget_compare")]
    if not tools:
        raise SystemExit("usage: variation_run <options> run_eval|budget_compare <tool arguments>")
    own, tool, rest = argv[:tools[0]], argv[tools[0]], argv[tools[0] + 1:]
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--count-ratio", type=float, required=True)
    parser.add_argument("--elapsed-ratio", type=float, required=True)
    parser.add_argument("--variation-seed", type=int, default=7)
    parser.add_argument("--record", type=Path)
    parser.add_argument("--cascade", action="store_true", help="add the stage 2 cascade cell (`cascade.install`)")
    parser.add_argument("--fix-setting", action="append", default=[], metavar="MODEL=INDEX",
                        help="keep only one setting of a model (index into its settings), fixed before the run")
    args = parser.parse_args(own)
    install(args.count_ratio, args.elapsed_ratio, args.variation_seed, args.record)
    if args.cascade:
        from . import cascade

        cascade.install()
    for item in args.fix_setting:
        name, index = item.split("=")
        adapter = models.REGISTRY[name]
        models.REGISTRY[name] = dataclasses.replace(adapter, settings=(adapter.settings[int(index)],))
    if tool == "run_eval":
        from . import run_eval

        run_eval.main(rest)
    else:
        from . import budget_compare

        budget_compare.main(rest)


if __name__ == "__main__":
    main(sys.argv[1:])
