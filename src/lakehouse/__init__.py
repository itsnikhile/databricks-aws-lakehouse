"""Transformation logic for the Databricks + AWS lakehouse.

Everything here is plain PySpark (no `dlt` import), so it runs in local unit tests
and inside the Lakeflow Declarative Pipelines (DLT) wrappers in databricks/pipelines/.
"""

__version__ = "0.2.0"
