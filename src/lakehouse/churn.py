"""Churn model feature definitions and preprocessing (pandas / scikit-learn)."""

from __future__ import annotations

import pandas as pd
from sklearn.ensemble import GradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

TARGET_COL = "is_churned"

# The label is defined as days_since_last_order > CHURN_DAYS, so that column (and
# anything derived only from it) must never be a feature: the model would learn the
# label definition and report a meaningless ~1.0 AUC.
LEAKY_COLS = frozenset({"days_since_last_order", "last_order_date", TARGET_COL})

FEATURE_COLS = [
    "total_orders",
    "total_revenue",
    "avg_order_value",
    "completed_orders",
    "total_events",
    "total_sessions",
    "purchase_events",
    "customer_age",
    "account_age_days",
    "purchase_conversion_rate",
]
CATEGORICAL_COLS = ["customer_country", "customer_segment"]


def assert_no_leakage(features: list[str]) -> None:
    leaked = LEAKY_COLS.intersection(features)
    if leaked:
        raise ValueError(f"Label leakage: {sorted(leaked)} must not be used as features")


def build_feature_matrix(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.Series, list[str]]:
    """One-hot encode categoricals (stable across runs, unlike per-run label
    encoding) and return X, y and the final feature names."""
    df = df.dropna(subset=[TARGET_COL])
    cats = pd.get_dummies(
        df[CATEGORICAL_COLS].fillna("Unknown"), prefix=CATEGORICAL_COLS, dtype=float
    )
    X = pd.concat([df[FEATURE_COLS].astype(float), cats], axis=1)
    assert_no_leakage(list(X.columns))
    y = df[TARGET_COL].astype(int)
    return X, y, list(X.columns)


def build_pipeline(n_estimators=200, max_depth=5, learning_rate=0.05) -> Pipeline:
    return Pipeline(
        [
            ("imputer", SimpleImputer(strategy="median")),
            ("scaler", StandardScaler()),
            (
                "classifier",
                GradientBoostingClassifier(
                    n_estimators=n_estimators,
                    max_depth=max_depth,
                    learning_rate=learning_rate,
                    subsample=0.8,
                    min_samples_split=20,
                    random_state=42,
                ),
            ),
        ]
    )
