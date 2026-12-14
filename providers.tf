provider "aws" {
  region = var.region

  default_tags {
    tags = local.common_tags
  }
}

# Health のグローバルイベントと Cost Anomaly は us-east-1 にのみ配信されるため、転送ルール用に使う
provider "aws" {
  alias  = "us_east_1"
  region = "us-east-1"

  default_tags {
    tags = local.common_tags
  }
}
