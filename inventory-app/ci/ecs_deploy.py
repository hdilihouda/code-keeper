#!/usr/bin/env python3
"""Zero-downtime rolling deploy of one image to one ECS service.

  1. read the newest revision of the service's task definition family (it has
     the latest configuration from Terraform)
  2. register a new revision of it, identical except for the image
  3. point the service at the new revision (rolling update: the old tasks keep
     serving until the new ones are RUNNING and healthy)
  4. wait until the deployment finishes; fail the job if ECS rolled it back

Usage:  ecs_deploy.py --cluster C --service S --container NAME --image URI

AWS credentials/region come from the usual AWS_* environment variables.
"""
import argparse
import sys
import time

import boto3

# Fields returned by describe-task-definition that register-task-definition rejects.
READ_ONLY_FIELDS = (
    "taskDefinitionArn",
    "revision",
    "status",
    "requiresAttributes",
    "compatibilities",
    "registeredAt",
    "registeredBy",
    "deregisteredAt",
)


def new_task_definition(task_definition, container, image):
    """Copy of `task_definition` with `container` running `image`."""
    spec = {k: v for k, v in task_definition.items() if k not in READ_ONLY_FIELDS}
    names = [c["name"] for c in spec["containerDefinitions"]]
    if container not in names:
        raise SystemExit(f"Container '{container}' not in task definition (found: {names})")
    for c in spec["containerDefinitions"]:
        if c["name"] == container:
            c["image"] = image
    return spec


def wait_for_rollout(ecs, cluster, service, new_task_definition_arn, timeout=900, poll=10):
    """Block until the deployment of `new_task_definition_arn` is COMPLETED.

    Returns True on success, False if ECS marked it FAILED (circuit breaker
    already rolled the service back) or the timeout expired.
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        svc = ecs.describe_services(cluster=cluster, services=[service])["services"][0]
        deployment = next(
            (d for d in svc["deployments"] if d["taskDefinition"] == new_task_definition_arn), None
        )
        if deployment is None:  # replaced by a newer deployment or rolled back
            return False
        state = deployment.get("rolloutState")
        print(
            f"  rollout={state} running={deployment['runningCount']}/{deployment['desiredCount']} "
            f"pending={deployment['pendingCount']}",
            flush=True,
        )
        if state == "COMPLETED":
            return True
        if state == "FAILED":
            print(f"Deployment failed: {deployment.get('rolloutStateReason')}", file=sys.stderr)
            return False
        time.sleep(poll)
    print("Timed out waiting for the deployment", file=sys.stderr)
    return False


def deploy(ecs, cluster, service, container, image, timeout=900, poll=10):
    svc = ecs.describe_services(cluster=cluster, services=[service])
    if not svc["services"] or svc["services"][0]["status"] != "ACTIVE":
        raise SystemExit(f"Service {service} not found/active in cluster {cluster}")
    current_arn = svc["services"][0]["taskDefinition"]
    current = ecs.describe_task_definition(taskDefinition=current_arn)["taskDefinition"]
    print(f"Current task definition: {current_arn}")

    # Start from the family's newest revision, not the one the service runs:
    # when the infrastructure changes the task definition (a database host, a
    # secret, an environment variable), Terraform registers a new revision but
    # does not touch the service, so this deployment picks the change up.
    latest = ecs.describe_task_definition(taskDefinition=current["family"])["taskDefinition"]
    if latest["taskDefinitionArn"] != current_arn:
        print(f"Newer configuration in {latest['taskDefinitionArn']}: deploying from it")

    registered = ecs.register_task_definition(**new_task_definition(latest, container, image))
    new_arn = registered["taskDefinition"]["taskDefinitionArn"]
    print(f"Registered {new_arn} with image {image}")

    # Rolling update without capacity loss: start new tasks first (up to 200 %),
    # never go below the desired count (100 %). The circuit breaker rolls back
    # automatically when the new tasks keep failing their health checks.
    ecs.update_service(
        cluster=cluster,
        service=service,
        taskDefinition=new_arn,
        deploymentConfiguration={
            "minimumHealthyPercent": 100,
            "maximumPercent": 200,
            "deploymentCircuitBreaker": {"enable": True, "rollback": True},
        },
    )
    print(f"Deploying {service} on {cluster}...")
    if not wait_for_rollout(ecs, cluster, service, new_arn, timeout, poll):
        return False
    print(f"{service} is stable on {image}")
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cluster", required=True)
    parser.add_argument("--service", required=True)
    parser.add_argument("--container", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--timeout", type=int, default=900)
    args = parser.parse_args()

    ecs = boto3.client("ecs")
    ok = deploy(ecs, args.cluster, args.service, args.container, args.image, args.timeout)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
