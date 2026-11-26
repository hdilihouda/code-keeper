images         = ["api-gateway-app", "inventory-app", "billing-app", "rabbit-queue"]
images_to_keep = 5

# The registry scanning settings exist once per AWS account and region:
# production manages them for both environments.
manage_registry_scanning = false
