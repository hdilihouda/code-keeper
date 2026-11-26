# Databases module (Task 2)

Provisions `inventory-db` and `billing-db` as separate RDS PostgreSQL
instances, both private and encrypted.

## What this creates

- 1 DB subnet group, pinned to the private subnets from the networking module
- 2 RDS PostgreSQL instances (`inventory-db`, `billing-db`), each:
  - `db.t4g.micro`, 20 GB storage, encrypted at rest
  - not publicly accessible, reachable only from the `app` security group on 5432
  - a random-generated master password
- 2 Secrets Manager secrets (one per DB) holding username/password/dbname as JSON

## Dependency on the networking module

This module reads the networking module's state of the same environment
(`terraform_remote_state`) to get the VPC's private subnet IDs and the DB
security group ID, so networking must be applied first. `scripts/ci.sh`
applies the modules in that order; on a fresh environment it plans this one
only once networking is applied.

## Usage

The infrastructure pipeline applies this module with the others of the same
environment, in dependency order (`scripts/ci.sh`). By hand, from the
repository root:

```bash
scripts/tf.sh staging databases plan
scripts/tf.sh staging databases apply
```

Its variables are in `environments/<env>/common.tfvars` and
`environments/<env>/databases.tfvars`.

## Reading the generated credentials

```bash
aws secretsmanager get-secret-value \
  --secret-id cloud-design/inventory-db \
  --query SecretString --output text
```

## Design notes

- Two separate instances rather than one shared instance: simpler Terraform
  (no manual "create a second database inside the instance" step), and keeps
  `inventory-db`/`billing-db` cleanly isolated per microservice. Costs
  slightly more than one shared instance, but both are the cheapest instance
  class available, so the difference is negligible for this project's scale.
- `skip_final_snapshot = true` and `deletion_protection = false` make
  `terraform destroy` painless during development/testing. Turn both around
  before treating any data here as real.
- `multi_az = false` by default to keep cost down; flip to `true` for a
  standby replica if you want to demonstrate the availability requirement.
