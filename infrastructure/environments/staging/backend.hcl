# S3 backend shared by every module of the staging environment.
# scripts/tf.sh adds the key: staging/<module>/terraform.tfstate
bucket       = "cloud-design-tfstate-008041477168"
region       = "eu-north-1"
encrypt      = true
use_lockfile = true
