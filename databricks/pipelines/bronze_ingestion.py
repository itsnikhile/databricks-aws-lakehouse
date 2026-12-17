# databricks/pipelines/bronze_ingestion.py
"""
Bronze layer — Lakeflow Declarative Pipelines (DLT).
Ingests raw data from the S3 landing zone (Auto Loader), Kinesis, and DMS CDC files.
Transformation logic lives in src/lakehouse and is unit-tested locally.
"""

import sys

sys.path.append(spark.conf.get("pipeline.src_path"))  # noqa: F821 — set by databricks.yml

import dlt  # noqa: E402
from pyspark.sql import functions as F  # noqa: E402
from pyspark.sql.types import (  # noqa: E402
    LongType,
    StringType,
    StructField,
    StructType,
    TimestampType,
)

from lakehouse.tables import table  # noqa: E402
from lakehouse.transforms import normalize_dms_operation, with_ingest_metadata  # noqa: E402

conf = spark.conf  # noqa: F821
LANDING = conf.get("pipeline.landing_path")  # e.g. s3://<bronze-bucket>/landing
SCHEMAS = conf.get("pipeline.schema_path")  # Auto Loader schema tracking location
KINESIS_STREAM = conf.get("pipeline.kinesis_stream_name", "")
AWS_REGION = conf.get("pipeline.aws_region", "us-east-1")


# ─── RAW EVENTS FROM AUTO LOADER (S3) ──────────────────────────────────────
@dlt.table(
    name=table("bronze", "raw_events", conf),
    comment="Raw events from S3 landing zone — immutable, append-only",
    table_properties={"quality": "bronze", "pipelines.reset.allowed": "false"},
    partition_cols=["ingest_date"],
)
@dlt.expect_or_drop("valid_event_id", "event_id IS NOT NULL")
@dlt.expect_or_drop("valid_timestamp", "event_timestamp IS NOT NULL")
def raw_events():
    return with_ingest_metadata(
        spark.readStream.format("cloudFiles")  # noqa: F821
        .option("cloudFiles.format", "json")
        .option("cloudFiles.schemaLocation", f"{SCHEMAS}/events")
        .option("cloudFiles.inferColumnTypes", "true")
        .option("cloudFiles.maxFilesPerTrigger", 1000)
        .load(f"{LANDING}/events/")
    )


# ─── RAW KINESIS STREAM (optional) ──────────────────────────────────────────
if KINESIS_STREAM:

    @dlt.table(
        name=table("bronze", "raw_kinesis_stream", conf),
        comment="Real-time events from Amazon Kinesis Data Streams",
        table_properties={"quality": "bronze"},
    )
    @dlt.expect_or_drop("valid_payload", "data IS NOT NULL")
    def raw_kinesis_stream():
        return (
            spark.readStream.format("kinesis")  # noqa: F821
            .option("streamName", KINESIS_STREAM)
            .option("region", AWS_REGION)
            .option("initialPosition", "TRIM_HORIZON")
            .load()
            .select(
                F.col("partitionKey").alias("partition_key"),
                F.col("sequenceNumber").alias("sequence_number"),
                F.col("approximateArrivalTimestamp").alias("kinesis_timestamp"),
                F.col("data").cast("string").alias("data"),
            )
            .withColumn("ingest_timestamp", F.current_timestamp())
            .withColumn("ingest_date", F.to_date(F.col("kinesis_timestamp")))
        )


# ─── CDC FROM RDS (AWS DMS parquet output on S3) ───────────────────────────
DMS_ORDERS_SCHEMA = StructType(
    [
        StructField("Op", StringType()),  # I/U/D from DMS; absent in full-load files
        StructField("order_id", StringType()),
        StructField("customer_id", StringType()),
        StructField("product_id", StringType()),
        StructField("quantity", LongType()),
        StructField("unit_price", StringType()),
        StructField("status", StringType()),
        StructField("created_at", TimestampType()),
        StructField("updated_at", TimestampType()),
    ]
)


@dlt.table(
    name=table("bronze", "raw_cdc_orders", conf),
    comment="Change data capture from the RDS orders table via AWS DMS",
    table_properties={"quality": "bronze"},
    partition_cols=["ingest_date"],
)
@dlt.expect_or_drop("valid_operation", "operation IN ('INSERT', 'UPDATE', 'DELETE')")
@dlt.expect_or_drop("valid_order_id", "order_id IS NOT NULL")
def raw_cdc_orders():
    raw = (
        spark.readStream.format("cloudFiles")  # noqa: F821
        .option("cloudFiles.format", "parquet")
        .option("cloudFiles.schemaLocation", f"{SCHEMAS}/cdc_orders")
        .schema(DMS_ORDERS_SCHEMA)
        .load(f"{LANDING}/cdc/orders/")
    )
    return with_ingest_metadata(normalize_dms_operation(raw))


# ─── RAW CUSTOMER DATA (CRM export) ─────────────────────────────────────────
@dlt.table(
    name=table("bronze", "raw_customers", conf),
    comment="Raw customer data from the CRM via AppFlow batch export (contains PII)",
    table_properties={"quality": "bronze"},
    partition_cols=["ingest_date"],
)
@dlt.expect_or_drop("valid_customer_id", "customer_id IS NOT NULL")
@dlt.expect("valid_email_format", "email RLIKE '^[^@]+@[^@]+\\\\.[^@]+$'")
def raw_customers():
    return with_ingest_metadata(
        spark.readStream.format("cloudFiles")  # noqa: F821
        .option("cloudFiles.format", "csv")
        .option("cloudFiles.schemaLocation", f"{SCHEMAS}/customers")
        .option("cloudFiles.inferColumnTypes", "true")
        .option("header", "true")
        .load(f"{LANDING}/crm/customers/")
    )
