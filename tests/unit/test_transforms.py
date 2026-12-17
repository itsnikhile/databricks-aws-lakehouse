"""Unit tests for src/lakehouse/transforms.py — the code the pipelines actually run."""

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from pyspark.sql import functions as F

from lakehouse import transforms as T
from lakehouse.tables import table


def ts(s: str) -> datetime:
    return datetime.fromisoformat(s)


# ─── BRONZE ─────────────────────────────────────────────────────────────────
class TestDmsOperation:
    def test_maps_dms_codes(self, spark):
        df = spark.createDataFrame([("I", "o1"), ("u", "o2"), ("D", "o3")], ["Op", "order_id"])
        out = {r.order_id: r.operation for r in T.normalize_dms_operation(df).collect()}
        assert out == {"o1": "INSERT", "o2": "UPDATE", "o3": "DELETE"}

    def test_full_load_without_op_column_is_insert(self, spark):
        df = spark.createDataFrame([("o1",)], ["order_id"])
        row = T.normalize_dms_operation(df).collect()[0]
        assert row.operation == "INSERT"

    def test_null_op_is_insert_and_op_column_dropped(self, spark):
        df = spark.createDataFrame([(None, "o1")], "Op string, order_id string")
        out = T.normalize_dms_operation(df)
        assert "Op" not in out.columns
        assert out.collect()[0].operation == "INSERT"


# ─── SILVER ─────────────────────────────────────────────────────────────────
class TestCleanEvents:
    def test_types_and_enrichment(self, spark):
        df = spark.createDataFrame(
            [("e1", "click", "2024-03-16 23:59:59", "1.5", "30", "f.json", None)],
            "event_id string, event_type string, event_timestamp string, event_value string, "
            "session_duration_seconds string, source_file string, ingest_timestamp timestamp",
        )
        row = T.clean_events(df).collect()[0]
        assert row.event_timestamp == ts("2024-03-16 23:59:59")
        assert row.event_value == 1.5 and row.session_duration_seconds == 30
        assert row.event_date == date(2024, 3, 16) and row.event_hour == 23
        assert row.is_weekend is True  # 2024-03-16 is a Saturday
        assert "source_file" not in row.asDict() and "ingest_timestamp" not in row.asDict()

    def test_dedup_keeps_one_per_event_id(self, spark):
        df = spark.createDataFrame(
            [
                ("e1", ts("2024-01-15 10:30:00")),
                ("e1", ts("2024-01-15 10:30:01")),
                ("e2", ts("2024-01-15 10:31:00")),
            ],
            "event_id string, event_timestamp timestamp",
        )
        out = T.dedup_events(df)
        assert sorted(r.event_id for r in out.collect()) == ["e1", "e2"]

    def test_streaming_dedup_with_watermark(self, spark, tmp_path):
        src = tmp_path / "events"
        src.mkdir()
        (src / "batch1.json").write_text(
            '{"event_id":"e1","event_timestamp":"2024-01-15T10:30:00Z"}\n'
            '{"event_id":"e1","event_timestamp":"2024-01-15T10:30:05Z"}\n'
            '{"event_id":"e2","event_timestamp":"2024-01-15T10:31:00Z"}\n'
        )
        stream = spark.readStream.schema("event_id string, event_timestamp timestamp").json(
            str(src)
        )
        assert stream.isStreaming
        query = (
            T.dedup_events(stream)
            .writeStream.format("memory")
            .queryName("dedup_test")
            .outputMode("append")
            .option("checkpointLocation", str(tmp_path / "chk"))
            .trigger(availableNow=True)
            .start()
        )
        query.awaitTermination(60)
        ids = sorted(r.event_id for r in spark.table("dedup_test").collect())
        assert ids == ["e1", "e2"]


class TestCdcOrders:
    def test_decimal_price_and_order_date(self, spark):
        df = spark.createDataFrame(
            [("o1", "19.99", ts("2024-02-29 08:00:00"))],
            "order_id string, unit_price string, created_at timestamp",
        )
        out = T.prepare_cdc_orders(df)
        assert dict(out.dtypes)["unit_price"] == "decimal(18,2)"
        row = out.collect()[0]
        assert str(row.unit_price) == "19.99" and row.order_date == date(2024, 2, 29)


class TestPiiMasking:
    @pytest.mark.parametrize(
        "email,expected",
        [
            ("john.doe@example.com", "j***@example.com"),
            ("a@x.io", "a***@x.io"),  # 1-char local part — old regex left this unmasked
            ("not-an-email", None),
            (None, None),
        ],
    )
    def test_mask_email(self, spark, email, expected):
        df = spark.createDataFrame([(email,)], "email string")
        assert df.select(T.mask_email("email").alias("m")).collect()[0].m == expected

    @pytest.mark.parametrize(
        "phone,expected",
        [
            ("+1-555-123-4567", "***-***-4567"),  # old regex: passed through unmasked
            ("(555) 123 4567", "***-***-4567"),
            ("5551234567", "***-***-4567"),
            ("12", None),
            (None, None),
        ],
    )
    def test_mask_phone(self, spark, phone, expected):
        df = spark.createDataFrame([(phone,)], "phone string")
        assert df.select(T.mask_phone("phone").alias("m")).collect()[0].m == expected

    def test_clean_customers_latest_record_and_no_raw_pii(self, spark):
        cols = (
            "customer_id string, email string, phone string, ssn string, date_of_birth string, "
            "signup_date string, age string, lifetime_value string, country string, "
            "ingest_timestamp timestamp"
        )
        df = spark.createDataFrame(
            [
                (
                    "c1",
                    "old@x.com",
                    "555-000-1111",
                    "1",
                    "d",
                    "2023-01-01",
                    "30",
                    "10",
                    "US",
                    ts("2024-01-01 00:00:00"),
                ),
                (
                    "c1",
                    "new@x.com",
                    "555-000-2222",
                    "1",
                    "d",
                    "2023-01-01",
                    "31",
                    "20",
                    "US",
                    ts("2024-02-01 00:00:00"),
                ),
            ],
            cols,
        )
        out = T.clean_customers(df)
        assert not set(T.PII_COLUMNS) & set(out.columns)
        row = out.collect()[0]
        assert out.count() == 1
        assert row.email_masked == "n***@x.com" and row.phone_masked == "***-***-2222"
        assert row.age == 31 and row.lifetime_value == 20.0


class TestStreamEvents:
    def test_parse_payload_and_ms_latency(self, spark):
        df = spark.createDataFrame(
            [
                (
                    "pk",
                    "1",
                    ts("2024-01-01 00:00:01.250"),
                    '{"user_id":"u1","action":"buy","ts":1704067200000}',
                )
            ],
            "partition_key string, sequence_number string, kinesis_timestamp timestamp, data string",
        )
        row = T.parse_stream_events(df).collect()[0]
        assert row.user_id == "u1" and row.action == "buy"
        assert row.latency_ms == 1250  # old unix_timestamp() version gave 1000


# ─── GOLD ───────────────────────────────────────────────────────────────────
ORDERS_SCHEMA = (
    "order_id string, customer_id string, product_id string, quantity long, "
    "unit_price decimal(18,2), status string, created_at timestamp, __END_AT timestamp"
)


@pytest.fixture
def orders(spark):
    return spark.createDataFrame(
        [
            ("o1", "cA", "p1", 2, Decimal("50"), "completed", ts("2024-01-15 09:00:00"), None),
            ("o2", "cB", "p2", 1, Decimal("75"), "completed", ts("2024-01-15 10:00:00"), None),
            ("o3", "cC", "p1", 3, Decimal("25"), "refunded", ts("2024-01-15 11:00:00"), None),
            ("o4", "cA", "p2", 1, Decimal("100"), "completed", ts("2024-02-16 12:00:00"), None),
            # superseded SCD2 version of o4 — must be ignored
            (
                "o4",
                "cA",
                "p2",
                9,
                Decimal("999"),
                "pending",
                ts("2024-02-16 12:00:00"),
                ts("2024-02-17 00:00:00"),
            ),
        ],
        ORDERS_SCHEMA,
    )


class TestGold:
    def test_daily_revenue_uses_current_scd2_rows(self, orders):
        rows = {r.order_date: r for r in T.daily_revenue(orders).collect()}
        jan15 = rows[date(2024, 1, 15)]
        assert jan15.total_revenue == pytest.approx(250.0)
        assert jan15.total_orders == 3 and jan15.refund_count == 1
        assert jan15.refund_rate == pytest.approx(1 / 3)
        assert rows[date(2024, 2, 16)].total_revenue == pytest.approx(100.0)

    def test_product_performance_month_and_rank(self, orders):
        # This function crashed before: it used F.Window, which doesn't exist.
        rows = {
            (r.product_id, r.analysis_month): r for r in T.product_performance(orders).collect()
        }
        jan_p1 = rows[("p1", date(2024, 1, 1))]
        assert jan_p1.units_sold == 5 and jan_p1.total_revenue == pytest.approx(175.0)
        assert jan_p1.revenue_rank == 1 and rows[("p2", date(2024, 1, 1))].revenue_rank == 2

    @pytest.mark.parametrize(
        "revenue,segment",
        [
            (15000.0, "VIP"),
            (10000.0, "VIP"),
            (5000.0, "High Value"),
            (500.0, "Regular"),
            (10.0, "Occasional"),
        ],
    )
    def test_segments(self, spark, revenue, segment):
        df = spark.createDataFrame([(revenue,)], "r double")
        assert df.select(T.segment(F.col("r")).alias("s")).collect()[0].s == segment

    def test_customer_360_churn_flag(self, spark):
        today = date.today()
        customers = spark.createDataFrame(
            [
                ("cA", 30, "US", "2020-01-01"),
                ("cB", 40, "DE", "2020-01-01"),
                ("cC", 50, "IN", "2020-01-01"),
                ("cD", 20, "US", "2020-01-01"),
            ],
            "customer_id string, age int, country string, signup_date string",
        )

        def order(cid, days_ago):
            d = datetime.combine(today - timedelta(days=days_ago), datetime.min.time())
            return (f"o-{cid}", cid, "p1", 1, Decimal("10"), "completed", d, None)

        orders = spark.createDataFrame(
            [order("cA", 30), order("cB", 91), order("cC", 90)], ORDERS_SCHEMA
        )
        events = spark.createDataFrame(
            [("e1", "cA", "s1", "purchase", ts("2024-01-01 00:00:00"))],
            "event_id string, customer_id string, session_id string, event_type string, event_timestamp timestamp",
        )
        c360 = {r.customer_id: r for r in T.customer_360(customers, orders, events).collect()}
        assert c360["cA"].is_churned is False
        assert c360["cB"].is_churned is True
        assert c360["cC"].is_churned is False  # exactly 90 days is not > 90
        assert c360["cD"].is_churned is False  # never ordered -> not churned (was NULL)
        assert c360["cA"].purchase_events == 1 and c360["cB"].purchase_events == 0

        feats = T.ml_customer_features(T.customer_360(customers, orders, events))
        assert {"customer_age", "customer_country", "account_age_days"} <= set(feats.columns)


def test_table_names_default_and_override():
    assert table("silver", "silver_orders") == "silver_catalog.conformed.silver_orders"

    class Conf(dict):
        def get(self, k, default=None):
            return super().get(k, default)

    conf = Conf({"pipeline.gold_schema": "dev_gold.analytics"})
    assert table("gold", "x", conf) == "dev_gold.analytics.x"
    assert table("bronze", "x", conf) == "bronze_catalog.raw.x"
