# S3 backend shared by every module of the production environment.
# scripts/tf.sh adds the key: production/<module>/terraform.tfstate
bucket       = "code-keeper-tfstate-462803287743"
region       = "eu-north-1"
encrypt      = true
use_lockfile = true
