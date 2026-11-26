#!/bin/bash
# Prints one output of the infrastructure's platform module for one
# environment (app_url, cluster_name, test_user_secret_name, ...), read from
# the infrastructure repository checked out next to this one. Needs AWS
# credentials that can read the Terraform state.
#
# Usage:
#   scripts/platform-output.sh app_url                        (staging)
#   ENVIRONMENT=production scripts/platform-output.sh app_url
#   INFRA_DIR=~/src/infrastructure scripts/platform-output.sh cluster_name
set -euo pipefail
cd "$(dirname "$0")/.."

infra=${INFRA_DIR:-../infrastructure}
env=${ENVIRONMENT:-staging}

if [ ! -x "$infra/scripts/tf.sh" ]; then
  echo "infrastructure repository not found in $infra: clone it next to this one or set INFRA_DIR" >&2
  exit 1
fi
"$infra/scripts/tf.sh" "$env" platform output -raw "$1"
