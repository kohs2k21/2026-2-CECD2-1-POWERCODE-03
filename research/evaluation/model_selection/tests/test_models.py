"""Model adapters: shape, finite scores, seed reproducibility, an obvious anomaly ranks above normal units; IF and
trend-IF equal the server builds; ECOD equals PyOD on train + one point."""
import numpy as np
import pandas as pd
import pytest

from research.evaluation.model_selection import _paths, models, windows
from research.evaluation.model_selection.tests.fixtures import process_frame

_paths.ensure()
import trend_aggregation as ta  # noqa: E402

ROW_DIM = 6
W = 30


def _row_data(seed=0, n=1200):
    rng = np.random.default_rng(seed)
    X = rng.normal(size=(n, ROW_DIM))
    X[:, 0] = 0.0  # a fixed column, as in the real row inputs
    meta = pd.DataFrame({"adapter": rng.choice(["DB.READER", "DB.WRITER"], n), "process": "P_A",
                         "tick": np.arange(n), "uid": np.arange(n), "elapsed_raw": np.exp(rng.normal(3, .3, n))})
    return models.Inputs(X, meta)


def _sequence_data(seed=0, n=600):
    rng = np.random.default_rng(seed)
    t = np.arange(W)
    base = np.sin(t / 4.0)[None, :, None] * np.ones((n, 1, 4))
    X = base + rng.normal(scale=.1, size=(n, W, 4))
    meta = pd.DataFrame({"adapter": "DB.READER", "process": "P_A", "tick": np.arange(n)})
    return models.Inputs(X.astype(np.float32), meta)


def _features_data(seed=0, n=1200):
    rng = np.random.default_rng(seed)
    meta = pd.DataFrame({"adapter": "DB.READER", "process": "P_A", "tick": np.arange(n)})
    return models.Inputs(rng.normal(size=(n, 6)), meta)


def _probe(adapter, train):
    """Normal probe units + one obvious anomaly (last unit)."""
    rng = np.random.default_rng(99)
    if adapter.input == "sequence":
        normal = train.X[:50]
        bad = normal[:1].copy()
        bad[0, -5:, :] += 8.0
        X = np.concatenate([normal, bad])
    else:
        normal = train.X[:50]
        bad = np.full((1, train.X.shape[1]), 8.0)
        bad[0, 0] = train.X[0, 0]
        X = np.concatenate([normal, bad])
    meta = pd.DataFrame({"adapter": "DB.READER", "process": "P_A", "tick": np.arange(len(X)) + 10_000,
                         "uid": np.arange(len(X)) + 10_000,
                         "elapsed_raw": np.r_[np.full(len(X) - 1, 20.0), 1e6]})
    return models.Inputs(X, meta, train.extra)


CANDIDATES = [name for name, a in models.REGISTRY.items() if not a.baseline]


def _train_for(adapter):
    if adapter.input == "sequence":
        return _sequence_data()
    if adapter.input == "features":
        return _features_data()
    return _row_data()


def _small(setting):
    out = dict(setting)
    if "epoch_num" in out:
        out["epoch_num"] = 3
    if "epochs" in out or "embedding_dim" in out:
        out["epochs"] = 3
    if "max_iter" in out or "lags" in out:
        out["max_iter"] = 30
    return out


@pytest.mark.parametrize("name", CANDIDATES)
def test_candidate_shape_reproducible_and_ranks_obvious_anomaly(name):
    adapter = models.REGISTRY[name]
    train = _train_for(adapter)
    setting = _small(adapter.settings[0])
    probe = _probe(adapter, train)
    first = models.checked_scores(adapter, adapter.fit(train, setting, 11, 1), probe)
    again = models.checked_scores(adapter, adapter.fit(train, setting, 11, 1), probe)
    assert first.shape == (len(probe.X),)
    np.testing.assert_allclose(first, again, rtol=1e-6, atol=1e-9)  # same seed -> same scores
    assert first[-1] > np.quantile(first[:-1], .95)  # obvious anomaly above 95% of the normal units


@pytest.mark.parametrize("name", CANDIDATES)
def test_unit_score_does_not_depend_on_batch(name):
    adapter = models.REGISTRY[name]
    train = _train_for(adapter)
    model = adapter.fit(train, _small(adapter.settings[0]), 11, 1)
    probe = _probe(adapter, train)
    together = models.checked_scores(adapter, model, probe)
    alone = models.checked_scores(adapter, model, probe.take(np.arange(len(probe.X) - 5, len(probe.X))))
    np.testing.assert_allclose(together[-5:], alone, rtol=1e-5, atol=1e-7)


def test_baselines_score_shape_and_random_is_keyed():
    train = _row_data()
    probe = _probe(models.REGISTRY["row_rule"], train)
    rule = models.REGISTRY["row_rule"]
    scores = models.checked_scores(rule, rule.fit(train, {}, 0, 1), probe)
    assert scores[-1] == scores.max()
    random = models.REGISTRY["row_random"]
    model = random.fit(train, {}, 11, 1)
    whole = models.checked_scores(random, model, probe)
    part = models.checked_scores(random, model, probe.take(np.arange(3)))
    np.testing.assert_array_equal(whole[:3], part)
    other = models.checked_scores(random, random.fit(train, {}, 23, 1), probe)
    assert not np.array_equal(whole, other)
    assert 0 <= whole.min() and whole.max() < 1
    robust = models.REGISTRY["robust_z"]
    features = _features_data()
    feature_probe = _probe(robust, features)
    z = models.checked_scores(robust, robust.fit(features, {}, 0, 1), feature_probe)
    assert z[-1] == z.max()


def test_registry_rejects_bad_entries():
    with pytest.raises(ValueError, match="duplicate_model"):
        models.register(models.REGISTRY["iforest"])
    with pytest.raises(ValueError, match="invalid_frame"):
        models.register(models.ModelAdapter("x", "cube", "row", models.fit_random, models.score_random))
    assert models.setting_id({"hidden_neuron_list": (16, 8), "epoch_num": 10}) == "epoch_num=10,hidden_neuron_list=16x8"


def test_iforest_equals_server_train_iforest(tmp_path):
    """Same fit rows + registry defaults -> the same scores as the server model_adapters build."""
    import model_adapters

    rng = np.random.default_rng(5)
    values = rng.normal(size=(900, 4))
    names = ["a", "b", "c", "d"]
    rows = [{"features": dict(zip(names, map(float, v)))} for v in values]
    reference = model_adapters.train_iforest(rows, names, str(tmp_path))
    shuffled = values[np.random.default_rng(model_adapters.SPLIT_SHUFFLE_SEED).permutation(len(values))]
    threshold_count = max(model_adapters.MIN_THRESHOLD_ROWS, int(np.ceil(len(shuffled) * .2)))
    fit_rows = shuffled[:-threshold_count]
    adapter = models.REGISTRY["iforest"]
    ours = adapter.fit(models.Inputs(fit_rows), {}, 42, 2)
    probe = rng.normal(size=(200, 4)) * 2
    server = np.asarray(model_adapters.score_iforest_batch(reference, probe))
    np.testing.assert_allclose(models.checked_scores(adapter, ours, models.Inputs(probe)), server, rtol=0, atol=1e-12)
    assert adapter.settings[0] == {"n_estimators": 128, "max_samples": 512}
    assert ours["parameters"]["n_estimators"] == 128 and ours["parameters"]["max_samples"] == 512


def test_trend_iforest_equals_server_build(tmp_path, monkeypatch):
    """Capture the z vectors and forest the server trend_model fits; our adapter on the same vectors scores the same."""
    import trend_model
    from sklearn.ensemble import IsolationForest

    captured = {}

    class Recording(IsolationForest):
        def fit(self, X, y=None, sample_weight=None):
            captured["X"] = np.asarray(X).copy()
            captured["forest"] = self
            return super().fit(X, y, sample_weight)

    monkeypatch.setattr(trend_model, "IsolationForest", Recording)
    frame = process_frame(minutes=3000, per_minute=2, extras=False, start="2000-01-03 00:00:00", seed=3)
    aggregation = windows.aggregate_fast(frame)
    try:
        trend_model.train_trend_iforest(aggregation, ta.training_coverage(aggregation), str(tmp_path), lookback_minutes=30,
                                        parameters={}, source_id="fixture")
    except Exception:
        pass  # later steps (artifact writing) are not what this test checks; the fit has been captured
    assert "X" in captured and len(captured["X"]) >= trend_model.MIN_FIT_TICKS
    adapter = models.REGISTRY["trend_iforest"]
    ours = adapter.fit(models.Inputs(captured["X"]), {}, 42, 2)
    probe = np.random.default_rng(2).normal(size=(100, captured["X"].shape[1])) * 3
    np.testing.assert_allclose(models.checked_scores(adapter, ours, models.Inputs(probe)),
                               -captured["forest"].score_samples(probe), rtol=0, atol=1e-12)


def test_ecod_equals_pyod_on_train_plus_one_point():
    from pyod.models.ecod import ECOD

    rng = np.random.default_rng(4)
    train = rng.lognormal(size=(300, 3))
    train[:, 1] = np.round(train[:, 1], 1)  # ties
    adapter = models.REGISTRY["ecod"]
    ours = adapter.fit(models.Inputs(train), {}, 0, 1)
    for point in (train[7], np.array([9.0, 0.1, 30.0]), np.array([0.01, 2.0, 1.0])):
        pyod = ECOD().fit(train)
        expected = pyod.decision_function(point[None, :])[0]
        np.testing.assert_allclose(models.checked_scores(adapter, ours, models.Inputs(point[None, :]))[0], expected,
                                   rtol=1e-9)
