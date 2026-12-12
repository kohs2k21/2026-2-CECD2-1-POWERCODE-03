"""ADBench realistic synthetic anomalies, anomaly part only (normal stays the real rows).

Source: ADBench (Minqi824/ADBench) commit f7fed68dea6901fe9a81ed51b251b1d2456790cd,
`adbench/datasets/data_generator.py`, `DataGenerator.generate_realistic_synthetic` (upstream file SHA256
bd02aa9bb09d0a9302550c865e8c3e6182ed3b2491dcd0cad686e12a98ce3439). The generation steps below are transcribed from
that method without changing the sampling sequence; only the return value differs (anomalies are returned, the synthetic
normal draw is made — it fixes the random sequence and the global bounds — and then discarded). Same pin as the server
port `server/worker/trainer/synthetic_adbench.py`, which covers local/cluster/global; dependency is added here.

ADBench licence (BSD 2-Clause), retained notice:
    Copyright (c) 2022, Mickey (Minqi). All rights reserved.
    Redistribution and use in source and binary forms, with or without modification, are permitted provided that the
    following conditions are met: 1. Redistributions of source code must retain the above copyright notice, this list
    of conditions and the following disclaimer. 2. Redistributions in binary form must reproduce the above copyright
    notice, this list of conditions and the following disclaimer in the documentation and/or other materials provided
    with the distribution. THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY EXPRESS OR
    IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A
    PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT,
    INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
    SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
    THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY
    WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

Dependency mode needs `copulas` (VineCopula, GaussianKDE): run it in the generation-only environment (pandas 2) —
with pandas 3 the copula fit failed in this project ('assignment destination is read-only').
Upstream defaults used by ADBench's generator(): alpha = 5, percentage = 0.1.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Sequence

import numpy as np
from sklearn.mixture import GaussianMixture

COMMIT = "f7fed68dea6901fe9a81ed51b251b1d2456790cd"
SOURCE_SHA256 = "bd02aa9bb09d0a9302550c865e8c3e6182ed3b2491dcd0cad686e12a98ce3439"
MODES = ("local", "global", "cluster", "dependency")
ALPHA = 5
PERCENTAGE = 0.1


def _upstream(X, y, mode, alpha, percentage, seed):
    """Transcription of `generate_realistic_synthetic` (self.seed -> seed). Returns (X, y) like upstream."""
    if mode not in MODES:
        raise NotImplementedError
    pts_n = len(np.where(y == 0)[0])
    pts_a = len(np.where(y == 1)[0])
    X = X[y == 0]
    y = y[y == 0]
    if mode in ("local", "cluster", "global"):
        metric_list = []
        n_components_list = list(np.arange(1, 10))
        for n_components in n_components_list:
            gm = GaussianMixture(n_components=n_components, random_state=seed).fit(X)
            metric_list.append(gm.bic(X))
        best_n_components = n_components_list[np.argmin(metric_list)]
        gm = GaussianMixture(n_components=best_n_components, random_state=seed).fit(X)
        X_synthetic_normal = gm.sample(pts_n)[0]
    elif mode == "dependency":
        import pandas as pd
        from copulas.multivariate import VineCopula

        if X.shape[1] > 50:
            idx = np.random.choice(np.arange(X.shape[1]), 50, replace=False)
            X = X[:, idx]
        copula = VineCopula("center")
        copula.fit(pd.DataFrame(X))
        X_synthetic_normal = copula.sample(pts_n).values
    if mode == "local":
        gm.covariances_ = alpha * gm.covariances_
        X_synthetic_anomalies = gm.sample(pts_a)[0]
    elif mode == "cluster":
        gm.means_ = alpha * gm.means_
        X_synthetic_anomalies = gm.sample(pts_a)[0]
    elif mode == "dependency":
        from copulas.univariate import GaussianKDE

        X_synthetic_anomalies = np.zeros((pts_a, X.shape[1]))
        for i in range(X.shape[1]):
            kde = GaussianKDE()
            kde.fit(X[:, i])
            X_synthetic_anomalies[:, i] = kde.sample(pts_a)
    elif mode == "global":
        X_synthetic_anomalies = []
        for i in range(X_synthetic_normal.shape[1]):
            low = np.min(X_synthetic_normal[:, i]) * (1 + percentage)
            high = np.max(X_synthetic_normal[:, i]) * (1 + percentage)
            X_synthetic_anomalies.append(np.random.uniform(low=low, high=high, size=pts_a))
        X_synthetic_anomalies = np.array(X_synthetic_anomalies).T
    X = np.concatenate((X_synthetic_normal, X_synthetic_anomalies), axis=0)
    y = np.append(np.repeat(0, X_synthetic_normal.shape[0]), np.repeat(1, X_synthetic_anomalies.shape[0]))
    return X, y


VARIANTS = ("moving_only", "fixed_value")
MIN_MOVING_SHARE = 0.01


def moving_columns(matrix, *, min_share: float = MIN_MOVING_SHARE, tolerance: float = 1e-12) -> dict:
    """Which columns really move in normal data (design 3.2/3.5: inject only there).

    A column moves when at least `min_share` of the rows differ from its median. 0/1 indicator columns (e.g.
    `no_predecessor`) are never injected: ADBench draws continuous values and a value like 0.37 would be a trace of the
    injection rather than a fault. Returns {'moving': [...], 'share': [...], 'indicator': [...]}."""
    array = np.asarray(matrix, dtype=np.float64)
    if array.ndim != 2 or not len(array):
        raise ValueError("invalid_reference_matrix")
    median = np.median(array, axis=0)
    share = (np.abs(array - median) > tolerance).mean(axis=0)
    indicator = [bool(np.isin(np.unique(array[:, i]), (0.0, 1.0)).all()) for i in range(array.shape[1])]
    moving = [i for i in range(array.shape[1]) if share[i] >= min_share and not indicator[i]]
    return {"moving": moving, "share": [float(v) for v in share], "indicator": indicator, "minShare": min_share}


def generate_anomalies(reference, count: int, *, mode: str, seed: int, alpha: float = ALPHA,
                       percentage: float = PERCENTAGE, fit_rows: int | None = None,
                       columns: Sequence[int] | None = None) -> dict:
    """Fit on `reference` (normal rows of the period the anomalies are for) and return `count` anomaly rows.

    - `columns` (variant `moving_only`): only these columns are fitted and generated; every other column of an anomaly
      row is the reference value of row 0 — callers that place anomalies on real rows overwrite only `injectedColumns`
      and keep the row's own values elsewhere. Without `columns` (variant `fixed_value`, the earlier behaviour) every
      non-constant column is generated, including nearly fixed ones that make any model look good
    - Constant columns are left out of the fit and filled with the reference value (same as the server port), because
      GMM/copula on a zero-variance column is degenerate
    - `fit_rows`: optional uniform subsample of the reference (seeded) to bound GMM/copula cost; reported in the result
    - Global numpy RNG is seeded with `seed` and restored afterwards (upstream draws uniform/choice from it)
    """
    if mode not in MODES:
        raise ValueError(f"unsupported_mode:{mode}")
    matrix = np.asarray(reference, dtype=np.float64)
    if matrix.ndim != 2 or not np.isfinite(matrix).all() or len(matrix) < 9:
        raise ValueError("invalid_reference_matrix")
    if fit_rows is not None and len(matrix) > fit_rows:
        chosen = np.sort(np.random.default_rng(seed).choice(len(matrix), size=fit_rows, replace=False))
        matrix = matrix[chosen]
    variable = np.ptp(matrix, axis=0) > 1e-12
    variant = "fixed_value"
    if columns is not None:
        wanted = np.zeros(matrix.shape[1], dtype=bool)
        wanted[list(columns)] = True
        variable &= wanted
        variant = "moving_only"
    if not variable.any():
        raise ValueError("all_columns_constant")
    state = np.random.get_state()
    try:
        np.random.seed(seed)
        reference_part = np.ascontiguousarray(matrix[:, variable])
        X = np.concatenate([reference_part, np.zeros((count, reference_part.shape[1]))])
        y = np.append(np.zeros(len(reference_part), dtype=int), np.ones(count, dtype=int))
        values, labels = _upstream(X, y, mode, alpha, percentage, seed)
    finally:
        np.random.set_state(state)
    anomalies = np.tile(matrix[0], (count, 1))
    anomalies[:, variable] = values[labels == 1]
    return {"anomalies": anomalies, "mode": mode, "seed": seed, "alpha": alpha, "percentage": percentage,
            "fitRows": int(len(matrix)), "variableColumns": np.flatnonzero(variable).tolist(),
            "injectedColumns": np.flatnonzero(variable).tolist(), "variant": variant,
            "constantColumns": np.flatnonzero(~variable).tolist(), "sourceCommit": COMMIT, "sourceSha256": SOURCE_SHA256,
            "truthMeaning": "generator distribution membership, not an ESB fault"}


def main() -> None:
    """File interface for the generation-only environment: reference .npy -> anomalies .npy + meta .json."""
    parser = argparse.ArgumentParser(description="ADBench anomalies (anomaly part only)")
    parser.add_argument("--reference", type=Path, required=True, help=".npy float matrix of normal rows")
    parser.add_argument("--count", type=int, required=True)
    parser.add_argument("--mode", choices=MODES, required=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--fit-rows", type=int)
    parser.add_argument("--columns", help="comma-separated column indexes to inject (variant moving_only)")
    parser.add_argument("--output", type=Path, required=True, help="output prefix (writes .npy and .json)")
    args = parser.parse_args()
    columns = [int(v) for v in args.columns.split(",")] if args.columns else None
    result = generate_anomalies(np.load(args.reference), args.count, mode=args.mode, seed=args.seed, fit_rows=args.fit_rows,
                                columns=columns)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    np.save(args.output.with_suffix(".npy"), result.pop("anomalies"))
    args.output.with_suffix(".json").write_text(json.dumps(result, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
