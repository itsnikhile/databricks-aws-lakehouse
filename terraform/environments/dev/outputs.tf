output "workspace_url" {
  value = module.workspace.workspace_url
}

output "bronze_bucket" {
  value = module.s3.bronze_bucket_name
}

output "silver_bucket" {
  value = module.s3.silver_bucket_name
}

output "gold_bucket" {
  value = module.s3.gold_bucket_name
}

output "instance_profile_arn" {
  value = module.iam.instance_profile_arn
}
