"""
Server-rendered pages: invite join page, public challenge page, Discover,
completion card, weekly recap, focus live room, RSVP landing, email login.
Public pages show display names only, never emails.
"""
import json
from datetime import date
from urllib.parse import quote

from django.conf import settings
from django.db.models import Count, Q
from django.contrib.auth.models import User
from django.core import signing
from django.http import Http404, HttpResponse, HttpResponseNotAllowed, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt

from main.utils import get_client_ip
from squads import challenges as ch_mod, core, flags, focus as focus_mod, items, share
from squads.events import track
from squads.limits import LimitBlocked
from squads.models import (GONE_STATUSES, Board, Challenge, ChallengeParticipant, ChallengeVisibility,
                           FocusSession, Invite, ParticipantStatus)


def _user_id(request):
    # Same test as /board/: a session that only carries user_id (set from an extension
    # token) is not a web login, and treating it as one bounced /login/email/ -> /board/ -> /.
    return request.user.id if request.user.is_authenticated else None


def _login_url(next_path):
    return f'/login/email/?next={quote(next_path)}'


def _need_flag(name):
    if not flags.enabled(name):
        raise Http404()


# ──────────────────────────────────────
# Invite (B2, B3)
# ──────────────────────────────────────

@never_cache
def join_page(request, token):
    _need_flag('squads')
    inv = Invite.objects.select_related('board').filter(token=token).first()
    if inv is None:
        raise Http404()
    user_id = _user_id(request)
    track('invite_page_viewed', user_id, board_id=inv.board_id, logged_in=bool(user_id))
    error = None
    if request.method == 'POST':
        if not user_id:
            return redirect(_login_url(request.path))
        try:
            core.join_with_invite(token, User.objects.get(pk=user_id))
            return redirect(f'/board/#squad/{inv.board_id}/join')
        except core.SquadError as e:
            error = str(e)
        except LimitBlocked as e:
            error = 'This squad is full on its current plan. Ask the owner to upgrade.'
    already = bool(user_id and inv.board.active_memberships().filter(user_id=user_id).exists())
    return render(request, 'squads/join.html', {
        'invite': inv, 'preview': core.invite_preview(inv), 'logged_in': bool(user_id), 'already': already,
        'error': error, 'next': request.path, 'login_url': _login_url(request.path),
        'og_image': share.absolute(f'/j/{token}/og.png'), 'page_url': share.absolute(request.path),
    })


def join_og(request, token):
    inv = get_object_or_404(Invite.objects.select_related('board'), token=token)
    p = core.invite_preview(inv)
    return _png_response(share.invite_png(p['name'], p['emoji'], p['member_count'], p['streak']))


def _png_response(data):
    resp = HttpResponse(data, content_type='image/png')
    resp['Cache-Control'] = 'public, max-age=3600'
    return resp


# ──────────────────────────────────────
# Challenges (F2, F5, F7)
# ──────────────────────────────────────

# ──────────────────────────────────────
# Public challenges: SEO helpers
# ──────────────────────────────────────

KIND_LABELS = {'streak': 'Streak', 'target': 'Daily target', 'ladder': 'Ladder', 'versus': 'Squad vs squad'}
PHASE_LABELS = {'upcoming': 'Starting soon', 'active': 'Running now', 'ended': 'Ended'}


def _daily_task(info):
    """'30 push-ups every day' style line built from the challenge rules."""
    rules = info.get('rules') or {}
    item = (rules.get('item_template') or {})
    name, unit = item.get('name') or 'the habit', item.get('unit') or ''
    target = rules.get('daily_target')
    if target and info['kind'] != 'streak':
        t = f'{float(target):g}'
        if not unit or unit.lower() in name.lower():
            return f'{t} {name}'
        return f'{t} {unit} of {name}'
    return name


def _card(ch, user_id=None):
    info = ch_mod.serialize(ch, user_id)
    info.update({
        'kind_label': KIND_LABELS.get(info['kind'], info['kind'].title()),
        'phase_label': PHASE_LABELS.get(info['phase'], ''),
        'start': ch.start_date, 'end': ch.end_date, 'task': _daily_task(info),
    })
    return info


def _seo_description(info):
    step = (info.get('rules') or {}).get('ladder_step')
    climb = f", climbing by {float(step):g} each day" if info['kind'] == 'ladder' and step else ''
    joined = f" {info['participant_count']} joined." if info['participant_count'] else ''
    d = (f"{info['days']}-day {info['kind_label'].lower()} challenge: {info['task']} every day{climb}. "
         f"Runs {info['start']:%-d %b} to {info['end']:%-d %b %Y}.{joined} Free to join on Make Your Reps.")
    return d[:300]


def _public_qs(today=None):
    today = today or timezone.localdate()
    return (Challenge.objects.filter(visibility=ChallengeVisibility.PUBLIC, ended=False, end_date__gte=today)
            .select_related('board', 'host')
            .annotate(n=Count('participants', filter=~Q(participants__status__in=GONE_STATUSES))))


@never_cache
def challenge_page(request, slug):
    _need_flag('challenges')
    ch = get_object_or_404(Challenge.objects.select_related('board', 'host'), slug=slug)
    user_id = _user_id(request)
    if not ch_mod.can_see(ch, user_id):
        if not user_id:
            return redirect(_login_url(request.path))
        raise Http404()
    error = None
    if request.method == 'POST':
        if not user_id:
            return redirect(_login_url(request.path))
        try:
            p = ChallengeParticipant.objects.filter(challenge=ch, user_id=user_id).first()
            action = request.POST.get('action')
            if action == 'continue' and p:
                ch_mod.continue_unofficially(p)
            elif action == 'leave':
                ch_mod.leave(ch, user_id)
            elif action == 'delete':
                ch_mod.delete_challenge(ch, user_id, request.POST.get('confirm_title'))
                return redirect('/board/#squads')
            elif action == 'relink':
                ch_mod.relink(ch, user_id, int(request.POST['item_id']) if request.POST.get('item_id') else None)
            elif action == 'log':
                value = request.POST.get('value')
                ch_mod.log_today(ch, user_id, False if request.POST.get('undo') else value)
            else:
                ch_mod.join(ch, user_id, tz=request.POST.get('tz') or None)
            return redirect(request.path)
        except ch_mod.ChallengeError as e:
            error = str(e)
    board = ch_mod.leaderboard(ch, user_id)
    me = ChallengeParticipant.objects.filter(challenge=ch, user_id=user_id).first() if user_id else None
    info = _card(ch, user_id)
    is_public = ch.visibility == ChallengeVisibility.PUBLIC
    related = []
    if is_public:
        related = [_card(c, user_id) for c in _public_qs().exclude(pk=ch.pk).order_by('-n', 'start_date')[:4]]
    jsonld = {
        '@context': 'https://schema.org', '@type': 'Event', 'name': ch.title,
        'description': _seo_description(info), 'startDate': ch.start_date.isoformat(), 'endDate': ch.end_date.isoformat(),
        'eventAttendanceMode': 'https://schema.org/OnlineEventAttendanceMode',
        'eventStatus': 'https://schema.org/EventScheduled',
        'location': {'@type': 'VirtualLocation', 'url': share.absolute(request.path)},
        'image': [share.absolute(f'/c/{slug}/og.png')],
        'organizer': {'@type': 'Person', 'name': info['host']},
        'offers': {'@type': 'Offer', 'price': '0', 'priceCurrency': 'USD', 'availability': 'https://schema.org/InStock'
                   if info['join_open'] else 'https://schema.org/SoldOut', 'url': share.absolute(request.path)},
    }
    crumbs = {'@context': 'https://schema.org', '@type': 'BreadcrumbList', 'itemListElement': [
        {'@type': 'ListItem', 'position': 1, 'name': 'Challenges', 'item': share.absolute('/discover/')},
        {'@type': 'ListItem', 'position': 2, 'name': ch.title, 'item': share.absolute(request.path)}]}
    return render(request, 'squads/challenge.html', {
        'ch': ch, 'info': info, 'board': board, 'me': me, 'related': related, 'indexable': is_public,
        'seo_description': _seo_description(info), 'jsonld': json.dumps([jsonld, crumbs]),
        'progress': ch_mod.progress(ch, me) if me and me.status not in GONE_STATUSES else None,
        'can_log': bool(me and me.status in ('active', 'unofficial') and ch.start_date <= me.local_today() <= ch.end_date),
        'can_leave': bool(me and me.status in ('active', 'unofficial', 'dropped') and ch.phase() != 'ended'),
        'measured': ch.kind in ('target', 'ladder'), 'unit': (ch.rule('item_template', {}) or {}).get('unit') or '',
        'left': bool(me and me.status == 'left'), 'logged_in': bool(user_id), 'error': error,
        'is_host': bool(user_id) and ch.host_id == user_id,
        'missing': bool(me and me.status in ('active', 'unofficial') and ch_mod.item_missing(ch, me)),
        'link_options': ch_mod.link_options(ch, user_id) if me and me.status in ('active', 'unofficial') else [],
        'login_url': _login_url(request.path), 'og_image': share.absolute(f'/c/{slug}/og.png'),
        'page_url': share.absolute(request.path),
    })


def challenge_og(request, slug):
    ch = get_object_or_404(Challenge, slug=slug)
    return _png_response(share.challenge_png(ch.title, ch.participants.count(), ch.days, ch.start_date))


def completion_card(request, slug, participant_id):
    _need_flag('share')
    ch = get_object_or_404(Challenge, slug=slug)
    p = get_object_or_404(ChallengeParticipant.objects.select_related('user'), pk=participant_id, challenge=ch,
                          status=ParticipantStatus.COMPLETED)
    return render(request, 'squads/card.html', {
        'ch': ch, 'p': p, 'name': items.display_name(p.user), 'image': f'/c/{slug}/card/{p.id}/image.png',
        'og_image': share.absolute(f'/c/{slug}/card/{p.id}/image.png'), 'page_url': share.absolute(request.path),
        'logged_in': bool(_user_id(request)),
    })


def completion_png(request, slug, participant_id):
    ch = get_object_or_404(Challenge, slug=slug)
    p = get_object_or_404(ChallengeParticipant.objects.select_related('user'), pk=participant_id, challenge=ch,
                          status=ParticipantStatus.COMPLETED)
    return _png_response(share.completion_png(ch.title, items.display_name(p.user), p.days_done, ch.days, ch.kind))


def discover_page(request):
    _need_flag('challenges')
    user_id = _user_id(request)
    today = timezone.localdate()
    kind = request.GET.get('kind', '')
    phase = request.GET.get('when', '')
    q = (request.GET.get('q') or '').strip()[:80]
    qs = _public_qs(today)
    if kind in KIND_LABELS:
        qs = qs.filter(kind=kind)
    if phase == 'upcoming':
        qs = qs.filter(start_date__gt=today)
    elif phase == 'active':
        qs = qs.filter(start_date__lte=today)
    if q:
        qs = qs.filter(Q(title__icontains=q) | Q(rules__item_template__name__icontains=q))
    filtered = bool(kind in KIND_LABELS or phase in ('upcoming', 'active') or q)
    ctx = {'logged_in': bool(user_id), 'kinds': KIND_LABELS.items(), 'kind': kind, 'when': phase, 'q': q,
           'filtered': filtered, 'page_url': share.absolute('/discover/')}
    if filtered:
        ctx['results'] = [_card(c, user_id) for c in qs.order_by('-n', 'start_date')[:60]]
        listed = ctx['results']
    else:
        ctx['starting_soon'] = [_card(c, user_id) for c in qs.filter(start_date__gt=today).order_by('start_date', '-n')[:12]]
        ctx['running'] = [_card(c, user_id) for c in qs.filter(start_date__lte=today).order_by('-n', 'start_date')[:12]]
        listed = ctx['starting_soon'] + ctx['running']
    ctx['jsonld'] = json.dumps({
        '@context': 'https://schema.org', '@type': 'ItemList', 'name': 'Habit challenges on Make Your Reps',
        'itemListElement': [{'@type': 'ListItem', 'position': i + 1, 'url': share.absolute(c['url']), 'name': c['title']}
                            for i, c in enumerate(listed)],
    })
    return render(request, 'squads/discover.html', ctx)


# Retrieval bots fetch a page to answer a question or show a citation; training bots collect text for model
# training. Search and citation bots stay allowed so the site can be cited in AI answers.
AI_SEARCH_BOTS = ('OAI-SearchBot', 'ChatGPT-User', 'PerplexityBot', 'Perplexity-User', 'Claude-SearchBot',
                  'Claude-User')
AI_TRAINING_BOTS = ('GPTBot', 'ClaudeBot', 'Google-Extended', 'CCBot', 'Applebot-Extended', 'Bytespider',
                    'meta-externalagent')
PRIVATE_PATHS = ('/board/', '/squads/', '/admin/', '/internal/', '/j/', '/s/', '/auth/', '/login/', '/accounts/')


def robots_txt(request):
    rules = ['Allow: /'] + [f'Disallow: {p}' for p in PRIVATE_PATHS]
    lines = []
    for group in (('*',), AI_SEARCH_BOTS):
        # A bot named in its own group ignores the * group, so the private paths are repeated for it
        lines += [f'User-agent: {ua}' for ua in group] + rules + ['']
    lines += [f'User-agent: {ua}' for ua in AI_TRAINING_BOTS] + ['Disallow: /', '']
    lines += [f'Sitemap: {share.absolute("/sitemap.xml")}', '']
    return HttpResponse('\n'.join(lines), content_type='text/plain; charset=utf-8')


def sitemap_xml(request):
    from main.marketing import SITEMAP_PATHS
    urls = [(share.absolute('/'), None, '1.0'), (share.absolute('/discover/'), None, '0.9')]
    urls += [(share.absolute(page_path), None, prio) for page_path, prio in SITEMAP_PATHS]
    urls += [(share.absolute('/release-log'), None, '0.4'), (share.absolute('/privacy-policy'), None, '0.2'),
             (share.absolute('/mcp-docs'), None, '0.3')]
    if flags.enabled('challenges'):
        for slug, created, end in (Challenge.objects.filter(visibility=ChallengeVisibility.PUBLIC)
                                   .order_by('-start_date').values_list('slug', 'created_at', 'end_date')[:5000]):
            urls.append((share.absolute(f'/c/{slug}/'), created.date().isoformat(), '0.7'))
    body = ['<?xml version="1.0" encoding="UTF-8"?>', '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for loc, lastmod, prio in urls:
        body.append(f'<url><loc>{loc}</loc>{f"<lastmod>{lastmod}</lastmod>" if lastmod else ""}<priority>{prio}</priority></url>')
    body.append('</urlset>')
    return HttpResponse('\n'.join(body), content_type='application/xml; charset=utf-8')


# ──────────────────────────────────────
# Weekly recap (I1)
# ──────────────────────────────────────

def _recap_from_token(token):
    try:
        data = share.read_token(token, 'recap')
    except signing.BadSignature:
        raise Http404()
    board = get_object_or_404(Board, pk=data['b'])
    return board, date.fromisoformat(data['w'])


def recap_page(request, token):
    _need_flag('share')
    board, ws = _recap_from_token(token)
    return render(request, 'squads/recap.html', {
        'data': share.recap(board, ws), 'image': f'/s/recap/{token}/image.png',
        'og_image': share.absolute(f'/s/recap/{token}/image.png'), 'page_url': share.absolute(request.path),
        'logged_in': bool(_user_id(request)),
    })


def recap_png(request, token):
    board, ws = _recap_from_token(token)
    return _png_response(share.recap_png(share.recap(board, ws)))


# ──────────────────────────────────────
# Focus (E2, E3)
# ──────────────────────────────────────

@never_cache
def focus_room_page(request, session_id):
    _need_flag('focus')
    user_id = _user_id(request)
    if not user_id:
        return redirect(_login_url(request.path))
    s = get_object_or_404(FocusSession.objects.select_related('board'), pk=session_id)
    from squads.scoping import is_member
    if not is_member(s.board, user_id):
        raise Http404()
    return render(request, 'squads/focus_room.html', {'session': s, 'state': json.dumps(focus_mod.room_state(s, user_id))})


def rsvp_landing(request, token):
    try:
        data = focus_mod.read_rsvp_token(token)
    except signing.BadSignature:
        raise Http404()
    s = get_object_or_404(FocusSession.objects.select_related('board'), pk=data['s'])
    focus_mod.set_rsvp(s, data['u'], data['r'])
    return render(request, 'squads/rsvp.html', {'session': s, 'response': data['r']})


# ──────────────────────────────────────
# Email OTP (A1)
# ──────────────────────────────────────

def _safe_next(value):
    return value if value and value.startswith('/') and not value.startswith('//') else '/board/'


@never_cache
def email_login_page(request):
    _need_flag('otp_login')
    nxt = _safe_next(request.GET.get('next'))
    if _user_id(request):
        return redirect(nxt)
    return render(request, 'squads/email_login.html', {'next': nxt, 'google_next': quote(nxt)})


def _json(request):
    try:
        return json.loads(request.body or b'{}')
    except ValueError:
        return {}


@csrf_exempt   # JSON-only: a cross-site form can't send application/json without a CORS preflight
def otp_request(request):
    from main.otp import OTPError, request_code
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    if not flags.enabled('otp_login'):
        return JsonResponse({'status': 'failed', 'error': 'Email login is not available yet'}, status=404)
    if not request.content_type.startswith('application/json'):
        return JsonResponse({'status': 'failed', 'error': 'Send JSON'}, status=415)
    try:
        email = request_code(_json(request).get('email'), ip=get_client_ip(request))
    except OTPError as e:
        return JsonResponse({'status': 'failed', 'error': str(e)}, status=e.status)
    return JsonResponse({'status': 'success', 'data': {'email': email, 'ttl_minutes': settings.OTP_TTL_MINUTES}})


@csrf_exempt
def otp_verify(request):
    from main.otp import OTPError, sign_in, verify_code
    from main.utils import RefreshToken
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    if not flags.enabled('otp_login'):
        return JsonResponse({'status': 'failed', 'error': 'Email login is not available yet'}, status=404)
    if not request.content_type.startswith('application/json'):
        return JsonResponse({'status': 'failed', 'error': 'Send JSON'}, status=415)
    body = _json(request)
    try:
        user, created = verify_code(body.get('email'), body.get('code'))
    except OTPError as e:
        return JsonResponse({'status': 'failed', 'error': str(e)}, status=e.status)
    client = body.get('client_type') or 'web'
    if client == 'extension':
        request.session['client_type'] = 'extension'   # AuthMiddleware sets the extension's refresh cookie
    sign_in(request, user, created)
    out = {'user_id': user.id, 'created': created, 'next': _safe_next(body.get('next'))}
    if client == 'app':
        token, _ = RefreshToken.generate_token(user, request, device_id=body.get('device_id'))
        out['refresh_token'] = token
    elif client == 'extension':
        # The login signal put a refresh token in the session; AuthMiddleware also sets it as the
        # myrt cookie. Return it too, so the extension can set the cookie itself if Chrome drops a
        # SameSite=Strict Set-Cookie on its cross-origin fetch.
        out['refresh_token'] = request.session.get('refresh_token')
    track('otp_login', user.id, created=created, client=client)
    return JsonResponse({'status': 'success', 'data': out})
