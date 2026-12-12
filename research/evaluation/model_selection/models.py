"""Candidate models and reference baselines behind one fit/score interface. One model = one `register(...)` line at
the bottom of this file, so candidates can be added or dropped without touching the harness.

Contract for every entry (row frame and window frame alike):
- `fit(train: Inputs, setting, seed, threads) -> model`: `train.X` = normal units of the TRAINING segment only
  (row input A/B matrix, the 6 window z features, or (n, W, 4) sequences — `input` says which); `train.meta` = the
  unit table (adapter, process, raw values) for baselines that need it; `train.extra` = fitted training references
- `score(model, units: Inputs) -> 1-D float array`: larger = more anomalous; must be finite; the score of a unit may
  depend only on that unit (no batch effects), because the harness scores injected units apart from clean ones
- thresholds are NOT chosen here: the harness picks them from tuning-segment scores (`evaluate`, `metrics`)
- `settings`: the setting candidates tried on tuning data (3, or 1 when the model has nothing to tune);
  `seeded`: whether the model itself takes a random seed (ECOD, LOF and the rules do not); `trainCap`: rows/windows
  drawn (seeded) from the training units, so with a cap the seed still changes what a seedless model is fitted on
- window models train on the ready training ticks of the target keys (`train_scope="target"`); `trend_iforest_allkeys`
  (sensitivity, not a candidate) trains on every key like the server
- CPU only: torch is forced to the CPU device and `threads` sets torch/sklearn thread counts. Never a GPU
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

import numpy as np
import pandas as pd

from . import _paths, baselines

_paths.ensure()


@dataclass
class Inputs:
    X: np.ndarray
    meta: pd.DataFrame | None = None
    extra: Mapping[str, Any] = field(default_factory=dict)

    def take(self, rows: np.ndarray) -> "Inputs":
        return Inputs(self.X[rows], None if self.meta is None else self.meta.iloc[rows].reset_index(drop=True), self.extra)


@dataclass(frozen=True)
class ModelAdapter:
    name: str
    frame: str  # 'row' | 'window'
    input: str  # 'row' (A/B matrix) | 'features' (6 window z) | 'sequence' ((n, W, 4) key z)
    fit: Callable[[Inputs, Mapping[str, Any], int, int], Any]
    score: Callable[[Any, Inputs], np.ndarray]
    settings: tuple[Mapping[str, Any], ...] = field(default_factory=lambda: ({},))
    seeded: bool = True
    baseline: bool = False
    train_cap: int | None = None
    library: str = ""
    note: str = ""
    train_scope: str = "target"  # window frame: 'target' = ticks of the target keys (default) | 'all_keys' = every key
    sensitivity: bool = False  # a sensitivity configuration: never a candidate for best model / recommendation


REGISTRY: dict[str, ModelAdapter] = {}


def register(adapter: ModelAdapter) -> None:
    if adapter.frame not in ("row", "window"):
        raise ValueError("invalid_frame")
    if adapter.input not in ("row", "features", "sequence"):
        raise ValueError("invalid_input")
    if adapter.name in REGISTRY:
        raise ValueError(f"duplicate_model:{adapter.name}")
    if not adapter.settings:
        raise ValueError("settings_required")
    REGISTRY[adapter.name] = adapter


def checked_scores(adapter: ModelAdapter, model: Any, units: Inputs | np.ndarray) -> np.ndarray:
    units = units if isinstance(units, Inputs) else Inputs(np.asarray(units))
    scores = np.asarray(adapter.score(model, units), dtype="float64")
    if scores.shape != (len(units.X),) or not np.isfinite(scores).all():
        raise ValueError(f"invalid_scores:{adapter.name}")
    return scores


def for_frame(frame: str, *, baselines_too: bool = True) -> list[ModelAdapter]:
    return [a for a in REGISTRY.values() if a.frame == frame and (baselines_too or not a.baseline)]


def setting_id(setting: Mapping[str, Any]) -> str:
    if not setting:
        return "default"
    parts = []
    for key in sorted(setting):
        value = setting[key]
        text = "x".join(str(v) for v in value) if isinstance(value, (list, tuple)) else str(value)
        parts.append(f"{key}={text}")
    return ",".join(parts)


def _threads(threads: int) -> None:
    import torch

    torch.set_num_threads(max(1, int(threads)))


def _flat(X: np.ndarray) -> np.ndarray:
    return np.asarray(X, dtype=np.float64).reshape(len(X), -1)


# ---------- Isolation Forest (production settings) ----------

def _forest(values: np.ndarray, settings: Mapping[str, Any], threads: int):
    from sklearn.ensemble import IsolationForest

    # same constructor arguments as server `model_adapters.train_iforest` / `trend_model.train_trend_iforest`
    # (n_jobs does not change the trees: per-tree seeds are drawn before the parallel fit)
    return IsolationForest(n_estimators=settings["n_estimators"], max_samples=min(settings["max_samples"], len(values)),
                           contamination=settings["contamination"], max_features=1.0, bootstrap=False,
                           random_state=settings["random_state"], n_jobs=max(1, int(threads))).fit(values)


def fit_iforest(train: Inputs, setting: Mapping[str, Any], seed: int, threads: int = 1):
    """Row IF = server `ml:iforest`: RobustScaler on the training rows, then IF with registry defaults (128 trees,
    512 samples, contamination auto) and the requested setting/seed. Score = -score_samples (server sign)."""
    from methods.registry import iforest_parameters
    from sklearn.preprocessing import RobustScaler

    settings = iforest_parameters({**setting, "random_state": int(seed)})
    values = _flat(train.X)
    scaler = RobustScaler().fit(values)
    return {"scaler": scaler, "forest": _forest(scaler.transform(values), settings, threads), "parameters": settings}


def score_iforest(model, units: Inputs) -> np.ndarray:
    return -model["forest"].score_samples(model["scaler"].transform(_flat(units.X)))


def fit_trend_iforest(train: Inputs, setting: Mapping[str, Any], seed: int, threads: int = 1):
    """Window IF = server `ml:trend-iforest`: IF on the 6 key-z window features as they are (no scaler), registry
    defaults. The z vectors themselves come from the server functions (`windows.segment_ticks`)."""
    from methods.registry import trend_iforest_parameters

    settings = trend_iforest_parameters({**setting, "random_state": int(seed)})
    return {"forest": _forest(_flat(train.X), settings, threads), "parameters": settings}


def score_trend_iforest(model, units: Inputs) -> np.ndarray:
    return -model["forest"].score_samples(_flat(units.X))


# ---------- AutoEncoder (PyOD) ----------

def fit_autoencoder(train: Inputs, setting: Mapping[str, Any], seed: int, threads: int = 1):
    """PyOD `AutoEncoder` (torch, CPU). RobustScaler first (same input scaling as the other row models); PyOD's own
    standardisation is off because nearly fixed columns would divide by a zero std. contamination is unused (the
    harness sets thresholds)."""
    from pyod.models.auto_encoder import AutoEncoder
    from sklearn.preprocessing import RobustScaler

    _threads(threads)
    values = _flat(train.X)
    scaler = RobustScaler().fit(values)
    detector = AutoEncoder(preprocessing=False, epoch_num=int(setting.get("epoch_num", 10)),
                           batch_size=int(setting.get("batch_size", 256)),
                           hidden_neuron_list=list(setting.get("hidden_neuron_list", (64, 32))),
                           random_state=int(seed), device="cpu", verbose=0)
    detector.fit(scaler.transform(values))
    return {"scaler": scaler, "detector": detector}


def score_autoencoder(model, units: Inputs) -> np.ndarray:
    return model["detector"].decision_function(model["scaler"].transform(_flat(units.X)))


# ---------- ECOD (train-only empirical CDF) ----------

@dataclass
class FittedECOD:
    """ECOD scores (Li et al. 2022; PyOD `ECOD` formula: max of left tail, right tail and skew-chosen tail
    -log ECDF, summed over columns) with the ECDF fixed to the TRAINING data. PyOD's `decision_function` recomputes the
    ECDF over train + the scored batch, so a unit's score would depend on what it is scored with; here a unit is scored
    as if it were the only new point: ECDF = (training values <= x, plus x itself) / (n + 1).
    `tests` check it equals PyOD on the training set plus one point."""
    columns: list[np.ndarray]
    skew_sign: np.ndarray

    def score(self, X: np.ndarray) -> np.ndarray:
        X = _flat(X)
        total = np.zeros(len(X))
        for index, column in enumerate(self.columns):
            n = len(column)
            left = (np.searchsorted(column, X[:, index], side="right") + 1) / (n + 1)
            right = (n - np.searchsorted(column, X[:, index], side="left") + 1) / (n + 1)
            u_left, u_right = -np.log(left), -np.log(right)
            sign = self.skew_sign[index]
            u_skew = u_left * -1 * np.sign(sign - 1) + u_right * np.sign(sign + 1)
            total += np.maximum(np.maximum(u_left, u_right), u_skew)
        return total


def fit_ecod(train: Inputs, setting: Mapping[str, Any], seed: int, threads: int = 1):
    from scipy.stats import skew

    values = _flat(train.X)
    # a constant column has an undefined skew (PyOD would give NaN scores); sign 0 there -> the column adds 0
    sign = np.nan_to_num(np.sign(skew(values, axis=0)), nan=0.0)
    return FittedECOD([np.sort(values[:, i]) for i in range(values.shape[1])], sign)


def score_ecod(model: FittedECOD, units: Inputs) -> np.ndarray:
    return model.score(units.X)


# ---------- LOF (novelty) ----------

def fit_lof(train: Inputs, setting: Mapping[str, Any], seed: int, threads: int = 1):
    """sklearn `LocalOutlierFactor(novelty=True)` on a seeded reference sample (harness `trainCap` = 8,192 rows) after
    RobustScaler. Score = -score_samples."""
    from sklearn.neighbors import LocalOutlierFactor
    from sklearn.preprocessing import RobustScaler

    values = _flat(train.X)
    scaler = RobustScaler().fit(values)
    lof = LocalOutlierFactor(n_neighbors=int(setting.get("n_neighbors", 20)), novelty=True, n_jobs=max(1, int(threads)))
    return {"scaler": scaler, "lof": lof.fit(scaler.transform(values))}


def score_lof(model, units: Inputs) -> np.ndarray:
    return -model["lof"].score_samples(model["scaler"].transform(_flat(units.X)))


# ---------- LSTM AutoEncoder (Numalogic model class, plain torch loop) ----------

def fit_lstm_ae(train: Inputs, setting: Mapping[str, Any], seed: int, threads: int = 1):
    """Numalogic 0.13.2 `LSTMAE` (encoder/decoder LSTM, huber loss, Adam) trained with a plain torch loop on CPU
    (no Lightning Trainer: it would write logs/checkpoints). Input (n, W, 4) key-z sequences. Score = mean huber
    reconstruction error over the window (Numalogic `predict_step` gives the per-element loss)."""
    import torch
    from numalogic.models.autoencoder.variants import LSTMAE

    _threads(threads)
    torch.manual_seed(int(seed))
    generator = np.random.default_rng(int(seed))
    data = torch.as_tensor(np.asarray(train.X, dtype=np.float32))
    model = LSTMAE(seq_len=data.shape[1], no_features=data.shape[2], embedding_dim=int(setting.get("embedding_dim", 16)),
                   lr=float(setting.get("lr", 1e-3)))
    optimizer = model.configure_optimizers()["optimizer"]
    batch = int(setting.get("batch_size", 256))
    model.train()
    losses = []
    for _ in range(int(setting.get("epochs", 5))):
        order = generator.permutation(len(data))
        total = 0.0
        for begin in range(0, len(order), batch):
            chunk = data[order[begin:begin + batch]]
            optimizer.zero_grad()
            loss = model.get_reconstruction_loss(chunk)
            loss.backward()
            optimizer.step()
            total += float(loss.detach()) * len(chunk)
        losses.append(total / max(1, len(data)))
    model.eval()
    return {"model": model, "trainLoss": losses}


def score_lstm_ae(model, units: Inputs) -> np.ndarray:
    import torch

    network = model["model"]
    out = []
    with torch.no_grad():
        data = torch.as_tensor(np.asarray(units.X, dtype=np.float32))
        for begin in range(0, len(data), 4096):
            chunk = data[begin:begin + 4096]
            error = network.criterion(chunk, network.reconstruction(chunk), reduction="none")
            out.append(error.mean(dim=(1, 2)).numpy())
    return np.concatenate(out) if out else np.zeros(0)


# ---------- Forecast residual (HistGradientBoosting) ----------

FORECAST_TARGETS = (0, 3)  # arrivals, elapsed_p95 channels of the (W, 4) sequence


def _lags(X: np.ndarray, lags: int) -> tuple[np.ndarray, np.ndarray]:
    sequences = np.asarray(X, dtype=np.float64)
    past = sequences[:, -1 - lags:-1, :].reshape(len(sequences), -1)
    return past, sequences[:, -1, :]


def fit_forecast(train: Inputs, setting: Mapping[str, Any], seed: int, threads: int = 1):
    """Predict the last minute's arrivals and elapsed p95 (key z) from the `lags` minutes before it; score = sum over
    the two channels of |residual| / (1.4826 MAD of training residuals, floor 0.05)."""
    from sklearn.ensemble import HistGradientBoostingRegressor

    from threadpoolctl import threadpool_limits

    lags = int(setting.get("lags", 15))
    past, now = _lags(train.X, lags)
    models, scales = [], []
    threads = max(1, int(threads))
    with threadpool_limits(limits=threads):  # HistGradientBoosting uses OpenMP: keep it to `threads` cores
        for channel in FORECAST_TARGETS:
            regressor = HistGradientBoostingRegressor(max_iter=int(setting.get("max_iter", 100)), early_stopping=False,
                                                      random_state=int(seed)).fit(past, now[:, channel])
            residual = now[:, channel] - regressor.predict(past)
            mad = float(np.median(np.abs(residual - np.median(residual))))
            models.append(regressor)
            scales.append(max(1.4826 * mad, 0.05))
    return {"lags": lags, "models": models, "scales": scales, "threads": threads}


def score_forecast(model, units: Inputs) -> np.ndarray:
    from threadpoolctl import threadpool_limits

    past, now = _lags(units.X, model["lags"])
    total = np.zeros(len(past))
    with threadpool_limits(limits=model.get("threads", 1)):  # prediction uses OpenMP too
        for channel, regressor, scale in zip(FORECAST_TARGETS, model["models"], model["scales"]):
            total += np.abs(now[:, channel] - regressor.predict(past)) / scale
    return total


# ---------- reference baselines (not candidates) ----------

def fit_row_rule(train: Inputs, setting, seed, threads=1):
    return baselines.RowRule.fit(train.meta["adapter"], train.meta["elapsed_raw"])


def score_row_rule(model, units: Inputs) -> np.ndarray:
    return model.score(units.meta["adapter"], units.meta["elapsed_raw"])


def fit_window_rule(train: Inputs, setting, seed, threads=1):
    return baselines.WindowRules.fit(train.meta.assign(not_ready=None), train.extra["referenceTable"])


def score_window_rule(model, units: Inputs) -> np.ndarray:
    return model.scores(units.meta)["rule_any"].to_numpy()


def fit_robust_z(train: Inputs, setting, seed, threads=1):
    return None


def score_robust_z(model, units: Inputs) -> np.ndarray:
    return np.nan_to_num(np.abs(_flat(units.X)).max(axis=1), nan=0.0)


def fit_random(train: Inputs, setting, seed, threads=1):
    return {"seed": int(seed)}


def score_random(model, units: Inputs) -> np.ndarray:
    """Random-alert baseline. The draw is tied to the unit key (adapter, process, tick, uid), so a unit gets the same
    score whether it is scored with the clean segment or in an injected batch."""
    meta = units.meta
    keys = (meta["adapter"].astype(str) + "|" + meta["process"].astype(str) + "|" + meta["tick"].astype(str)
            + "|" + (meta["uid"].astype(str) if "uid" in meta else ""))
    hashed = pd.util.hash_pandas_object(keys, index=False, hash_key=f"{model['seed']:016d}"[-16:]).to_numpy()
    return (hashed >> np.uint64(11)).astype(np.float64) / float(2 ** 53)


IF_SETTINGS = ({"n_estimators": 128, "max_samples": 512}, {"n_estimators": 256, "max_samples": 1024},
               {"n_estimators": 64, "max_samples": 256})
AE_SETTINGS = ({"hidden_neuron_list": (16, 8), "epoch_num": 10}, {"hidden_neuron_list": (32, 16), "epoch_num": 10},
               {"hidden_neuron_list": (64, 32), "epoch_num": 10})

# ---- row frame candidates (plan 2.1) ----
register(ModelAdapter("iforest", "row", "row", fit_iforest, score_iforest, IF_SETTINGS, library="scikit-learn",
                      note="server ml:iforest settings; first setting = production default"))
register(ModelAdapter("autoencoder", "row", "row", fit_autoencoder, score_autoencoder, AE_SETTINGS, train_cap=50_000,
                      library="pyod AutoEncoder (torch CPU)"))
register(ModelAdapter("ecod", "row", "row", fit_ecod, score_ecod, ({},), seeded=False, train_cap=100_000,
                      library="ECOD formula (PyOD) with train-only ECDF",
                      note="no model seed; the seed only changes the 100,000-row training sample (trainCap)"))
register(ModelAdapter("lof", "row", "row", fit_lof, score_lof, ({"n_neighbors": 10}, {"n_neighbors": 20}, {"n_neighbors": 50}),
                      seeded=False, train_cap=8_192, library="scikit-learn LocalOutlierFactor(novelty)",
                      note="no model seed; the seed only changes the 8,192-row reference sample (trainCap)"))
# ---- window frame candidates (plan 2.2) ----
register(ModelAdapter("trend_iforest", "window", "features", fit_trend_iforest, score_trend_iforest, IF_SETTINGS,
                      library="scikit-learn", note="server ml:trend-iforest settings; first setting = production default"))
register(ModelAdapter("window_autoencoder", "window", "features", fit_autoencoder, score_autoencoder, AE_SETTINGS,
                      train_cap=50_000, library="pyod AutoEncoder (torch CPU)"))
register(ModelAdapter("lstm_ae", "window", "sequence", fit_lstm_ae, score_lstm_ae,
                      ({"embedding_dim": 8}, {"embedding_dim": 16}, {"embedding_dim": 32}), train_cap=100_000,
                      library="numalogic LSTMAE (torch CPU, plain loop)"))
register(ModelAdapter("forecast_residual", "window", "sequence", fit_forecast, score_forecast,
                      ({"lags": 5}, {"lags": 15}, {"lags": 29}), train_cap=100_000,
                      library="scikit-learn HistGradientBoostingRegressor"))
# ---- reference baselines (plan 2.1/2.2, D4; random also in RQ1 per 3.5 item 6) ----
register(ModelAdapter("row_rule", "row", "row", fit_row_rule, score_row_rule, seeded=False, baseline=True,
                      note="elapsed_ms > training p99 of its adapter_type (score = elapsed / p99)"))
register(ModelAdapter("row_random", "row", "row", fit_random, score_random, baseline=True))
register(ModelAdapter("window_rule", "window", "features", fit_window_rule, score_window_rule, seeded=False, baseline=True,
                      note="max of the three one-line rules (zero with expected >= 5, arrivals > p99, p95 > p99)"))
register(ModelAdapter("robust_z", "window", "features", fit_robust_z, score_robust_z, seeded=False, baseline=True,
                      note="max |key z| of the 6 window features"))
register(ModelAdapter("window_random", "window", "features", fit_random, score_random, baseline=True))
# ---- sensitivity (not a candidate): trend-IF trained like the server on every key's ticks, production setting only ----
register(ModelAdapter("trend_iforest_allkeys", "window", "features", fit_trend_iforest, score_trend_iforest, IF_SETTINGS[:1],
                      library="scikit-learn", train_scope="all_keys", sensitivity=True,
                      note="trend-IF fitted on the ready training ticks of every key (server training scope), scored on "
                           "the target keys like every other configuration"))
