images         = ["api-gateway-app", "inventory-app", "billing-app", "rabbit-queue"]
images_to_keep = 5

# The registry scanning settings exist once per AWS account and region, so
# production manages them, with a filter that also covers staging's repositories.
manage_registry_scanning = true
scan_repository_filter   = "cloud-design-*"

# The AWS Organization this account belongs to denies inspector2:Enable
# (service control policy), so the scanning is ECR's basic scanning: every
# image is scanned when it is pushed (Trivy also scans it in the pipelines).
enhanced_scanning = false
