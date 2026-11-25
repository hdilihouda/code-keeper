# S3 backend shared by every module of the production environment.
# scripts/tf.sh adds the key: production/<module>/terraform.tfstate
bucket       = "cloud-design-tfstate-008041477168"
region       = "eu-north-1"
encrypt      = true
use_lockfile = true
