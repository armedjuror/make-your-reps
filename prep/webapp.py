"""The Software Prep Companion as a web app: the extension's pages, hosted here, signed in with the MYR session.

The page is a static bundle (static/prep_app/, built from the extension repo). It keeps its data in the browser and
syncs through /api/prep/sync/*, the same API the extension uses. It is given a short-lived bearer token minted from
the session, so nothing about auth differs from the extension's own calls.
"""
from datetime import timedelta
import json
import secrets

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_POST

from integrations.models import OAuthClient, OAuthToken
from integrations.oauth import _hash

WEB_CLIENT_ID = 'prep-web'
WEB_TOKEN_TTL = timedelta(hours=1)


def _user_id(request):
    return request.session.get('user_id') or request.user.id


@login_required(login_url='/')
@never_cache
@ensure_csrf_cookie
def app_page(request):
    site = settings.SITE_URL.rstrip('/')
    return render(request, 'prep/app.html', {'config': {
        'site': site,
        'token_url': '/prep/app/token',
        'static': settings.STATIC_URL + 'prep_app/',
        'email': request.user.email,
    }})


@login_required(login_url='/')
@require_POST
@never_cache
def app_token(request):
    """A one-hour access token for this session's user. Django's CSRF check applies (the page sends X-CSRFToken)."""
    user_id = _user_id(request)
    client, _ = OAuthClient.objects.get_or_create(client_id=WEB_CLIENT_ID, defaults={'name': 'Prep Companion (web)', 'redirect_uris': []})
    now = timezone.now()
    OAuthToken.objects.filter(client=client, user_id=user_id, access_expires_at__lt=now).delete()
    access = 'myra_' + secrets.token_urlsafe(32)
    OAuthToken.objects.create(
        access_hash=_hash(access), refresh_hash=_hash('myrr_' + secrets.token_urlsafe(32)), client=client, user_id=user_id,
        scope='myr', access_expires_at=now + WEB_TOKEN_TTL, refresh_expires_at=now + WEB_TOKEN_TTL)   # no refresh: the page asks again
    return JsonResponse({'access_token': access, 'expires_in': int(WEB_TOKEN_TTL.total_seconds())})
