# databricks/pipelines/gold_aggregations.py
"""
Gold layer — business KPIs and ML features as materialized views.
Transformation logic lives in src/lakehouse and is unit-tested locally.
"""

import sys

sys.path.append(spark.conf.get("pipeline.src_path"))  # noqa: F821 — set by databricks.yml

import dlt  # noqa: E402

from lakehouse.tables import table  # noqa: E402
from lakehouse.transforms import (  # noqa: E402
    customer_360,
    daily_revenue,
    ml_customer_features,
    product_performance,
)

conf = spark.conf  # noqa: F821
GOLD_PROPS = {"quality": "gold", "delta.autoOptimize.optimizeWrite": "true"}


def _read(layer: str, name: str):
    return spark.read.table(table(layer, name, conf))  # noqa: F821


@dlt.table(
    name=table("gold", "gold_daily_revenue", conf),
    comment="Daily revenue KPIs — primary BI dashboard source",
    table_properties={**GOLD_PROPS, "delta.autoOptimize.autoCompact": "true"},
)
def gold_daily_revenue():
    return daily_revenue(_read("silver", "silver_orders"))


@dlt.table(
    name=table("gold", "gold_customer_360", conf),
    comment="Customer profile combining CRM data with order and behavioral signals",
    table_properties=GOLD_PROPS,
)
def gold_customer_360():
    return customer_360(
        _read("silver", "silver_customers"),
        _read("silver", "silver_orders"),
        _read("silver", "silver_events"),
    )


@dlt.table(
    name=table("gold", "gold_product_performance", conf),
    comment="Product-level monthly sales performance",
    table_properties=GOLD_PROPS,
)
def gold_product_performance():
    return product_performance(_read("silver", "silver_orders"))


@dlt.table(
    name=table("gold", "gold_ml_customer_features", conf),
    comment="Pre-computed ML features for customer churn and LTV models",
    table_properties=GOLD_PROPS,
)
def gold_ml_customer_features():
    return ml_customer_features(_read("gold", "gold_customer_360"))
