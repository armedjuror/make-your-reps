"""Small entry points other apps call, so they don't import integration internals."""


def after_workout(session):
    """A completed workout auto-uploads when the user turned on "Always save to Strava"."""
    from integrations.models import StravaConnection
    if session.strava_activity_id:
        return
    if StravaConnection.objects.filter(user_id=session.user_id, always_upload=True).exists():
        from integrations.tasks import enqueue, upload_workout_to_strava
        enqueue(upload_workout_to_strava, session.id)
