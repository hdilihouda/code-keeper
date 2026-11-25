#!/usr/bin/env bash
# Builds images and pushes them to one environment's ECR repositories
# (the ecr module's outputs). Works with docker or podman.
#
#   scripts/push-images.sh <staging|production> [--src DIR] [--tag TAG] [image...]
#
#   scripts/push-images.sh staging rabbit-queue
#   scripts/push-images.sh production --tag v1.2 --src ~/code/code-keeper
#
# image   one or more of the repositories (api-gateway-app, inventory-app,
#         billing-app, rabbit-queue); default: all of them
# --src   checkout holding Dockerfiles/<image>/Dockerfile and srcs/
#         (default: $SRC_DIR, else ../code-keeper next to this repository)
# --tag   image tag (default: latest, which the task definitions use)
#
# Needs AWS credentials in the environment (they read the ECR state and log
# in to the registry). Uses the aws CLI if installed, else the amazon/aws-cli
# container.
set -euo pipefail

usage() { sed -n '2,17p' "$0" | sed 's/^# \{0,1\}//'; exit 1; }

root=$(cd "$(dirname "$0")/.." && pwd)
env=${1:-}
case $env in staging | production) shift ;; *) usage ;; esac

src=${SRC_DIR:-$root/../code-keeper}
tag=latest
images=()
while [ $# -gt 0 ]; do
  case $1 in
    --src) src=$2; shift 2 ;;
    --tag) tag=$2; shift 2 ;;
    -h | --help) usage ;;
    -*) echo "unknown option: $1" >&2; usage ;;
    *) images+=("$1"); shift ;;
  esac
done
src=$(cd "$src" && pwd)
[ -d "$src/Dockerfiles" ] || { echo "no Dockerfiles/ in $src (use --src)" >&2; exit 1; }

if [ -z "${AWS_ACCESS_KEY_ID:-}" ] && [ ! -f "$HOME/.aws/credentials" ]; then
  echo "No AWS credentials: export AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY first." >&2
  exit 1
fi

aws_cli() {
  if command -v aws >/dev/null; then
    aws "$@"
  else
    docker run --rm -i \
      -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY -e AWS_SESSION_TOKEN \
      -e AWS_DEFAULT_REGION -e AWS_PROFILE \
      -v "$HOME/.aws:/root/.aws:ro" \
      docker.io/amazon/aws-cli:2.22.35 "$@"
  fi
}

echo "Reading the $env ECR repositories..."
repos=$("$root/scripts/tf.sh" "$env" ecr output -json repository_urls)
registry=$("$root/scripts/tf.sh" "$env" ecr output -raw registry)
# <account>.dkr.ecr.<region>.amazonaws.com
region=$(cut -d. -f4 <<<"$registry")

if [ ${#images[@]} -eq 0 ]; then
  mapfile -t images < <(python3 -c 'import json,sys; print("\n".join(json.load(sys.stdin)))' <<<"$repos")
fi

# Plain single-platform images: Amazon Inspector can't scan an image index.
# Docker buildx adds a provenance attestation (an index) unless turned off;
# podman's default OCI format drops HEALTHCHECK, so it uses the docker format.
build_help=$(docker build --help 2>&1)
if grep -q -- '--provenance' <<<"$build_help"; then
  build_flags=(--provenance=false)
elif grep -q -- '--format' <<<"$build_help"; then
  build_flags=(--format docker)
else
  build_flags=()
fi

echo "Logging in to $registry..."
aws_cli ecr get-login-password --region "$region" |
  docker login --username AWS --password-stdin "$registry"

for image in "${images[@]}"; do
  url=$(python3 -c 'import json,sys; r=json.load(sys.stdin); print(r.get(sys.argv[1], ""))' "$image" <<<"$repos")
  [ -n "$url" ] || { echo "no $image repository in $env ECR" >&2; exit 1; }
  [ -f "$src/Dockerfiles/$image/Dockerfile" ] || { echo "no Dockerfiles/$image/Dockerfile in $src" >&2; exit 1; }
  echo
  echo "=== $image -> $url:$tag"
  # Fargate runs x86_64 tasks (runtime_platform in the task definitions).
  docker build --platform linux/amd64 "${build_flags[@]}" \
    -f "$src/Dockerfiles/$image/Dockerfile" -t "$url:$tag" "$src" </dev/null
  docker push "$url:$tag" </dev/null
done

echo
echo "Pushed to $env with tag '$tag': ${images[*]}"
