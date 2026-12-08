# State in the second AWS bucket, the one of the CI-applied layers (ADR-0032, ADR-0067). The
# bucket name is private: it comes from a partial configuration outside the repository,
#   tofu init -backend-config="$HOME/akasha-private/l2.s3.tfbackend"
# (bucket, key = "l2/terraform.tfstate", region, use_lockfile = true), and the credentials
# from AWS_PROFILE=akasha-l0 (`aws login`, policy akasha-ci-state).
terraform {
  backend "s3" {}
}
