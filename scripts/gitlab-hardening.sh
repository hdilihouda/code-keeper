#!/bin/bash
# Applies the security settings of Task 9 to the application projects of a
# GitLab instance, through its API:
#
#   - main is protected: nobody pushes to it, only Maintainers merge
#   - merge requests need a green pipeline and resolved discussions (and, on
#     GitLab Premium, one approval); the squash/force-push settings are safe
#   - the CI/CD variables are created MASKED and PROTECTED, with the AWS keys
#     scoped per environment (staging / production)
#
# Nothing secret is stored in this file: tokens and keys come from the
# environment of the person who runs it.
#
# Required:
#   GITLAB_URL     e.g. http://10.1.15.3:8929
#   GITLAB_TOKEN   personal access token of a project owner (scope: api)
# Optional:
#   GITLAB_NAMESPACE   group or user that owns the projects        (default: root)
#   PROJECTS           space-separated project names               (default: the 3 apps)
#   ECR_REGISTRY       <account>.dkr.ecr.<region>.amazonaws.com    -> variable ECR_REGISTRY
#   SNYK_TOKEN                                                      -> variable SNYK_TOKEN
#   RENOVATE_TOKEN     project access token for Renovate            -> variable RENOVATE_TOKEN
#   PUSH_KEY_ID / PUSH_KEY_SECRET            keys of the ci-ecr-push user     (scope: all environments)
#   STAGING_KEY_ID / STAGING_KEY_SECRET      keys of ci-deploy-staging        (scope: staging)
#   PRODUCTION_KEY_ID / PRODUCTION_KEY_SECRET keys of ci-deploy-production    (scope: production)
#   STAGING_CLUSTER / PRODUCTION_CLUSTER     ECS cluster names -> variable ECS_CLUSTER per environment
#   DRY_RUN=1          print what would be done, change nothing
#
# Usage:  GITLAB_URL=... GITLAB_TOKEN=... PUSH_KEY_ID=... scripts/gitlab-hardening.sh
set -euo pipefail

: "${GITLAB_URL:?set GITLAB_URL}"
[ "${DRY_RUN:-0}" = 1 ] || : "${GITLAB_TOKEN:?set GITLAB_TOKEN}"
NAMESPACE=${GITLAB_NAMESPACE:-root}
PROJECTS=${PROJECTS:-"inventory-app billing-app api-gateway-app"}
API="${GITLAB_URL%/}/api/v4"

urlencode() { python3 -c 'import sys,urllib.parse as u; print(u.quote(sys.argv[1], safe=""))' "$1"; }

# gl METHOD PATH [curl data args...]  -> prints the HTTP status code
gl() {
  local method=$1 path=$2; shift 2
  if [ "${DRY_RUN:-0}" = 1 ]; then
    echo "   [dry-run] $method $path $*" | sed -E 's/(value=)[^ ]+/\1***/' >&2
    echo 200; return 0
  fi
  curl -sS -o /dev/null -w '%{http_code}' -X "$method" -H "PRIVATE-TOKEN: $GITLAB_TOKEN" "$@" "$API$path"
}
ok() { case $1 in 2*|0) return 0;; *) return 1;; esac; }
report() { if ok "$2"; then echo "   ok   $1"; else echo "   FAIL $1 (HTTP $2)"; FAILED=1; fi; }
FAILED=0

# set_var PROJECT_ID KEY VALUE SCOPE MASKED PROTECTED  (creates, or updates if it exists)
set_var() {
  local pid=$1 key=$2 value=$3 scope=$4 masked=$5 protected=$6 code
  [ -n "$value" ] || return 0
  local args=(--data-urlencode "key=$key" --data-urlencode "value=$value" --data-urlencode "environment_scope=$scope"
              --data "masked=$masked" --data "protected=$protected" --data "raw=true")
  code=$(gl POST "/projects/$pid/variables" "${args[@]}")
  if [ "$code" = 400 ] || [ "$code" = 409 ]; then   # already there: update that scope
    code=$(gl PUT "/projects/$pid/variables/$key?filter%5Benvironment_scope%5D=$(urlencode "$scope")" "${args[@]}")
  fi
  report "variable $key [$scope] masked=$masked protected=$protected" "$code"
}

for name in $PROJECTS; do
  echo "== $NAMESPACE/$name"
  pid=
  if [ "${DRY_RUN:-0}" = 1 ]; then pid=PROJECT_ID; else
    pid=$(curl -sS -H "PRIVATE-TOKEN: $GITLAB_TOKEN" "$API/projects/$(urlencode "$NAMESPACE/$name")" |
          python3 -c 'import json,sys; print(json.load(sys.stdin).get("id",""))')
    [ -n "$pid" ] || { echo "   FAIL project not found"; FAILED=1; continue; }
  fi

  # --- 1. main: protected, merge requests only ---------------------------------
  protect=(--data name=main --data push_access_level=0 --data merge_access_level=40 --data allow_force_push=false)
  code=$(gl POST "/projects/$pid/protected_branches" "${protect[@]}")
  if [ "$code" = 409 ]; then    # already protected (maybe with weaker rules): replace the rule
    gl DELETE "/projects/$pid/protected_branches/main" >/dev/null
    code=$(gl POST "/projects/$pid/protected_branches" "${protect[@]}")
  fi
  report "main protected (push: no one, merge: Maintainers, no force push)" "$code"

  # --- 2. merge request rules ----------------------------------------------------
  code=$(gl PUT "/projects/$pid" \
         --data only_allow_merge_if_pipeline_succeeds=true \
         --data only_allow_merge_if_all_discussions_are_resolved=true \
         --data remove_source_branch_after_merge=true \
         --data merge_method=ff)
  report "merge needs a green pipeline + resolved discussions" "$code"
  # Required approval is a GitLab Premium feature: ignored (not an error) on CE.
  code=$(gl POST "/projects/$pid/approval_rules" --data name=Reviewer --data approvals_required=1)
  if ok "$code"; then echo "   ok   1 approval required"; else echo "   skip approval rule (GitLab Premium only; on CE the Maintainer who merges is the reviewer)"; fi

  # --- 3. CI/CD variables: masked + protected -----------------------------------
  # Protected = only exposed to pipelines on protected branches.
  # SNYK_TOKEN is masked but NOT protected: the scan also runs on merge requests.
  set_var "$pid" ECR_REGISTRY "${ECR_REGISTRY:-}" '*' false false
  set_var "$pid" SNYK_TOKEN "${SNYK_TOKEN:-}" '*' true false
  set_var "$pid" RENOVATE_TOKEN "${RENOVATE_TOKEN:-}" '*' true true
  # containerize has no environment, so it gets the push-only keys (scope *);
  # the deploy jobs run in a GitLab environment and get the more specific keys.
  set_var "$pid" AWS_ACCESS_KEY_ID "${PUSH_KEY_ID:-}" '*' true true
  set_var "$pid" AWS_SECRET_ACCESS_KEY "${PUSH_KEY_SECRET:-}" '*' true true
  set_var "$pid" AWS_ACCESS_KEY_ID "${STAGING_KEY_ID:-}" staging true true
  set_var "$pid" AWS_SECRET_ACCESS_KEY "${STAGING_KEY_SECRET:-}" staging true true
  set_var "$pid" AWS_ACCESS_KEY_ID "${PRODUCTION_KEY_ID:-}" production true true
  set_var "$pid" AWS_SECRET_ACCESS_KEY "${PRODUCTION_KEY_SECRET:-}" production true true
  set_var "$pid" ECS_CLUSTER "${STAGING_CLUSTER:-}" staging false true
  set_var "$pid" ECS_CLUSTER "${PRODUCTION_CLUSTER:-}" production false true
done

echo
if [ "$FAILED" = 0 ]; then echo "Done."; else echo "Done with errors (see FAIL lines)."; exit 1; fi
