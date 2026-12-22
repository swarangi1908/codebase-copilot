import uuid

from celery import Celery
from copilot_core.config import get_settings


def enqueue_index_job(job_id: uuid.UUID) -> None:
    """Queue a job by task name, so the API never has to import worker code."""
    app = Celery(broker=get_settings().redis_url)
    app.conf.broker_transport_options = {"socket_connect_timeout": 3}
    with app:
        app.send_task("index_repo", args=[str(job_id)], retry=False)
