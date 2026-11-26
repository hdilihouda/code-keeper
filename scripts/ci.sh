#!/usr/bin/env bash
# Pipeline steps for one environment, run by .gitlab-ci.yml (and usable locally).
#
#   scripts/ci.sh init     <env>   terraform init (backend + providers) for every module
#   scripts/ci.sh validate         terraform fmt -check and validate, no AWS access needed
#   scripts/ci.sh plan     <env>   plan every module into plans/<env>/
#   scripts/ci.sh apply    <env>   apply the saved plans, in dependency order
#   scripts/ci.sh destroy  <env>   destroy every module, in reverse order
#
# The modules read each other's state, so a module can only be planned once
# the modules it depends on have been applied. On a fresh environment, plan
# marks such a module "deferred" and apply plans it right before applying it.
# apply also re-plans a module when a module it depends on changed in the
# same run, so it never applies a plan made against outdated outputs.
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
tf=$root/scripts/tf.sh

modules=(networking databases ecr messaging platform monitoring)
declare -A deps=(
  [networking]=""
  [databases]="networking"
  [ecr]=""
  [messaging]="networking ecr"
  [platform]="networking databases ecr messaging"
  [monitoring]="databases messaging platform"
)

log() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }

need_env() {
  case ${1:-} in
    staging | production) ;;
    *) echo "usage: scripts/ci.sh <init|plan|apply|destroy> <staging|production>" >&2; exit 1 ;;
  esac
}

need_aws() {
  if [ -z "${AWS_ACCESS_KEY_ID:-}" ] || [ -z "${AWS_SECRET_ACCESS_KEY:-}" ]; then
    echo "AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY are not set." >&2
    echo "In GitLab they are protected variables: only pipelines on protected branches get them." >&2
    exit 1
  fi
}

# True when the module has no outputs yet (never applied in this environment).
not_applied() {
  local out
  out=$("$tf" "$1" "$2" output -json 2>/dev/null) || return 0
  [ "$(tr -d '[:space:]' <<<"$out")" = "{}" ]
}

cmd_init() {
  need_env "$1"; need_aws
  for m in "${modules[@]}"; do
    log "init $1/$m"
    "$tf" "$1" "$m" init
  done
}

cmd_validate() {
  log "terraform fmt -check"
  terraform fmt -check -recursive -diff "$root"
  for m in "${modules[@]}"; do
    log "validate $m"
    TF_DATA_DIR=$root/.terraform/validate/$m terraform -chdir="$root/modules/$m" init -backend=false -input=false >/dev/null
    TF_DATA_DIR=$root/.terraform/validate/$m terraform -chdir="$root/modules/$m" validate
  done
}

cmd_plan() {
  local env=$1 dir=$root/plans/$1
  need_env "$env"; need_aws
  rm -rf "$dir"; mkdir -p "$dir"
  declare -A status=()
  for m in "${modules[@]}"; do
    local why=""
    for d in ${deps[$m]}; do
      if [ "${status[$d]}" = deferred ]; then why="$d is deferred"; break; fi
      # A plan made now would read $d's outputs before its changes are applied
      # (and fail on an output it is adding): plan it after $d is applied.
      if [ "${status[$d]}" = changes ]; then why="$d changes in this run"; break; fi
      if not_applied "$env" "$d"; then why="$d is not applied yet"; break; fi
    done
    if [ -n "$why" ]; then
      log "plan $env/$m: deferred ($why), it is planned during apply"
      status[$m]=deferred
    else
      log "plan $env/$m"
      local rc=0
      "$tf" "$env" "$m" plan -input=false -lock-timeout=5m -detailed-exitcode -out="$dir/$m.tfplan" || rc=$?
      case $rc in
        0) status[$m]=nochange ;;
        2) status[$m]=changes ;;
        *) exit "$rc" ;;
      esac
      "$tf" "$env" "$m" show -no-color "$dir/$m.tfplan" >"$dir/$m.txt"
    fi
    echo "${status[$m]}" >"$dir/$m.status"
  done
  log "plan summary ($env)"
  for m in "${modules[@]}"; do printf '  %-11s %s\n' "$m" "${status[$m]}"; done | tee "$dir/summary.txt"
}

cmd_apply() {
  local env=$1 dir=$root/plans/$1
  need_env "$env"; need_aws
  declare -A changed=()
  for m in "${modules[@]}"; do
    local st upstream=""
    st=$(cat "$dir/$m.status" 2>/dev/null || echo deferred)
    for d in ${deps[$m]}; do [ -n "${changed[$d]:-}" ] && upstream=$d && break; done

    if [ "$st" = changes ] && [ -z "$upstream" ]; then
      log "apply $env/$m (saved plan)"
      "$tf" "$env" "$m" apply -input=false -lock-timeout=5m "$dir/$m.tfplan"
      changed[$m]=1
    elif [ "$st" = nochange ] && [ -z "$upstream" ]; then
      log "apply $env/$m: no changes"
    else
      local reason="plan was $st"
      [ -n "$upstream" ] && reason="$upstream changed in this run"
      log "apply $env/$m: planning now ($reason)"
      local rc=0 plan=$dir/$m.apply.tfplan
      "$tf" "$env" "$m" plan -input=false -lock-timeout=5m -detailed-exitcode -out="$plan" || rc=$?
      case $rc in
        0) echo "no changes" ;;
        2) "$tf" "$env" "$m" apply -input=false -lock-timeout=5m "$plan"; changed[$m]=1 ;;
        *) exit "$rc" ;;
      esac
    fi
  done
}

cmd_destroy() {
  local env=$1
  need_env "$env"; need_aws
  for ((i = ${#modules[@]} - 1; i >= 0; i--)); do
    local m=${modules[$i]}
    if [ -z "$("$tf" "$env" "$m" state list 2>/dev/null)" ]; then
      log "destroy $env/$m: nothing to destroy"
      continue
    fi
    log "destroy $env/$m"
    "$tf" "$env" "$m" destroy -input=false -lock-timeout=5m -auto-approve
  done
}

case ${1:-} in
  init) cmd_init "${2:-}" ;;
  validate) cmd_validate ;;
  plan) cmd_plan "${2:-}" ;;
  apply) cmd_apply "${2:-}" ;;
  destroy) cmd_destroy "${2:-}" ;;
  *) sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
