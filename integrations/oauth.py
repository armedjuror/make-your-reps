"""
OAuth 2.1 for the remote MCP server, against MYR accounts.

  /.well-known/oauth-protected-resource      RFC 9728 (points MCP clients at this server)
  /.well-known/oauth-authorization-server    RFC 8414
  /oauth/register                            RFC 7591 dynamic client registration (public clients)
  /oauth/authorize                           authorization code + PKCE S256, with a consent screen
  /oauth/token                               authorization_code / refresh_token (rotating)
  /oauth/revoke                              RFC 7009

Tokens are opaque random strings; only their SHA-256 hashes are stored.
"""
import base64
import hashlib
import json
import re
import secrets
from datetime import timedelta
from urllib.parse import quote, urlencode, urlparse

from django.conf import settings
from django.http import HttpResponseBadRequest, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt

from integrations.models import OAuthClient, OAuthCode, OAuthToken

SCOPE = 'myr'
CODE_TTL = timedelta(minutes=5)
ACCESS_TTL = timedelta(hours=1)
REFRESH_TTL = timedelta(days=60)
MAX_REDIRECTS = 10


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def site():
    return settings.SITE_URL.rstrip('/')


def resource_url():
    return site() + '/mcp'


def _cors(resp):
    resp['Access-Control-Allow-Origin'] = '*'
    resp['Access-Control-Allow-Headers'] = 'Authorization, Content-Type, Mcp-Protocol-Version'
    resp['Access-Control-Allow-Methods'] = 'GET, POST, OPTIONS'
    return resp


def _error(error, description='', status=400):
    return _cors(JsonResponse({'error': error, 'error_description': description}, status=status))


# ── Discovery ──────────────────────────────────────────────

def protected_resource(request, suffix=''):
    return _cors(JsonResponse({
        'resource': resource_url(),
        'authorization_servers': [site()],
        'scopes_supported': [SCOPE],
        'bearer_methods_supported': ['header'],
        'resource_name': 'Make Your Reps',
        'resource_documentation': site() + '/board/?pane=settings',
    }))


def authorization_server(request, suffix=''):
    return _cors(JsonResponse({
        'issuer': site(),
        'authorization_endpoint': site() + '/oauth/authorize',
        'token_endpoint': site() + '/oauth/token',
        'registration_endpoint': site() + '/oauth/register',
        'revocation_endpoint': site() + '/oauth/revoke',
        'response_types_supported': ['code'],
        'grant_types_supported': ['authorization_code', 'refresh_token'],
        'code_challenge_methods_supported': ['S256'],
        'token_endpoint_auth_methods_supported': ['none'],
        'scopes_supported': [SCOPE],
    }))


# ── Registration ───────────────────────────────────────────

def _redirect_ok(uri):
    """https anywhere, http only on localhost, or a native app's private-use scheme (RFC 8252)."""
    try:
        u = urlparse(uri)
    except ValueError:
        return False
    if u.fragment:
        return False
    if u.scheme == 'https':
        return bool(u.netloc)
    if u.scheme == 'http':
        return u.hostname in ('localhost', '127.0.0.1', '::1')
    banned = {'javascript', 'data', 'file', 'vbscript', 'about', 'blob', 'ftp'}
    return bool(re.match(r'^[a-z][a-z0-9+.-]*$', u.scheme or '')) and u.scheme not in banned


@csrf_exempt
def register(request):
    if request.method == 'OPTIONS':
        return _cors(JsonResponse({}))
    if request.method != 'POST':
        return _error('invalid_request', 'POST only', 405)
    try:
        body = json.loads(request.body or b'{}')
    except ValueError:
        return _error('invalid_client_metadata', 'body must be JSON')
    uris = body.get('redirect_uris')
    if not isinstance(uris, list) or not uris or len(uris) > MAX_REDIRECTS or not all(
            isinstance(u, str) and _redirect_ok(u) for u in uris):
        return _error('invalid_redirect_uri', 'redirect_uris must be https (or http on localhost) URLs')
    method = body.get('token_endpoint_auth_method', 'none')
    if method != 'none':
        return _error('invalid_client_metadata', 'only public clients (token_endpoint_auth_method "none") are supported')
    name = str(body.get('client_name') or 'AI app')[:120]
    client = OAuthClient.objects.create(client_id='myr_' + secrets.token_urlsafe(18), name=name, redirect_uris=uris)
    return _cors(JsonResponse({
        'client_id': client.client_id, 'client_id_issued_at': int(client.created_at.timestamp()),
        'client_name': client.name, 'redirect_uris': uris, 'token_endpoint_auth_method': 'none',
        'grant_types': ['authorization_code', 'refresh_token'], 'response_types': ['code'], 'scope': SCOPE,
    }, status=201))


# ── Authorize (consent) ────────────────────────────────────

def _with_query(uri, params):
    return uri + ('&' if '?' in uri else '?') + urlencode(params)


@never_cache
def authorize(request):
    q = request.GET if request.method == 'GET' else request.POST
    client = OAuthClient.objects.filter(client_id=q.get('client_id', '')).first()
    redirect_uri = q.get('redirect_uri', '')
    if not client:
        return HttpResponseBadRequest('Unknown client. Add the server to your AI app again.')
    if redirect_uri not in client.redirect_uris:
        if len(client.redirect_uris) == 1 and not redirect_uri:
            redirect_uri = client.redirect_uris[0]
        else:
            return HttpResponseBadRequest('redirect_uri does not match the registered one.')
    state = q.get('state', '')
    if q.get('response_type') != 'code':
        return redirect(_with_query(redirect_uri, {'error': 'unsupported_response_type', 'state': state}))
    challenge, method = q.get('code_challenge', ''), q.get('code_challenge_method', '')
    if not challenge or method != 'S256':
        return redirect(_with_query(redirect_uri, {'error': 'invalid_request',
                                                   'error_description': 'PKCE with S256 is required', 'state': state}))
    user_id = request.session.get('user_id') if request.user.is_authenticated else None
    if not user_id:
        return redirect('/login/email/?next=' + quote(request.get_full_path()))
    if request.method == 'POST':
        if q.get('decision') != 'allow':
            return redirect(_with_query(redirect_uri, {'error': 'access_denied', 'state': state}))
        code = secrets.token_urlsafe(32)
        OAuthCode.objects.create(code_hash=_hash(code), client=client, user_id=user_id, redirect_uri=redirect_uri,
                                 code_challenge=challenge, scope=SCOPE, resource=q.get('resource', '')[:255],
                                 expires_at=timezone.now() + CODE_TTL)
        return redirect(_with_query(redirect_uri, {'code': code, 'state': state}))
    return render(request, 'integrations/consent.html', {
        'client': client, 'redirect_host': urlparse(redirect_uri).netloc or urlparse(redirect_uri).scheme,
        'params': {k: q.get(k, '') for k in ('client_id', 'redirect_uri', 'response_type', 'state',
                                             'code_challenge', 'code_challenge_method', 'scope', 'resource')},
        'email': request.user.email, 'logged_in': True,
    })


# ── Token ──────────────────────────────────────────────────

def _issue(client, user_id, scope=SCOPE):
    access, refresh = 'myra_' + secrets.token_urlsafe(32), 'myrr_' + secrets.token_urlsafe(32)
    now = timezone.now()
    OAuthToken.objects.create(access_hash=_hash(access), refresh_hash=_hash(refresh), client=client, user_id=user_id,
                              scope=scope, access_expires_at=now + ACCESS_TTL, refresh_expires_at=now + REFRESH_TTL)
    return _cors(JsonResponse({'access_token': access, 'token_type': 'Bearer',
                               'expires_in': int(ACCESS_TTL.total_seconds()), 'refresh_token': refresh,
                               'scope': scope}, headers={'Cache-Control': 'no-store'}))


def _pkce_ok(verifier, challenge):
    digest = hashlib.sha256(verifier.encode()).digest()
    return secrets.compare_digest(base64.urlsafe_b64encode(digest).rstrip(b'=').decode(), challenge)


@csrf_exempt
def token(request):
    if request.method == 'OPTIONS':
        return _cors(JsonResponse({}))
    if request.method != 'POST':
        return _error('invalid_request', 'POST only', 405)
    data = request.POST
    if not data and request.content_type == 'application/json':
        try:
            data = json.loads(request.body or b'{}')
        except ValueError:
            data = {}
    grant = data.get('grant_type')
    client = OAuthClient.objects.filter(client_id=data.get('client_id', '')).first()
    if not client:
        return _error('invalid_client', 'unknown client_id', 401)
    now = timezone.now()
    if grant == 'authorization_code':
        code = OAuthCode.objects.filter(code_hash=_hash(data.get('code', '')), client=client).first()
        if not code or code.used or code.expires_at < now:
            if code and code.used:   # replayed code: revoke what it issued
                OAuthToken.objects.filter(client=client, user_id=code.user_id, created_at__gte=code.expires_at - CODE_TTL) \
                    .update(revoked=True)
            return _error('invalid_grant', 'code is invalid, used or expired')
        if data.get('redirect_uri') and data.get('redirect_uri') != code.redirect_uri:
            return _error('invalid_grant', 'redirect_uri mismatch')
        if not _pkce_ok(data.get('code_verifier', ''), code.code_challenge):
            return _error('invalid_grant', 'PKCE verification failed')
        code.used = True
        code.save(update_fields=['used'])
        return _issue(client, code.user_id, code.scope)
    if grant == 'refresh_token':
        tok = OAuthToken.objects.filter(refresh_hash=_hash(data.get('refresh_token', '')), client=client).first()
        if not tok or tok.revoked or tok.refresh_expires_at < now:
            return _error('invalid_grant', 'refresh token is invalid or expired')
        tok.revoked = True     # rotation: the old pair stops working
        tok.save(update_fields=['revoked'])
        return _issue(client, tok.user_id, tok.scope)
    return _error('unsupported_grant_type', 'use authorization_code or refresh_token')


@csrf_exempt
def revoke(request):
    if request.method == 'OPTIONS':
        return _cors(JsonResponse({}))
    t = request.POST.get('token', '')
    if t:
        OAuthToken.objects.filter(access_hash=_hash(t)).update(revoked=True)
        OAuthToken.objects.filter(refresh_hash=_hash(t)).update(revoked=True)
    return _cors(JsonResponse({}))


def user_for_bearer(request):
    """(user_id, OAuthToken) for a valid MCP access token, else (None, None)."""
    header = request.META.get('HTTP_AUTHORIZATION', '')
    if not header.startswith('Bearer '):
        return None, None
    tok = OAuthToken.objects.filter(access_hash=_hash(header[7:].strip()), revoked=False).select_related('client').first()
    if not tok or tok.access_expires_at < timezone.now():
        return None, None
    if not tok.last_used_at or timezone.now() - tok.last_used_at > timedelta(minutes=5):
        OAuthToken.objects.filter(pk=tok.pk).update(last_used_at=timezone.now())
    return tok.user_id, tok
