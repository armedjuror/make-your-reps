import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(autoretry_for=(Exception,), retry_backoff=30, max_retries=3)
def process_strava_event(event):
    from integrations.strava import handle_event
    return handle_event(event)


@shared_task(autoretry_for=(Exception,), retry_backoff=60, max_retries=3)
def upload_workout_to_strava(session_id):
    from fitness.models import WorkoutSession
    from integrations.strava import StravaError, upload_workout
    session = WorkoutSession.objects.filter(id=session_id).first()
    if not session or session.strava_activity_id:
        return None
    try:
        return upload_workout(session)
    except StravaError as e:   # not connected / no write scope: nothing to retry
        logger.info('Strava auto-upload skipped for session %s: %s', session_id, e)
        return None


def enqueue(task, *args, countdown=0):
    """Queue on Celery; if the broker is down, run inline so nothing is lost."""
    try:
        return task.apply_async(args=args, countdown=countdown)
    except Exception:
        logger.warning('Celery unavailable, running %s inline', task.name, exc_info=True)
        try:
            return task.run(*args)
        except Exception:
            logger.exception('%s failed inline', task.name)
