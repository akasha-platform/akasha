# State in the bucket of the CI-applied layers, next to L2's (ADR-0032, ADR-0067). The bucket
# name is private: it comes from a partial configuration outside the repository,
#   tofu init -backend-config="$HOME/akasha-private/l3.s3.tfbackend"
# (bucket, key = "l3/terraform.tfstate", region, use_lockfile = true), and the credentials
# from AWS_PROFILE=akasha-l0 (`aws login`, policy akasha-ci-state).
terraform {
  backend "s3" {}
}
