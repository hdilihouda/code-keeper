#!/usr/bin/env bash
# Tears the cloud setup down so it stops costing money:
#   1. backs up GitLab to ~/gitlab-backups (scripts/up.sh restores it later)
#   2. destroys production, then staging (infrastructure/scripts/ci.sh)
#   3. destroys the GitLab host (terraform/)
#
#   scripts/down.sh                  all of it
#   scripts/down.sh --keep-gitlab    only the environments (GitLab keeps running)
#   scripts/down.sh --keep-infra     only GitLab (backup + host)
#   --no-backup                      skip the GitLab backup (its data is lost!)
#
# Asks you to type "destroy" first. Kept: the S3 state bucket, the IAM
# users, ~/gitlab-backups. Lost: the databases' data, the images in ECR
# (the pipelines rebuild them).
#
# Needs: AWS administrator credentials in the environment, terraform,
# ansible-playbook (~/ansible-venv), the host's SSH key (~/.ssh/gitlab-ec2).
set -euo pipefail

usage() { sed -n '2,17p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }

keep_gitlab=false keep_infra=false backup=true
for arg in "$@"; do
  case $arg in
    --keep-gitlab) keep_gitlab=true ;;
    --keep-infra) keep_infra=true ;;
    --no-backup) backup=false ;;
    -h | --help) usage ;;
    *) echo "unknown option: $arg" >&2; usage 1 ;;
  esac
done
$keep_gitlab && $keep_infra && { echo "nothing to do"; exit 0; }

root=$(cd "$(dirname "$0")/.." && pwd)
infra=${INFRA_DIR:-$root/../infrastructure}
playbook=${ANSIBLE_PLAYBOOK:-$HOME/ansible-venv/bin/ansible-playbook}
export PATH=$HOME/.local/bin:$PATH

step() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
die() { printf '\033[1;31m%s\033[0m\n' "$*" >&2; exit 1; }

command -v terraform >/dev/null || die "terraform not found"
[ -n "${AWS_ACCESS_KEY_ID:-}" ] || [ -f "$HOME/.aws/credentials" ] || die "no AWS credentials: export an administrator's AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY"
$keep_infra || [ -x "$infra/scripts/ci.sh" ] || die "infrastructure repository not found at $infra (set INFRA_DIR)"
if ! $keep_gitlab && $backup; then
  [ -x "$playbook" ] || die "ansible-playbook not found at $playbook"
  [ -f "$root/inventory.ec2.ini" ] || die "inventory.ec2.ini missing: run 'terraform -chdir=terraform apply' once (it writes it) or copy it"
fi

echo "This will destroy:"
$keep_infra || echo "  - production and staging (ECS, databases with their data, load balancers, ECR images, ...)"
$keep_gitlab || echo "  - the GitLab host on EC2$($backup && echo " (after a backup to ~/gitlab-backups)")"
read -r -p 'Type "destroy" to continue: ' answer
[ "$answer" = destroy ] || die "cancelled"

if ! $keep_gitlab && $backup; then
  step "Backing up GitLab"
  (cd "$root" && "$playbook" -i inventory.ec2.ini backup-gitlab.yml)
fi

if ! $keep_infra; then
  # destroy needs every variable of the monitoring module, not its value
  export TF_VAR_alert_email=${TF_VAR_alert_email:-destroy@example.invalid}
  for env in production staging; do
    step "Destroying $env"
    "$infra/scripts/ci.sh" destroy "$env"
  done
fi

if ! $keep_gitlab; then
  step "Destroying the GitLab host"
  terraform -chdir="$root/terraform" init -input=false -backend-config=backend.hcl >/dev/null
  cidrs=$(terraform -chdir="$root/terraform" output -json allowed_cidrs 2>/dev/null || echo '[]')
  terraform -chdir="$root/terraform" destroy -input=false -auto-approve -var "allowed_cidrs=$cidrs"
fi

step "Done"
echo "Kept: the S3 state bucket, the IAM users, ~/gitlab-backups."
$keep_gitlab || echo "Rebuild later with scripts/up.sh (it restores the latest backup)."
