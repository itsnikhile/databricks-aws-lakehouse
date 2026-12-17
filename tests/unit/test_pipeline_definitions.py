"""
Load each DLT pipeline file against a stub `dlt` module and check what it declares.
Catches broken imports, typos in function names and unqualified table names before
anything is deployed (the real `dlt` module only exists on Databricks).
"""

import runpy
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PIPELINES = ROOT / "databricks" / "pipelines"


class FakeConf(dict):
    def get(self, key, default=None):
        return super().get(key, default)


def make_dlt(registry: dict):
    dlt = types.ModuleType("dlt")

    def table(name=None, **kwargs):
        def deco(fn):
            registry.setdefault("tables", []).append(name or fn.__name__)
            registry.setdefault("partition_cols", {})[name] = kwargs.get("partition_cols")
            return fn

        return deco

    def view(name=None, **kwargs):
        def deco(fn):
            registry.setdefault("views", []).append(name or fn.__name__)
            return fn

        return deco

    def expectation(*_args, **_kwargs):
        return lambda fn: fn

    dlt.table = table
    dlt.view = view
    dlt.expect = dlt.expect_or_drop = dlt.expect_or_fail = expectation
    dlt.create_streaming_table = lambda **kw: registry.setdefault("streaming", []).append(kw)
    dlt.apply_changes = lambda **kw: registry.setdefault("apply_changes", []).append(kw)
    return dlt


def load(filename: str, conf: dict, monkeypatch) -> dict:
    registry: dict = {}
    monkeypatch.setitem(sys.modules, "dlt", make_dlt(registry))
    spark = types.SimpleNamespace(conf=FakeConf({"pipeline.src_path": str(ROOT / "src"), **conf}))
    runpy.run_path(str(PIPELINES / filename), init_globals={"spark": spark})
    return registry


BASE_CONF = {"pipeline.landing_path": "s3://b/landing", "pipeline.schema_path": "s3://b/_schemas"}


@pytest.mark.parametrize("kinesis", ["", "lakehouse-events"])
def test_bronze_tables(monkeypatch, kinesis):
    reg = load(
        "bronze_ingestion.py", {**BASE_CONF, "pipeline.kinesis_stream_name": kinesis}, monkeypatch
    )
    expected = {
        "bronze_catalog.raw.raw_events",
        "bronze_catalog.raw.raw_cdc_orders",
        "bronze_catalog.raw.raw_customers",
    }
    if kinesis:
        expected.add("bronze_catalog.raw.raw_kinesis_stream")
    assert set(reg["tables"]) == expected


def test_silver_scd2_orders_definition(spark, monkeypatch):  # spark: F.col needs a session
    reg = load("silver_transformations.py", BASE_CONF, monkeypatch)
    assert "silver_catalog.conformed.silver_events" in reg["tables"]
    [stream] = reg["streaming"]
    [changes] = reg["apply_changes"]
    assert stream["name"] == changes["target"] == "silver_catalog.conformed.silver_orders"
    # partition column must be produced by the source view and kept in column_list
    assert stream["partition_cols"] == ["order_date"]
    assert "order_date" in changes["column_list"]
    assert changes["source"] in reg["views"]
    # truncates are not supported with SCD Type 2
    assert changes["stored_as_scd_type"] == 2 and "apply_as_truncates" not in changes


def test_gold_tables_and_schema_override(monkeypatch):
    reg = load("gold_aggregations.py", {"pipeline.gold_schema": "dev_gold.analytics"}, monkeypatch)
    assert set(reg["tables"]) == {
        "dev_gold.analytics.gold_daily_revenue",
        "dev_gold.analytics.gold_customer_360",
        "dev_gold.analytics.gold_product_performance",
        "dev_gold.analytics.gold_ml_customer_features",
    }


@pytest.mark.parametrize("path", sorted(PIPELINES.glob("*.py")), ids=lambda p: p.name)
def test_no_short_name_dlt_reads(path):
    # dlt.read("x") only resolves datasets by short name and broke cross-layer reads.
    src = path.read_text()
    assert "dlt.read(" not in src and "dlt.read_stream(" not in src
    assert "input_file_name" not in src  # unsupported with Unity Catalog
