# S3 backend shared by every module of the staging environment.
# scripts/tf.sh adds the key: staging/<module>/terraform.tfstate
bucket       = "code-keeper-tfstate-462803287743"
region       = "eu-north-1"
encrypt      = true
use_lockfile = true
