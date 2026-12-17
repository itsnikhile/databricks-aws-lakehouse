import numpy as np
import pandas as pd
import pytest
from sklearn.metrics import roc_auc_score

from lakehouse.churn import (
    CATEGORICAL_COLS,
    FEATURE_COLS,
    LEAKY_COLS,
    TARGET_COL,
    assert_no_leakage,
    build_feature_matrix,
    build_pipeline,
)


def synthetic_features(n=400, seed=0) -> pd.DataFrame:
    """Synthetic feature table: churn driven by low engagement, plus noise."""
    rng = np.random.default_rng(seed)
    sessions = rng.integers(0, 40, n)
    churn_prob = 1 / (1 + np.exp(0.25 * (sessions - 10)))
    df = pd.DataFrame(
        {
            "total_orders": rng.integers(0, 20, n),
            "total_revenue": rng.gamma(2, 500, n),
            "avg_order_value": rng.gamma(2, 50, n),
            "completed_orders": rng.integers(0, 15, n),
            "total_events": sessions * 5 + rng.integers(0, 10, n),
            "total_sessions": sessions,
            "purchase_events": rng.integers(0, 10, n),
            "customer_age": rng.integers(18, 80, n).astype(float),
            "account_age_days": rng.integers(30, 2000, n),
            "purchase_conversion_rate": rng.random(n),
            "customer_country": rng.choice(["US", "DE", "IN", None], n),
            "customer_segment": rng.choice(["VIP", "Regular", "Occasional"], n),
            "days_since_last_order": rng.integers(0, 200, n),
            TARGET_COL: rng.random(n) < churn_prob,
        }
    )
    df.loc[::17, "customer_age"] = np.nan  # missing values get imputed
    return df


def test_feature_list_has_no_label_leakage():
    assert not LEAKY_COLS & set(FEATURE_COLS)
    assert_no_leakage(FEATURE_COLS + CATEGORICAL_COLS)


def test_leakage_guard_raises():
    with pytest.raises(ValueError, match="days_since_last_order"):
        assert_no_leakage(FEATURE_COLS + ["days_since_last_order"])


def test_feature_matrix_excludes_label_source_and_one_hot_encodes():
    X, y, names = build_feature_matrix(synthetic_features())
    assert "days_since_last_order" not in names and TARGET_COL not in names
    assert "customer_country_Unknown" in names  # None -> Unknown category
    assert len(X) == len(y) and set(y.unique()) <= {0, 1}


def test_drops_rows_without_label():
    df = synthetic_features(50)
    df[TARGET_COL] = df[TARGET_COL].astype(object)
    df.loc[:9, TARGET_COL] = None
    X, y, _ = build_feature_matrix(df)
    assert len(X) == 40


def test_pipeline_learns_signal_without_leaky_feature():
    X, y, _ = build_feature_matrix(synthetic_features(600))
    model = build_pipeline(n_estimators=50, max_depth=3).fit(X[:450], y[:450])
    auc = roc_auc_score(y[450:], model.predict_proba(X[450:])[:, 1])
    # Real signal (sessions) is learnable, but this is nowhere near the ~1.0 AUC the
    # leaky version produced by reading the label definition.
    assert 0.6 < auc < 0.99
