"""Fully qualified Unity Catalog table names, from pipeline configuration.

The bronze, silver and gold tables live in separate catalogs (see
terraform/modules/unity-catalog). A single pipeline writes all of them using
fully qualified names, so reads use names too — `dlt.read("x")` only resolves
datasets by short name inside one pipeline and broke when the layers were split
across three pipelines.
"""

from __future__ import annotations

# Must match the catalogs/schemas created in terraform/modules/unity-catalog.
DEFAULTS = {
    "bronze": "bronze_catalog.raw",
    "silver": "silver_catalog.conformed",
    "gold": "gold_catalog.analytics",
}


def table(layer: str, name: str, conf=None) -> str:
    """`table("silver", "silver_orders")` -> "silver_catalog.conformed.silver_orders".

    `conf` is `spark.conf` inside a pipeline; override with e.g.
    `pipeline.silver_schema = dev_silver.conformed`.
    """
    default = DEFAULTS[layer]
    schema = conf.get(f"pipeline.{layer}_schema", default) if conf is not None else default
    return f"{schema}.{name}"
