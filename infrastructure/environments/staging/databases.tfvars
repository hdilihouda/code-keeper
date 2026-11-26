engine_version    = "16.15"
instance_class    = "db.t4g.micro"
allocated_storage = 20

backup_retention_period = 1 # AWS Free Tier accounts must use 1 (FreeTierRestrictionError above that)
multi_az                = false

inventory_db_name = "movies_db"
billing_db_name   = "billing_db"
db_username       = "appuser"
