terraform {
  required_version = ">= 1.5"

  required_providers {
    # hashicorp/aws の aws_dynamodb_table はベクトルインデックスに未対応
    # (https://github.com/hashicorp/terraform-provider-aws/issues/49350)。
    # CloudFormation のスキーマから生成される awscc は VectorIndexes に対応している。
    awscc = {
      source  = "hashicorp/awscc"
      version = "~> 1.112"
    }
  }
}

# 認証情報とリージョンは環境変数（AWS_PROFILE, AWS_REGION）から読む
provider "awscc" {}
