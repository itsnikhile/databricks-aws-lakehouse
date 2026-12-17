# mlflow/train_churn_model.py
"""
Customer churn model — trains a gradient-boosted classifier on the gold feature
table, logs to MLflow, and registers it in the Unity Catalog model registry.

Run as a Databricks job (see databricks.yml). Parameters (all optional):
  --features-table  gold_catalog.analytics.gold_ml_customer_features
  --model-name      gold_catalog.ml.customer_churn_classifier
  --min-auc         0.75   (only then does the new version get the "challenger" alias)
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile

import mlflow.sklearn
import pandas as pd
from mlflow.models.signature import infer_signature
from sklearn.metrics import f1_score, precision_score, recall_score, roc_auc_score
from sklearn.model_selection import cross_val_score, train_test_split

import mlflow

# Make src/lakehouse importable when run from the bundle's synced files.
sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from lakehouse.churn import TARGET_COL, build_feature_matrix, build_pipeline  # noqa: E402

PARAMS = {"n_estimators": 200, "max_depth": 5, "learning_rate": 0.05}


def parse_args(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--features-table", default="gold_catalog.analytics.gold_ml_customer_features")
    p.add_argument("--model-name", default="gold_catalog.ml.customer_churn_classifier")
    p.add_argument("--experiment", default="/Shared/churn_prediction")
    p.add_argument("--min-auc", type=float, default=0.75)
    return p.parse_args(argv)


def load_features(table: str) -> pd.DataFrame:
    from pyspark.sql import SparkSession

    spark = SparkSession.builder.getOrCreate()
    df = spark.table(table).dropna(subset=[TARGET_COL])
    print(f"Loaded {df.count():,} rows from {table}")
    return df.toPandas()


def evaluate(pipeline, X_test, y_test) -> dict:
    y_pred = pipeline.predict(X_test)
    y_prob = pipeline.predict_proba(X_test)[:, 1]
    return {
        "roc_auc": roc_auc_score(y_test, y_prob),
        "f1": f1_score(y_test, y_pred, zero_division=0),
        "precision": precision_score(y_test, y_pred, zero_division=0),
        "recall": recall_score(y_test, y_pred, zero_division=0),
    }


def train_and_register(args) -> str:
    mlflow.set_registry_uri("databricks-uc")  # stages are not supported in UC; use aliases
    mlflow.set_experiment(args.experiment)

    X, y, feature_names = build_feature_matrix(load_features(args.features_table))
    if y.nunique() < 2:
        raise SystemExit(f"Need both classes of {TARGET_COL} to train; got {y.unique().tolist()}")
    print(f"Class balance: {y.value_counts(normalize=True).round(3).to_dict()}")

    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.2, random_state=42, stratify=y
    )

    with mlflow.start_run(run_name="churn_gbt") as run:
        mlflow.log_params({**PARAMS, "training_rows": len(X_train), "test_rows": len(X_test)})
        mlflow.log_dict({"features": feature_names}, "features.json")

        pipeline = build_pipeline(**PARAMS)
        pipeline.fit(X_train, y_train)

        cv = cross_val_score(build_pipeline(**PARAMS), X_train, y_train, cv=5, scoring="roc_auc")
        mlflow.log_metrics({"cv_roc_auc_mean": cv.mean(), "cv_roc_auc_std": cv.std()})

        metrics = evaluate(pipeline, X_test, y_test)
        mlflow.log_metrics(metrics)
        for k, v in metrics.items():
            print(f"  {k}: {v:.4f}")

        importances = pd.DataFrame(
            {"feature": feature_names, "importance": pipeline[-1].feature_importances_}
        ).sort_values("importance", ascending=False)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "feature_importance.csv")
            importances.to_csv(path, index=False)
            mlflow.log_artifact(path)

        info = mlflow.sklearn.log_model(
            pipeline,
            artifact_path="model",
            signature=infer_signature(X_train, pipeline.predict(X_train)),
            input_example=X_train.head(5),
            registered_model_name=args.model_name,
        )
        version = info.registered_model_version
        print(f"Registered {args.model_name} v{version} (run {run.info.run_id})")

        if metrics["roc_auc"] >= args.min_auc:
            mlflow.MlflowClient().set_registered_model_alias(args.model_name, "challenger", version)
            print(f"v{version} -> alias 'challenger' (AUC {metrics['roc_auc']:.3f})")
        else:
            print(f"AUC {metrics['roc_auc']:.3f} < {args.min_auc}: no alias assigned")

    return run.info.run_id


if __name__ == "__main__":
    train_and_register(parse_args())
