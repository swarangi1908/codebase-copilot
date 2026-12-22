import uuid

from celery import Celery
from copilot_core.config import get_settings

from copilot_worker.indexing import run_index_job

app = Celery("copilot_worker", broker=get_settings().redis_url)
app.conf.update(
    task_ignore_result=True,  # job state lives in PostgreSQL
    # If a worker dies mid-job, hand the job to another one instead of losing it.
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
)


@app.task(name="index_repo")  # type: ignore[untyped-decorator]
def index_repo(job_id: str) -> None:
    run_index_job(uuid.UUID(job_id))
