#!/usr/bin/env bash
# Runs terraform for one module of one environment.
#
#   scripts/tf.sh <staging|production> <module> <terraform command> [args...]
#   scripts/tf.sh staging networking plan -out=networking.tfplan
#   scripts/tf.sh production platform apply
#
# It points the S3 backend at <env>/<module>/terraform.tfstate, adds the
# environment's common.tfvars and <module>.tfvars to the commands that take
# variables, and keeps a separate .terraform directory per environment so
# staging and production never share a working directory.
set -euo pipefail

usage() { sed -n '2,7p' "$0" | sed 's/^# \{0,1\}//'; exit 1; }
[ $# -ge 3 ] || usage

env=$1 module=$2 cmd=$3
shift 3

root=$(cd "$(dirname "$0")/.." && pwd)
envdir=$root/environments/$env
moddir=$root/modules/$module
[ -f "$envdir/common.tfvars" ] || { echo "unknown environment: $env" >&2; exit 1; }
[ -f "$moddir/versions.tf" ]  || { echo "unknown module: $module" >&2; exit 1; }

export TF_DATA_DIR=$root/.terraform/$env/$module
export TF_IN_AUTOMATION=${TF_IN_AUTOMATION:-}

tf() { terraform -chdir="$moddir" "$@"; }

init() {
  tf init -input=false -reconfigure \
    -backend-config="$envdir/backend.hcl" \
    -backend-config="key=$env/$module/terraform.tfstate" "$@"
}

varfiles=(-var-file="$envdir/common.tfvars")
[ -f "$envdir/$module.tfvars" ] && varfiles+=(-var-file="$envdir/$module.tfvars")

case $cmd in
  init)
    init "$@" ;;
  plan|apply|destroy|import|refresh|console)
    [ -d "$TF_DATA_DIR" ] || init >/dev/null
    # A saved plan already holds its variables: `apply <planfile>` takes none.
    if [ "$cmd" = apply ] && [ $# -gt 0 ] && [ -f "$moddir/${!#}" -o -f "${!#}" ]; then
      tf apply "$@"
    else
      tf "$cmd" "${varfiles[@]}" "$@"
    fi ;;
  *)
    [ -d "$TF_DATA_DIR" ] || init >/dev/null
    tf "$cmd" "$@" ;;
esac
