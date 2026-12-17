output "cross_account_role_arn" {
  value = aws_iam_role.cross_account.arn
}

output "instance_profile_arn" {
  value = aws_iam_instance_profile.this.arn
}

output "instance_profile_role_arn" {
  value = aws_iam_role.instance_profile.arn
}

output "unity_catalog_role_arn" {
  value = aws_iam_role.unity_catalog.arn
}
