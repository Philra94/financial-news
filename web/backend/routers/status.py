from __future__ import annotations

from fastapi import APIRouter

from agents.config import load_pipeline_status
from agents.pipeline import list_pipeline_jobs, worker_is_running
from agents.researcher import list_jobs
from agents.scheduled_report import read_morning_run

router = APIRouter(prefix="/api/status", tags=["status"])


@router.get("")
def get_status() -> dict:
    pipeline_status = load_pipeline_status()
    pipeline_status.worker_running = worker_is_running()
    if not pipeline_status.worker_running:
        pipeline_status.active_pipeline_job_id = None
    jobs = list_jobs()
    pipeline_jobs = list_pipeline_jobs()
    morning = read_morning_run()
    return {
        "pipeline": pipeline_status.model_dump(mode="json"),
        "morning_run": morning.model_dump(mode="json") if morning else None,
        "manual_runs": {
            "queued": sum(1 for job in pipeline_jobs if job.status == "queued"),
            "running": sum(1 for job in pipeline_jobs if job.status == "running"),
            "completed": sum(1 for job in pipeline_jobs if job.status == "completed"),
            "failed": sum(1 for job in pipeline_jobs if job.status == "failed"),
            "latest": pipeline_jobs[0].model_dump(mode="json") if pipeline_jobs else None,
        },
        "jobs": {
            "queued": sum(1 for job in jobs if job.status == "queued"),
            "researching": sum(1 for job in jobs if job.status == "researching"),
            "completed": sum(1 for job in jobs if job.status == "completed"),
            "failed": sum(1 for job in jobs if job.status == "failed"),
        },
    }
