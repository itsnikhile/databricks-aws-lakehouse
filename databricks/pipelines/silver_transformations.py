# databricks/pipelines/silver_transformations.py
"""
Silver layer — cleans, deduplicates and conforms bronze data.
Orders are tracked as SCD Type 2 with APPLY CHANGES (AUTO CDC).
Transformation logic lives in src/lakehouse and is unit-tested locally.
"""

import sys

sys.path.append(spark.conf.get("pipeline.src_path"))  # noqa: F821 — set by databricks.yml

import dlt  # noqa: E402
from pyspark.sql import functions as F  # noqa: E402

from lakehouse.tables import table  # noqa: E402
from lakehouse.transforms import (  # noqa: E402
    VALID_EVENT_TYPES,
    clean_customers,
    clean_events,
    dedup_events,
    parse_stream_events,
    prepare_cdc_orders,
)

conf = spark.conf  # noqa: F821
KINESIS_STREAM = conf.get("pipeline.kinesis_stream_name", "")
_valid_types = ", ".join(f"'{t}'" for t in VALID_EVENT_TYPES)


# ─── SILVER EVENTS ──────────────────────────────────────────────────────────
@dlt.table(
    name=table("silver", "silver_events", conf),
    comment="Cleaned, type-cast events, deduplicated by event_id within a 1h watermark",
    table_properties={"quality": "silver", "delta.enableChangeDataFeed": "true"},
    partition_cols=["event_date"],
)
@dlt.expect("positive_value", "event_value >= 0")
@dlt.expect_or_drop("valid_event_type", f"event_type IN ({_valid_types})")
def silver_events():
    raw = spark.readStream.table(table("bronze", "raw_events", conf))  # noqa: F821
    return dedup_events(clean_events(raw))


# ─── SILVER ORDERS (SCD Type 2) ─────────────────────────────────────────────
@dlt.view(name="cdc_orders_prepared")
def cdc_orders_prepared():
    return prepare_cdc_orders(
        spark.readStream.table(table("bronze", "raw_cdc_orders", conf))  # noqa: F821
    )


dlt.create_streaming_table(
    name=table("silver", "silver_orders", conf),
    comment="Orders with full history via SCD Type 2 — tracks all changes",
    table_properties={"quality": "silver", "delta.enableChangeDataFeed": "true"},
    partition_cols=["order_date"],
)

dlt.apply_changes(
    target=table("silver", "silver_orders", conf),
    source="cdc_orders_prepared",
    keys=["order_id"],
    sequence_by=F.col("updated_at"),
    apply_as_deletes=F.expr("operation = 'DELETE'"),
    # apply_as_truncates is only supported for SCD Type 1, so it is not set here.
    column_list=[
        "order_id",
        "customer_id",
        "product_id",
        "quantity",
        "unit_price",
        "status",
        "created_at",
        "updated_at",
        "order_date",
    ],
    stored_as_scd_type=2,
)


# ─── SILVER CUSTOMERS (latest record, PII masked) ──────────────────────────
@dlt.table(
    name=table("silver", "silver_customers", conf),
    comment="Customer master data with PII masked for analysts (raw PII stays in bronze)",
    table_properties={"quality": "silver", "delta.enableChangeDataFeed": "true"},
)
@dlt.expect_or_drop("valid_customer_id", "customer_id IS NOT NULL")
@dlt.expect("valid_country", "country IS NOT NULL")
def silver_customers():
    return clean_customers(spark.read.table(table("bronze", "raw_customers", conf)))  # noqa: F821


# ─── SILVER KINESIS EVENTS (optional) ───────────────────────────────────────
if KINESIS_STREAM:

    @dlt.table(
        name=table("silver", "silver_stream_events", conf),
        comment="Parsed real-time events from Kinesis",
        table_properties={"quality": "silver"},
        partition_cols=["event_date"],
    )
    @dlt.expect_or_drop("valid_payload", "user_id IS NOT NULL AND action IS NOT NULL")
    def silver_stream_events():
        return parse_stream_events(
            spark.readStream.table(table("bronze", "raw_kinesis_stream", conf))  # noqa: F821
        )
