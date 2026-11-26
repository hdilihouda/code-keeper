# Image registry module (Task 6)

Creates the private ECR repositories that every ECS task pulls its image
from. It has no dependencies, so it is applied before anything that runs a
container, and the images are pushed right after.

## What this creates

- 4 ECR repositories: `cloud-design/api-gateway-app`, `cloud-design/inventory-app`,
  `cloud-design/billing-app`, `cloud-design/rabbit-queue` (the databases run
  on RDS, so they have no image)
- Amazon Inspector enabled for ECR, with enhanced continuous scanning on
  the `cloud-design/*` repositories: every pushed image is scanned, and
  re-checked whenever a new vulnerability affecting it is published.
  In an account where Inspector cannot be turned on (for example an AWS
  Organizations policy denying `inspector2:Enable`), set
  `enhanced_scanning = false`: the images are then scanned once at push
  time by ECR's basic scanning
- A lifecycle policy per repository that keeps only the 5 most recent images

## Usage

The infrastructure pipeline applies this module with the others of the same
environment, in dependency order (`scripts/ci.sh`). By hand, from the
repository root:

```bash
scripts/tf.sh staging ecr plan
scripts/tf.sh staging ecr apply
```

Its variables are in `environments/<env>/common.tfvars` and
`environments/<env>/ecr.tfvars`.

The images are pushed by the pipelines: each application's `containerize`
job pushes its image, and the infrastructure pipeline's `broker-image:<env>`
jobs push `rabbit-queue`. By hand (for example on a fresh environment):

```bash
scripts/push-images.sh staging rabbit-queue
```

## Outputs

- `repository_urls`: map of image name to repository URL, read by
  the platform module to build the task definitions' image URIs
- `registry`: registry host used by `docker login`
- `rabbit_queue_image`: read by the messaging module as its container image

## Viewing scan results

```bash
# Findings for one image
aws ecr describe-image-scan-findings --repository-name cloud-design/api-gateway-app \
  --image-id imageTag=latest --query 'imageScanFindings.findingSeverityCounts'

# All findings for the project's images, most severe first
aws inspector2 list-findings --sort-criteria field=SEVERITY,sortOrder=DESC \
  --filter-criteria '{"ecrImageRepositoryName":[{"comparison":"PREFIX","value":"cloud-design/"}]}' \
  --query 'findings[].[severity,title]' --output table
```

The Inspector console (**Findings → By container image**) shows the same
results.

## Design notes

- `force_delete = true` so `terraform destroy` works even when the
  repositories still hold images; this project is torn down after testing.
- Tags are mutable so `:latest` can be re-pushed during development. Pushing
  a unique tag (e.g. the git commit) and setting `image_tag` in the platform
  module is the way to get repeatable deployments.
