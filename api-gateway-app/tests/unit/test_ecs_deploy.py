"""Unit tests for ci/ecs_deploy.py (no AWS: boto3 client is mocked)."""
import os
import sys
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "ci"))
import ecs_deploy  # noqa: E402

OLD = "arn:aws:ecs:r:1:task-definition/x:1"
NEW = "arn:aws:ecs:r:1:task-definition/x:2"


def task_def():
    return {
        "taskDefinitionArn": OLD, "revision": 1, "status": "ACTIVE", "requiresAttributes": [],
        "compatibilities": ["FARGATE"], "registeredAt": 1, "registeredBy": "me", "family": "x",
        "cpu": "256", "containerDefinitions": [
            {"name": "app", "image": "old:1"}, {"name": "sidecar", "image": "side:1"}],
    }


def test_new_task_definition_swaps_only_target_image_and_drops_read_only_fields():
    spec = ecs_deploy.new_task_definition(task_def(), "app", "new:2")
    assert [c["image"] for c in spec["containerDefinitions"]] == ["new:2", "side:1"]
    for field in ecs_deploy.READ_ONLY_FIELDS:
        assert field not in spec
    assert spec["family"] == "x" and spec["cpu"] == "256"


def test_unknown_container_is_an_error():
    with pytest.raises(SystemExit):
        ecs_deploy.new_task_definition(task_def(), "nope", "i")


def service(deployments, status="ACTIVE", td=OLD):
    return {"services": [{"status": status, "taskDefinition": td, "deployments": deployments}]}


def dep(state, td=NEW):
    return {"taskDefinition": td, "rolloutState": state, "runningCount": 2, "desiredCount": 2, "pendingCount": 0}


def fake_ecs(*describe_results):
    ecs = MagicMock()
    ecs.describe_services.side_effect = list(describe_results)
    ecs.describe_task_definition.return_value = {"taskDefinition": task_def()}
    ecs.register_task_definition.return_value = {"taskDefinition": {"taskDefinitionArn": NEW}}
    return ecs


def test_successful_rolling_deploy():
    ecs = fake_ecs(service([]), service([dep("IN_PROGRESS")]), service([dep("COMPLETED")]))
    assert ecs_deploy.deploy(ecs, "c", "s", "app", "new:2", timeout=5, poll=0) is True
    kw = ecs.update_service.call_args.kwargs
    assert kw["taskDefinition"] == NEW
    cfg = kw["deploymentConfiguration"]
    assert cfg["minimumHealthyPercent"] == 100 and cfg["maximumPercent"] == 200
    assert cfg["deploymentCircuitBreaker"] == {"enable": True, "rollback": True}


def test_failed_rollout_fails_the_job():
    ecs = fake_ecs(service([]), service([dep("FAILED")]))
    assert ecs_deploy.deploy(ecs, "c", "s", "app", "new:2", timeout=5, poll=0) is False


def test_rolled_back_deployment_disappearing_fails_the_job():
    ecs = fake_ecs(service([]), service([dep("COMPLETED", td=OLD)]))
    assert ecs_deploy.deploy(ecs, "c", "s", "app", "new:2", timeout=5, poll=0) is False


def test_inactive_service_is_an_error():
    ecs = fake_ecs(service([], status="INACTIVE"))
    with pytest.raises(SystemExit):
        ecs_deploy.deploy(ecs, "c", "s", "app", "i")
    ecs.register_task_definition.assert_not_called()


def test_deploys_from_the_newest_revision_of_the_family():
    newer = task_def()
    newer["taskDefinitionArn"] = "arn:aws:ecs:eu-north-1:1:task-definition/x:9"
    newer["containerDefinitions"][0]["environment"] = [{"name": "DB_HOST", "value": "new-host"}]
    ecs = fake_ecs(service([]), service([dep("COMPLETED")]))
    ecs.describe_task_definition.side_effect = [{"taskDefinition": task_def()}, {"taskDefinition": newer}]

    assert ecs_deploy.deploy(ecs, "c", "s", "app", "new:2", timeout=5, poll=0) is True

    assert ecs.describe_task_definition.call_args_list[1].kwargs == {"taskDefinition": "x"}
    registered = ecs.register_task_definition.call_args.kwargs["containerDefinitions"][0]
    assert registered["environment"] == [{"name": "DB_HOST", "value": "new-host"}]
    assert registered["image"] == "new:2"
