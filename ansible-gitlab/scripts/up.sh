#!/usr/bin/env bash
# Builds the cloud setup: the GitLab host on EC2 (terraform/), GitLab and its
# runners on it (deploy-gitlab.yml), and optionally both AWS environments
# (the infrastructure repository).
#
#   scripts/up.sh             EC2 host + GitLab + runners
#   scripts/up.sh --infra     ... + staging and production (infrastructure/scripts/ci.sh)
#
#   --no-restore   do not restore the latest backup from ~/gitlab-backups
#   --yes          do not ask before terraform apply
#
# Safe to run again: it only creates what is missing. A backup is only
# restored on a NEW host (one without GitLab yet), never over a running one.
#
# Needs: AWS administrator credentials in the environment (the pipeline user
# cannot create EC2 instances), terraform, ansible-playbook (~/ansible-venv).
# The playbook sets the GitLab CI/CD variables from the environment too:
# export AWS_ACCESS_KEY_ID ... of the PIPELINE user before the playbook step
# if they changed (a restore brings the old ones back anyway).
#
# ALLOWED_CIDRS="1.2.3.4/32,5.6.7.8/32" adds networks to the ones already
# allowed to reach GitLab (your current IP is always added).
set -euo pipefail

usage() { sed -n '2,23p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }

with_infra=false restore=true yes=false
for arg in "$@"; do
  case $arg in
    --infra) with_infra=true ;;
    --no-restore) restore=false ;;
    --yes) yes=true ;;
    -h | --help) usage ;;
    *) echo "unknown option: $arg" >&2; usage 1 ;;
  esac
done

root=$(cd "$(dirname "$0")/.." && pwd)
infra=${INFRA_DIR:-$root/../infrastructure}
playbook=${ANSIBLE_PLAYBOOK:-$HOME/ansible-venv/bin/ansible-playbook}
key=$HOME/.ssh/gitlab-ec2
export PATH=$HOME/.local/bin:$PATH

step() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
die() { printf '\033[1;31m%s\033[0m\n' "$*" >&2; exit 1; }

command -v terraform >/dev/null || die "terraform not found (install it, or put it in ~/.local/bin)"
[ -x "$playbook" ] || die "ansible-playbook not found at $playbook (python3 -m venv ~/ansible-venv && ~/ansible-venv/bin/pip install -r requirements.txt)"
[ -n "${AWS_ACCESS_KEY_ID:-}" ] || [ -f "$HOME/.aws/credentials" ] || die "no AWS credentials: export an administrator's AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY"
if $with_infra; then
  [ -x "$infra/scripts/ci.sh" ] || die "infrastructure repository not found at $infra (set INFRA_DIR)"
  [ -n "${TF_VAR_alert_email:-}" ] || die "--infra needs TF_VAR_alert_email (the monitoring alarms' email)"
fi

tf() { terraform -chdir="$root/terraform" "$@"; }

step "Terraform: the GitLab host"
tf init -input=false -backend-config=backend.hcl >/dev/null
existing=$(tf state list 2>/dev/null | wc -l)

# The SSH key: a host created by someone else only knows their key.
if [ ! -f "$key" ]; then
  [ "$existing" -eq 0 ] || die "The host already exists but $key is missing: copy the key (and $key.pub) from whoever created it."
  ssh-keygen -q -t ed25519 -N "" -f "$key" -C "code-keeper-gitlab"
  echo "created $key"
fi

# Allowed networks: the current ones + this machine's IP + ALLOWED_CIDRS.
my_ip=$(curl -fsS https://checkip.amazonaws.com | tr -d '[:space:]')
current=$(tf output -json allowed_cidrs 2>/dev/null || echo '[]')
cidrs=$(python3 -c '
import json, sys
current, mine, extra = json.loads(sys.argv[1]), sys.argv[2], sys.argv[3]
wanted = current + [mine + "/32"] + [c.strip() for c in extra.split(",") if c.strip()]
print(json.dumps(list(dict.fromkeys(wanted))))' "$current" "$my_ip" "${ALLOWED_CIDRS:-}")
echo "networks allowed to reach GitLab: $cidrs"

apply_args=(-input=false -var "allowed_cidrs=$cidrs")
$yes && apply_args+=(-auto-approve)
tf apply "${apply_args[@]}"
ip=$(tf output -raw public_ip)

step "Waiting for SSH on $ip"
for _ in $(seq 1 30); do
  ssh -i "$key" -o BatchMode=yes -o ConnectTimeout=5 -o StrictHostKeyChecking=accept-new "ubuntu@$ip" true 2>/dev/null && break
  sleep 10
done
ssh -i "$key" -o BatchMode=yes -o ConnectTimeout=5 "ubuntu@$ip" true || die "no SSH to ubuntu@$ip after 5 minutes"

# Restore only on a host without GitLab yet: never overwrite a running one.
restore_args=()
if $restore; then
  backup=$(ls -t "$HOME"/gitlab-backups/*_gitlab_backup.tar 2>/dev/null | head -1 || true)
  if [ -z "$backup" ]; then
    echo "no backup in ~/gitlab-backups: a new, empty GitLab"
  elif ssh -i "$key" -o BatchMode=yes "ubuntu@$ip" test -d gitlab-docker/data; then
    echo "GitLab already runs on $ip: not restoring $backup over it"
  else
    echo "new host: restoring $(basename "$backup")"
    restore_args=(-e "gitlab_restore_backup=$backup" -e "gitlab_restore_secrets=$HOME/gitlab-backups/gitlab-secrets.json")
  fi
fi

step "Ansible: GitLab and the runners"
(cd "$root" && "$playbook" -i inventory.ec2.ini deploy-gitlab.yml "${restore_args[@]}")

if $with_infra; then
  for env in staging production; do
    step "Infrastructure: $env"
    "$infra/scripts/ci.sh" plan "$env"
    "$infra/scripts/ci.sh" apply "$env"
  done
fi

step "Done"
cat <<EOF
GitLab:  http://$ip:8929
SSH:     ssh -i $key ubuntu@$ip
EOF
if $with_infra; then
  cat <<EOF
Environments are up. Their applications need their images: in GitLab, run a
pipeline on main in inventory-app, billing-app and api-gateway-app
(Build > Pipelines > Run pipeline), then approve production in each.
EOF
else
  echo "Environments: run the infrastructure pipeline on main (or scripts/up.sh --infra), then the applications' pipelines."
fi
