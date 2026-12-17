output "bronze_bucket_name" {
  value = aws_s3_bucket.zone["bronze"].bucket
}

output "silver_bucket_name" {
  value = aws_s3_bucket.zone["silver"].bucket
}

output "gold_bucket_name" {
  value = aws_s3_bucket.zone["gold"].bucket
}

output "unity_catalog_bucket_name" {
  value = aws_s3_bucket.zone["uc"].bucket
}

output "workspace_bucket_name" {
  value = aws_s3_bucket.workspace_root.bucket
}

output "kms_key_arn" {
  value = aws_kms_key.datalake.arn
}
