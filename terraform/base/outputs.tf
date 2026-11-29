output "private_bucket" {
  value = aws_s3_bucket.files["private"].bucket
}

output "public_bucket" {
  value = aws_s3_bucket.files["public"].bucket
}
