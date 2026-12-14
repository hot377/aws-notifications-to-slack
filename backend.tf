# S3 backend（部分設定）。バケット名などは backend.hcl で渡す:
#   terraform init -backend-config=backend.hcl
terraform {
  backend "s3" {}
}
