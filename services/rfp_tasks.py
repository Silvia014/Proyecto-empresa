"""Run RFP intake in the existing Celery worker."""

import logging

from celery.exceptions import SoftTimeLimitExceeded
from pypdf.errors import PdfReadError

from data.pipelines.rfp_intake.graph import run_intake
from data.pipelines.rfp_intake.storage import claim, finish, stored_path
from services.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(bind=True, name="services.rfp_tasks.process_rfp", max_retries=36)
def process_rfp(self, ticket_id, job_id):
    from services.api.app.database import engine

    try:
        action, attempt = claim(engine, ticket_id, job_id)
    except Exception as exc:
        logger.exception("RFP ticket claim failed ticket_id=%s", ticket_id)
        raise self.retry(exc=exc, countdown=30)
    if action == "leased":
        raise self.retry(countdown=30)
    if action == "ignore":
        return
    try:
        result = run_intake(ticket_id, stored_path(ticket_id))
        finish(engine, ticket_id, job_id, attempt, result=result)
    except (PdfReadError, ValueError, FileNotFoundError):
        finish(engine, ticket_id, job_id, attempt, error="The PDF could not be processed. Check that it is readable, unencrypted, and has selectable text.")
    except Exception as failure:
        logger.exception("RFP intake failed ticket_id=%s", ticket_id)
        try:
            retry = finish(engine, ticket_id, job_id, attempt,
                error="Processing exceeded its time limit." if isinstance(failure, SoftTimeLimitExceeded)
                else "Processing interrupted. No completed handoff was published.", retry=True)
        except Exception as exc:
            logger.exception("RFP job state could not be updated ticket_id=%s", ticket_id)
            raise self.retry(exc=exc, countdown=30)
        if retry:
            raise self.retry(countdown=30)
