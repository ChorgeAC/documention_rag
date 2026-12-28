"""Starts a one-off Fargate task that ingests a single document (event-driven, no always-on worker).

Best effort by design: the document row is already saved as 'uploaded', and the scheduled
`python -m worker.ingest --once` task picks up anything whose launch failed, so a problem here
must never fail the upload.
"""
import logging

import boto3

from app.config import settings

log = logging.getLogger("ingest_launcher")
_client = None


def enabled() -> bool:
    return bool(settings.ingest_run_cluster and settings.ingest_run_taskdef and settings.ingest_run_subnets)


def _csv(value: str) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


def _ecs():
    global _client
    if _client is None:
        kw = {"region_name": settings.aws_region}
        if settings.aws_access_key_id and settings.aws_secret_access_key:
            kw["aws_access_key_id"] = settings.aws_access_key_id
            kw["aws_secret_access_key"] = settings.aws_secret_access_key
        _client = boto3.client("ecs", **kw)
    return _client


def launch(doc_id: str) -> bool:
    """Run the worker image for one document. Returns True if ECS accepted the task."""
    if not enabled():
        log.warning("ingest launcher is OFF (INGEST_RUN_CLUSTER/TASKDEF/SUBNETS not all set): %s waits for the "
                    "scheduled sweeper or a manual `python -m worker.ingest --once`", doc_id)
        return False
    try:
        resp = _ecs().run_task(
            cluster=settings.ingest_run_cluster,
            taskDefinition=settings.ingest_run_taskdef,
            launchType="FARGATE",
            count=1,
            networkConfiguration={"awsvpcConfiguration": {
                "subnets": _csv(settings.ingest_run_subnets),
                "securityGroups": _csv(settings.ingest_run_security_groups),
                "assignPublicIp": "ENABLED" if settings.ingest_run_public_ip else "DISABLED",
            }},
            overrides={"containerOverrides": [{
                "name": settings.ingest_run_container,
                # --only-uploaded: a late/duplicate launch exits quietly instead of re-processing.
                "command": ["python", "-m", "worker.ingest", "--doc", doc_id, "--only-uploaded"],
            }]},
        )
        if resp.get("failures"):
            log.error("ECS refused to start ingest for %s: %s (sweeper will retry)", doc_id, resp["failures"])
            return False
        log.info("ingest task started for %s: %s", doc_id, [t.get("taskArn") for t in resp.get("tasks", [])])
        return True
    except Exception:  # noqa: BLE001 - see module docstring
        log.exception("could not start ingest task for %s (sweeper will retry)", doc_id)
        return False
