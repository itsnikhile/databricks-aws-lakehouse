output "metastore_id" {
  value = local.metastore_id
}

output "catalogs" {
  value = { for k, c in databricks_catalog.zone : k => c.name }
}
