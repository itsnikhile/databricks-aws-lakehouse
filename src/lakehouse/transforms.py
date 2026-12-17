"""Pure PySpark transformations for the bronze, silver and gold layers."""

from __future__ import annotations

from pyspark.sql import Column, DataFrame, Window
from pyspark.sql import functions as F

VALID_EVENT_TYPES = ("click", "view", "purchase", "search", "error")
CDC_OPERATIONS = {"I": "INSERT", "U": "UPDATE", "D": "DELETE"}
CHURN_DAYS = 90

# Customer segments by lifetime revenue, highest first.
SEGMENTS = ((10_000, "VIP"), (1_000, "High Value"), (100, "Regular"))


# ─── BRONZE HELPERS ─────────────────────────────────────────────────────────
def with_ingest_metadata(df: DataFrame) -> DataFrame:
    """Add ingest columns. Uses the `_metadata` column (Unity Catalog compatible)
    instead of the deprecated `input_file_name()`."""
    return (
        df.withColumn("ingest_timestamp", F.current_timestamp())
        .withColumn("ingest_date", F.to_date(F.current_timestamp()))
        .withColumn("source_file", F.col("_metadata.file_path"))
    )


def normalize_dms_operation(df: DataFrame) -> DataFrame:
    """AWS DMS writes CDC rows with an `Op` column of I/U/D (and no `Op` at all in
    full-load files). Map it to `operation` = INSERT/UPDATE/DELETE."""
    op = F.upper(F.col("Op")) if "Op" in df.columns else F.lit(None).cast("string")
    mapping = F.create_map(*[F.lit(x) for kv in CDC_OPERATIONS.items() for x in kv])
    return df.withColumn(
        "operation", F.coalesce(mapping[op], F.lit("INSERT"))  # full load = INSERT
    ).drop("Op")


# ─── SILVER ─────────────────────────────────────────────────────────────────
def clean_events(df: DataFrame) -> DataFrame:
    """Cast, enrich and drop internal columns. Dedup is applied separately because
    the streaming version needs a watermark."""
    return (
        df.withColumn("event_timestamp", F.to_timestamp("event_timestamp"))
        .withColumn("event_value", F.col("event_value").cast("double"))
        .withColumn("session_duration_seconds", F.col("session_duration_seconds").cast("int"))
        .withColumn("event_date", F.to_date("event_timestamp"))
        .withColumn("event_hour", F.hour("event_timestamp"))
        .withColumn("is_weekend", F.dayofweek("event_timestamp").isin([1, 7]))
        .drop("source_file", "ingest_timestamp")
    )


def dedup_events(df: DataFrame, watermark: str = "1 hour") -> DataFrame:
    """Drop duplicate event_ids. On a stream, state is bounded by the watermark
    (plain dropDuplicates on a stream keeps every event_id forever)."""
    if not df.isStreaming:
        return df.dropDuplicates(["event_id"])
    return df.withWatermark("event_timestamp", watermark).dropDuplicatesWithinWatermark(
        ["event_id"]
    )


def prepare_cdc_orders(df: DataFrame) -> DataFrame:
    """Typed CDC feed for APPLY CHANGES: money as decimal, plus order_date for
    partitioning (the old silver table partitioned on a column that didn't exist)."""
    return df.withColumn("unit_price", F.col("unit_price").cast("decimal(18,2)")).withColumn(
        "order_date", F.to_date("created_at")
    )


def mask_email(col: str | Column) -> Column:
    """Keep the first character of the local part and the domain: j***@example.com.
    Works for 1-character local parts too (the old regex left those unmasked)."""
    c = F.col(col) if isinstance(col, str) else col
    return F.when(c.contains("@"), F.regexp_replace(c, r"^(.)[^@]*(@.*)$", "$1***$2"))


def mask_phone(col: str | Column) -> Column:
    """Strip formatting, keep only the last 4 digits: ***-***-4567. The old regex
    only matched 10 *consecutive* digits, so "+1-555-123-4567" passed through."""
    c = F.col(col) if isinstance(col, str) else col
    digits = F.regexp_replace(c, r"\D", "")
    return F.when(F.length(digits) >= 4, F.concat(F.lit("***-***-"), F.substring(digits, -4, 4)))


PII_COLUMNS = ("email", "phone", "ssn", "date_of_birth")


def clean_customers(df: DataFrame) -> DataFrame:
    """Latest record per customer, typed, with PII masked and raw PII dropped."""
    w = Window.partitionBy("customer_id").orderBy(F.col("ingest_timestamp").desc())
    return (
        df.withColumn("_rank", F.row_number().over(w))
        .filter(F.col("_rank") == 1)
        .drop("_rank")
        .withColumn("signup_date", F.to_date("signup_date"))
        .withColumn("age", F.col("age").cast("int"))
        .withColumn("lifetime_value", F.col("lifetime_value").cast("double"))
        .withColumn("email_masked", mask_email("email"))
        .withColumn("phone_masked", mask_phone("phone"))
        .drop(*PII_COLUMNS)
        .withColumn("processed_timestamp", F.current_timestamp())
    )


STREAM_EVENT_SCHEMA = "user_id STRING, action STRING, properties MAP<STRING,STRING>, ts BIGINT"


def parse_stream_events(df: DataFrame) -> DataFrame:
    """Parse the Kinesis JSON payload. Latency keeps millisecond precision
    (unix_timestamp() truncates to whole seconds)."""
    payload = F.from_json(F.col("data"), STREAM_EVENT_SCHEMA)
    return (
        df.withColumn("payload", payload)
        .select(
            "partition_key",
            "sequence_number",
            "kinesis_timestamp",
            F.col("payload.user_id").alias("user_id"),
            F.col("payload.action").alias("action"),
            F.col("payload.properties").alias("properties"),
            F.col("payload.ts").alias("client_timestamp_ms"),
        )
        .withColumn("event_date", F.to_date("kinesis_timestamp"))
        .withColumn(
            "latency_ms",
            (F.col("kinesis_timestamp").cast("double") * 1000 - F.col("client_timestamp_ms")).cast(
                "long"
            ),
        )
    )


# ─── GOLD ───────────────────────────────────────────────────────────────────
def current_orders(orders: DataFrame) -> DataFrame:
    """Current version of each order from an SCD Type 2 table."""
    return orders.filter(F.col("__END_AT").isNull()) if "__END_AT" in orders.columns else orders


def _with_revenue(orders: DataFrame) -> DataFrame:
    return orders.withColumn("revenue", F.col("quantity") * F.col("unit_price").cast("double"))


def daily_revenue(orders: DataFrame) -> DataFrame:
    return (
        _with_revenue(current_orders(orders))
        .withColumn("order_date", F.to_date("created_at"))
        .groupBy("order_date")
        .agg(
            F.sum("revenue").alias("total_revenue"),
            F.count("order_id").alias("total_orders"),
            F.countDistinct("customer_id").alias("unique_customers"),
            F.avg("revenue").alias("avg_order_value"),
            F.sum(F.when(F.col("status") == "completed", F.col("revenue"))).alias(
                "completed_revenue"
            ),
            F.sum(F.when(F.col("status") == "refunded", F.col("revenue"))).alias(
                "refunded_revenue"
            ),
            F.count(F.when(F.col("status") == "refunded", 1)).alias("refund_count"),
        )
        .withColumn("refund_rate", F.col("refund_count") / F.col("total_orders"))
        .withColumn("updated_at", F.current_timestamp())
    )


def segment(total_revenue: Column) -> Column:
    expr = None
    for threshold, label in SEGMENTS:
        cond = total_revenue >= threshold
        expr = F.when(cond, label) if expr is None else expr.when(cond, label)
    return expr.otherwise("Occasional")


COUNT_COLUMNS = (
    "total_orders",
    "completed_orders",
    "total_events",
    "total_sessions",
    "purchase_events",
)


def customer_360(customers: DataFrame, orders: DataFrame, events: DataFrame) -> DataFrame:
    customer_orders = (
        _with_revenue(current_orders(orders))
        .groupBy("customer_id")
        .agg(
            F.count("order_id").alias("total_orders"),
            F.sum("revenue").alias("total_revenue"),
            F.avg("revenue").alias("avg_order_value"),
            F.max("created_at").alias("last_order_date"),
            F.min("created_at").alias("first_order_date"),
            F.count(F.when(F.col("status") == "completed", 1)).alias("completed_orders"),
        )
    )
    customer_events = events.groupBy("customer_id").agg(
        F.count("event_id").alias("total_events"),
        F.countDistinct("session_id").alias("total_sessions"),
        F.count(F.when(F.col("event_type") == "purchase", 1)).alias("purchase_events"),
        F.max("event_timestamp").alias("last_active_date"),
    )
    days_since = F.datediff(F.current_date(), F.to_date("last_order_date"))
    joined = customers.join(customer_orders, on="customer_id", how="left").join(
        customer_events, on="customer_id", how="left"
    )
    # A customer with no orders/events has zero of them, not NULL (matters for ML).
    joined = joined.fillna(0, subset=list(COUNT_COLUMNS))
    return (
        joined.withColumn(
            "customer_segment", segment(F.coalesce(F.col("total_revenue"), F.lit(0.0)))
        )
        .withColumn("days_since_last_order", days_since)
        # No orders yet -> not churned (they were never active buyers).
        .withColumn("is_churned", F.coalesce(days_since > CHURN_DAYS, F.lit(False)))
        .withColumn("updated_at", F.current_timestamp())
    )


def product_performance(orders: DataFrame) -> DataFrame:
    rank_window = Window.partitionBy("analysis_month").orderBy(F.desc("total_revenue"))
    return (
        _with_revenue(current_orders(orders))
        .withColumn("analysis_month", F.trunc(F.to_date("created_at"), "month"))
        .groupBy("product_id", "analysis_month")
        .agg(
            F.sum("quantity").alias("units_sold"),
            F.sum("revenue").alias("total_revenue"),
            F.count("order_id").alias("order_count"),
            F.countDistinct("customer_id").alias("unique_buyers"),
            F.avg(F.col("unit_price").cast("double")).alias("avg_selling_price"),
        )
        .withColumn("revenue_rank", F.rank().over(rank_window))
        .withColumn("updated_at", F.current_timestamp())
    )


def ml_customer_features(c360: DataFrame) -> DataFrame:
    return c360.select(
        "customer_id",
        "total_orders",
        "total_revenue",
        "avg_order_value",
        "completed_orders",
        "total_events",
        "total_sessions",
        "purchase_events",
        "days_since_last_order",
        "is_churned",
        F.col("age").alias("customer_age"),
        F.col("country").alias("customer_country"),
        "customer_segment",
        F.datediff(F.current_date(), F.to_date("signup_date")).alias("account_age_days"),
        F.when(F.col("total_sessions") > 0, F.col("purchase_events") / F.col("total_sessions"))
        .otherwise(0.0)
        .alias("purchase_conversion_rate"),
    ).withColumn("feature_timestamp", F.current_timestamp())
