output "group_names" {
  value = [
    databricks_group.data_engineers.display_name,
    databricks_group.data_analysts.display_name,
    databricks_group.ml_engineers.display_name,
  ]
}

output "etl_cluster_policy_id" {
  value = databricks_cluster_policy.etl.id
}
