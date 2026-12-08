"""Strava endpoints: connect (OAuth), status + mapping, webhook, upload."""
import json
import logging

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.views.decorators.csrf import csrf_exempt
from rest_framework import status as http
from rest_framework.views import APIView

from board.day_views import auth, fail, ok
from integrations import strava
from integrations.strava import StravaError

logger = logging.getLogger(__name__)
SETTINGS_URL = '/board/?pane=settings&strava='


class StravaAuthView(APIView):
    @auth
    def get(self, request, user_id):
        if not strava.configured():
            return fail('Strava is not set up on this server')
        if strava.limited_for(user_id):
            return fail('Strava sync is in limited beta', limited=True)
        return ok({'url': strava.authorize_url(user_id)})


class StravaCallbackView(APIView):
    def get(self, request):
        if request.GET.get('error'):
            return redirect(SETTINGS_URL + 'denied')
        user_id = strava.user_from_state(request.GET.get('state', ''))
        session_user = request.session.get('user_id')
        if not user_id or (session_user and int(session_user) != int(user_id)):
            return redirect(SETTINGS_URL + 'error')
        scope = request.GET.get('scope', '')
        if not strava.can_read(scope):
            return redirect(SETTINGS_URL + 'scope')
        try:
            strava.connect(user_id, request.GET.get('code', ''), scope)
        except StravaError as e:
            logger.warning('Strava connect failed for %s: %s', user_id, e)
            return redirect(SETTINGS_URL + ('limited' if str(e) == 'limited' else 'error'))
        return redirect(SETTINGS_URL + 'connected')


class StravaStatusView(APIView):
    @auth
    def get(self, request, user_id):
        return ok(strava.status(user_id))

    @auth
    def put(self, request, user_id):
        """Save the sport type → habit / subtask mapping, then re-run the last week's activities."""
        from integrations.models import StravaConnection
        if not StravaConnection.objects.filter(user_id=user_id).exists():
            return fail('Connect Strava first')
        try:
            strava.save_maps(user_id, request.data.get('maps') or {})
        except StravaError as e:
            return fail(str(e))
        strava.remap_recent(user_id)
        return ok(strava.status(user_id))

    @auth
    def patch(self, request, user_id):
        from integrations.models import StravaConnection
        conn = StravaConnection.objects.filter(user_id=user_id).first()
        if not conn:
            return fail('Connect Strava first')
        if 'always_upload' in request.data:
            conn.always_upload = bool(request.data.get('always_upload'))
            conn.save(update_fields=['always_upload', 'updated_at'])
        return ok(strava.status(user_id))

    @auth
    def delete(self, request, user_id):
        strava.disconnect(user_id)
        return ok(strava.status(user_id))


class StravaUploadView(APIView):
    """POST /board/api/integrations/strava/workouts/<pk>/ — "Save to Strava" on the end screen."""
    @auth
    def post(self, request, user_id, pk):
        from fitness.models import WorkoutSession
        session = WorkoutSession.objects.filter(id=pk, user_id=user_id).first()
        if not session:
            return fail('Workout not found', http.HTTP_404_NOT_FOUND)
        try:
            activity_id = strava.upload_workout(session)
        except StravaError as e:
            return fail(str(e))
        except Exception:
            logger.exception('Strava upload failed for session %s', pk)
            return fail('Strava did not respond. Try again in a minute.', http.HTTP_502_BAD_GATEWAY)
        return ok({'strava_activity_id': activity_id,
                   'url': f'https://www.strava.com/activities/{activity_id}'})


class StravaSyncView(APIView):
    @auth
    def post(self, request, user_id):
        """Pull the last week from Strava, for anything the webhook missed."""
        try:
            n = strava.sync_recent(user_id)
        except StravaError as e:
            return fail(str(e))
        except Exception:
            logger.exception('Strava sync failed for %s', user_id)
            return fail('Could not reach Strava. Try again in a bit.')
        return ok(strava.status(user_id), message=f'Checked the last 7 days: {n} activit{"y" if n == 1 else "ies"} looked at.')


@csrf_exempt
def strava_webhook(request):
    """GET: subscription validation. POST: an event; acknowledged at once, processed by Celery."""
    if request.method == 'GET':
        if request.GET.get('hub.mode') == 'subscribe' and \
                settings.STRAVA_VERIFY_TOKEN and request.GET.get('hub.verify_token') == settings.STRAVA_VERIFY_TOKEN:
            return JsonResponse({'hub.challenge': request.GET.get('hub.challenge', '')})
        return HttpResponse(status=403)
    if request.method != 'POST':
        return HttpResponse(status=405)
    try:
        event = json.loads(request.body or b'{}')
    except ValueError:
        return HttpResponse(status=400)
    sub = str(settings.STRAVA_SUBSCRIPTION_ID or '')
    if sub and str(event.get('subscription_id', '')) != sub:
        return HttpResponse(status=403)
    from integrations.tasks import enqueue, process_strava_event
    # A short delay lets an upload MYR just made store its id first, so it is recognised as our own
    countdown = 15 if event.get('aspect_type') == 'create' else 0
    enqueue(process_strava_event, event, countdown=countdown)
    return HttpResponse(status=200)
