"""
/internal/ admin console. Superusers only. Read-heavy pages plus the few actions run often;
raw CRUD stays in Django admin (each page links to the matching changelist).
Every change made here is written to AdminAction (console.models.record).
"""
import json
import statistics
from collections import Counter, defaultdict
from datetime import datetime, time, timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.models import User
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from console import nav
from console.access import superuser_required
from console.models import AdminAction, record

PAGE_SIZE = 50


def _page(request, template, active, **ctx):
    ctx.update(nav.context(request, active))
    return render(request, template, ctx)


def _back(request, fallback):
    nxt = request.POST.get('next') or request.META.get('HTTP_REFERER') or fallback
    return redirect(nxt if nxt.startswith('/') or nxt.startswith(request.build_absolute_uri('/')) else fallback)


def _paginate(request, qs, size=PAGE_SIZE):
    return Paginator(qs, size).get_page(request.GET.get('page'))


def _query_without_page(request):
    q = request.GET.copy()
    q.pop('page', None)
    return q.urlencode()


def _analytics(request):
    from main.internal_metrics import dashboard_data
    return dashboard_data(
        days=request.GET.get('days', 30),
        include_staff=request.GET.get('staff') == '1',
        refresh=request.GET.get('refresh') == '1',
    )


def _chart(analytics):
    db, ph = analytics['db'], analytics['posthog']
    return {
        'labels': db['labels'],
        'doers': db['doers_series'],
        'signups': db['signups_series'],
        'openers': ph['openers_series'] if ph else None,
        'minutes': ph['minutes_series'] if ph else None,
        'views': [{'view': v['view'], 'minutes': v['minutes']} for v in (ph['views'][:15] if ph else [])],
    }


def _posthog_url():
    if not getattr(settings, 'POSTHOG_PROJECT_ID', ''):
        return ''
    return f"{settings.POSTHOG_APP_HOST.rstrip('/')}/project/{settings.POSTHOG_PROJECT_ID}"


# ── Overview ─────────────────────────────────────────────────────────────

@superuser_required
def overview(request):
    from board.models import Feedback
    from main.models import ErrorLog, ReleaseLog
    from squads.models import Report
    a = _analytics(request)
    counts = nav.attention(refresh=request.GET.get('refresh') == '1')
    alerts = []
    if counts.get('reports'):
        alerts.append(('reports', f"{counts['reports']} open report{'s' if counts['reports'] != 1 else ''}", '/internal/inbox/reports/'))
    if counts.get('jobs'):
        alerts.append(('jobs', f"{counts['jobs']} job{'s' if counts['jobs'] != 1 else ''} failing or overdue", '/internal/jobs/'))
    if counts.get('errors'):
        alerts.append(('errors', f"{counts['errors']} open error{'s' if counts['errors'] != 1 else ''}", '/internal/errors/'))
    if counts.get('feedback'):
        alerts.append(('feedback', f"{counts['feedback']} new feedback", '/internal/inbox/feedback/'))
    if counts.get('plans'):
        alerts.append(('plans', f"{counts['plans']} paid plan{'s' if counts['plans'] != 1 else ''} ending within 7 days", '/internal/plans/'))
    return _page(request, 'internal/overview.html', 'overview',
                 a=a, db=a['db'], ph=a['posthog'], chart=_chart(a), alerts=alerts,
                 recent_users=User.objects.order_by('-date_joined')[:8],
                 recent_feedback=Feedback.objects.select_related('user').filter(status='new')[:5],
                 open_reports=Report.objects.filter(status='open')[:5],
                 recent_errors=ErrorLog.objects.filter(status='open').order_by('-created_at')[:5],
                 latest_release=ReleaseLog.objects.order_by('-released_at', '-id').first())


# ── Analytics ────────────────────────────────────────────────────────────

@superuser_required
def growth(request):
    a = _analytics(request)
    return _page(request, 'internal/growth.html', 'growth', a=a, db=a['db'], ph=a['posthog'], chart=_chart(a),
                 posthog_app_url=_posthog_url())


@superuser_required
def adoption(request):
    a = _analytics(request)
    return _page(request, 'internal/adoption.html', 'adoption', a=a, db=a['db'], ph=a['posthog'],
                 posthog_app_url=_posthog_url())


@superuser_required
def usage(request):
    a = _analytics(request)
    return _page(request, 'internal/usage.html', 'usage', a=a, db=a['db'], ph=a['posthog'], chart=_chart(a),
                 posthog_app_url=_posthog_url())


# ── Users ────────────────────────────────────────────────────────────────

USER_SORTS = {
    'joined': '-date_joined',
    'last_login': '-last_login',
    'active': '-userdetail__last_active_date',
    'points': '-userdetail__total_points',
    'streak': '-userdetail__current_streak',
}


@superuser_required
def users(request):
    qs = User.objects.select_related('userdetail', 'plan_state')
    q = (request.GET.get('q') or '').strip()
    if q:
        cond = Q(email__icontains=q) | Q(username__icontains=q) | Q(first_name__icontains=q) | Q(last_name__icontains=q)
        if q.isdigit():
            cond |= Q(id=int(q))
        qs = qs.filter(cond)
    plan = request.GET.get('plan', '')
    if plan == 'free':
        qs = qs.filter(Q(plan_state__isnull=True) | Q(plan_state__plan='free'))
    elif plan:
        qs = qs.filter(plan_state__plan=plan)
    status = request.GET.get('status', '')
    if status == 'active':
        qs = qs.filter(is_active=True)
    elif status == 'inactive':
        qs = qs.filter(is_active=False)
    elif status == 'staff':
        qs = qs.filter(Q(is_staff=True) | Q(is_superuser=True))
    joined = request.GET.get('joined', '')
    if joined.isdigit():
        qs = qs.filter(date_joined__gte=timezone.now() - timedelta(days=int(joined)))
    sort = request.GET.get('sort', 'joined')
    qs = qs.order_by(USER_SORTS.get(sort, '-date_joined'), '-id')
    page = _paginate(request, qs)
    from allauth.socialaccount.models import SocialAccount
    google = set(SocialAccount.objects.filter(provider='google', user_id__in=[u.id for u in page])
                 .values_list('user_id', flat=True))
    return _page(request, 'internal/users.html', 'users', page=page, q=q, plan=plan, status=status, joined=joined,
                 sort=sort, sorts=list(USER_SORTS), google=google, total=qs.count(),
                 query=_query_without_page(request), plans=list(getattr(settings, 'PLAN_LIMITS', {}) or ['free']))


def _plan_view(state):
    from squads.limits import GRACE_DAYS, plan_of
    if not state:
        return {'stored': 'free', 'effective': 'free', 'paid_until': None, 'note': 'no plan record'}
    now = timezone.now()
    note = ''
    if state.plan != 'free':
        if not state.paid_until:
            note = 'complimentary (no end date)'
        elif state.paid_until >= now:
            note = f'paid, renews or ends {state.paid_until:%b %-d, %Y}'
        elif now <= state.paid_until + timedelta(days=GRACE_DAYS):
            note = f'in {GRACE_DAYS}-day grace since {state.paid_until:%b %-d}'
        else:
            note = 'lapsed: treated as free'
    return {'stored': state.plan, 'effective': plan_of(state.user_id), 'paid_until': state.paid_until, 'note': note,
            'verified_host': state.verified_host, 'upgrade_trigger': state.upgrade_trigger, 'updated_at': state.updated_at}


@superuser_required
def user_detail(request, user_id):
    from allauth.socialaccount.models import SocialAccount
    from board.models import Feedback, UserAchievement, UserDetail
    from fitness.models import WorkoutSession
    from focus.models import FocusSession
    from main.internal_metrics import feature_last_used
    from main.models import EmailPreference, LoginActivity, UserAuthToken
    from squads.models import BoardMembership, ChallengeParticipant, NotificationLog, Report, UserPlan

    u = get_object_or_404(User, pk=user_id)
    detail = UserDetail.objects.filter(user=u).first()
    state = UserPlan.objects.filter(user=u).first()
    memberships = (BoardMembership.objects.filter(user=u).exclude(board__type='personal')
                   .select_related('board').order_by('-joined_at'))
    member_counts = dict(BoardMembership.objects.filter(board_id__in=[m.board_id for m in memberships], status='active')
                         .values('board_id').annotate(n=Count('id')).values_list('board_id', 'n'))
    return _page(
        request, 'internal/user_detail.html', 'users',
        u=u, detail=detail, plan=_plan_view(state), plans=list(getattr(settings, 'PLAN_LIMITS', {}) or ['free']),
        google=SocialAccount.objects.filter(user=u, provider='google').exists(),
        email_pref=EmailPreference.objects.filter(user=u).first(),
        features=feature_last_used(u.id),
        memberships=[(m, member_counts.get(m.board_id, 0)) for m in memberships],
        challenges=ChallengeParticipant.objects.filter(user=u).select_related('challenge').order_by('-joined_at')[:20],
        logins=LoginActivity.objects.filter(user=u).order_by('-timestamp')[:12],
        devices=UserAuthToken.objects.filter(user=u, is_active=True).order_by('-last_used_at')[:10],
        feedback=Feedback.objects.filter(user=u)[:10],
        reports_about=Report.objects.filter(target_type='user', target_id=u.id),
        reports_by=Report.objects.filter(reporter=u)[:10],
        notifications=NotificationLog.objects.filter(user=u).order_by('-created_at')[:10],
        badges=UserAchievement.objects.filter(user=u).count(),
        workouts=WorkoutSession.objects.filter(user=u, status__in=('completed', 'partial')).count(),
        focus_sessions=FocusSession.objects.filter(user=u, focus_minutes__gt=0).count(),
        actions=AdminAction.objects.filter(target=f'user:{u.id}').select_related('actor')[:15],
    )


@superuser_required
@require_POST
def user_action(request, user_id):
    from main.models import UserAuthToken
    from squads.models import UserPlan
    u = get_object_or_404(User, pk=user_id)
    op = request.POST.get('op')
    target = f'user:{u.id}'
    if op == 'set_plan':
        plan = request.POST.get('plan', 'free')
        if plan not in getattr(settings, 'PLAN_LIMITS', {'free': {}}):
            messages.error(request, f'Unknown plan {plan}.')
            return redirect('console-user', user_id=u.id)
        until_raw = (request.POST.get('paid_until') or '').strip()
        until = None
        if until_raw:
            try:
                until = timezone.make_aware(datetime.combine(datetime.strptime(until_raw, '%Y-%m-%d').date(), time(23, 59)))
            except ValueError:
                messages.error(request, 'Paid-until must be a date (YYYY-MM-DD).')
                return redirect('console-user', user_id=u.id)
        state, _ = UserPlan.objects.get_or_create(user=u)
        before = {'plan': state.plan, 'paid_until': state.paid_until.isoformat() if state.paid_until else None}
        state.plan = plan
        state.paid_until = None if plan == 'free' else until
        state.save(update_fields=['plan', 'paid_until', 'updated_at'])
        record(request, 'plan.set', target, before=before,
               after={'plan': plan, 'paid_until': state.paid_until.isoformat() if state.paid_until else None})
        messages.success(request, f'{u.email or u.username} is now on {plan}'
                                  + (f' until {state.paid_until:%b %-d, %Y}.' if state.paid_until else '.'))
    elif op == 'extend':
        try:
            days = int(request.POST.get('days', 0))
        except ValueError:
            days = 0
        state = UserPlan.objects.filter(user=u).first()
        if not state or state.plan == 'free' or days <= 0:
            messages.error(request, 'Only a paid plan with a positive number of days can be extended.')
        else:
            base = max(state.paid_until or timezone.now(), timezone.now())
            before = state.paid_until
            state.paid_until = base + timedelta(days=days)
            state.save(update_fields=['paid_until', 'updated_at'])
            record(request, 'plan.extend', target, days=days, before=before.isoformat() if before else None,
                   after=state.paid_until.isoformat())
            messages.success(request, f'Extended by {days} days, to {state.paid_until:%b %-d, %Y}.')
    elif op == 'verify_host':
        state, _ = UserPlan.objects.get_or_create(user=u)
        state.verified_host = not state.verified_host
        state.save(update_fields=['verified_host', 'updated_at'])
        record(request, 'host.verify' if state.verified_host else 'host.unverify', target)
        messages.success(request, 'Verified host on.' if state.verified_host else 'Verified host off.')
    elif op in ('deactivate', 'reactivate'):
        if u.id == request.user.id:
            messages.error(request, "You can't deactivate yourself.")
            return redirect('console-user', user_id=u.id)
        u.is_active = op == 'reactivate'
        u.save(update_fields=['is_active'])
        if op == 'deactivate':
            UserAuthToken.objects.filter(user=u, is_active=True).update(is_active=False)
            from django.contrib.sessions.models import Session
            for s in Session.objects.filter(expire_date__gt=timezone.now()).iterator():
                if str(s.get_decoded().get('_auth_user_id')) == str(u.id):
                    s.delete()
        record(request, f'user.{op}', target, reason=request.POST.get('reason', '')[:300])
        messages.success(request, 'Deactivated and signed out everywhere.' if op == 'deactivate' else 'Reactivated.')
    elif op == 'signout':
        n = UserAuthToken.objects.filter(user=u, is_active=True).update(is_active=False)
        record(request, 'user.signout', target, tokens=n)
        messages.success(request, f'Revoked {n} app/extension token{"s" if n != 1 else ""}.')
    else:
        messages.error(request, 'Unknown action.')
    nav.clear()
    return redirect('console-user', user_id=u.id)


# ── Plans ────────────────────────────────────────────────────────────────

@superuser_required
def plans(request):
    from squads.limits import GRACE_DAYS, hosted
    from squads.models import Event, UserPlan
    from squads import flags
    now = timezone.now()
    total_users = User.objects.filter(is_active=True).count()
    states = list(UserPlan.objects.select_related('user').order_by('paid_until'))
    stored = Counter(s.plan for s in states if s.user.is_active)
    stored['free'] += total_users - sum(1 for s in states if s.user.is_active)
    buckets = defaultdict(list)
    effective = Counter()
    for s in states:
        if not s.user.is_active:
            continue
        if s.plan == 'free':
            effective['free'] += 1
            continue
        if not s.paid_until:
            buckets['comp'].append(s)
            effective[s.plan] += 1
        elif s.paid_until >= now:
            buckets['paying'].append(s)
            effective[s.plan] += 1
            if s.paid_until <= now + timedelta(days=14):
                buckets['expiring'].append(s)
        elif now <= s.paid_until + timedelta(days=GRACE_DAYS):
            buckets['grace'].append(s)
            effective[s.plan] += 1
        else:
            buckets['lapsed'].append(s)
            effective['free'] += 1
    effective['free'] += total_users - sum(1 for s in states if s.user.is_active)

    since = now - timedelta(days=30)
    blocks = Counter()
    blocked_users = defaultdict(set)
    for user_id, props in Event.objects.filter(name='limit_blocked', created_at__gte=since).values_list('user_id', 'props'):
        trig = (props or {}).get('trigger', '?')
        blocks[trig] += 1
        blocked_users[trig].add(user_id)
    triggers = [{'trigger': t, 'hits': n, 'users': len(blocked_users[t]),
                 'standing': sum(1 for s in states if s.upgrade_trigger == t)} for t, n in blocks.most_common()]
    for t, n in Counter(s.upgrade_trigger for s in states if s.upgrade_trigger).items():
        if t not in blocks:
            triggers.append({'trigger': t, 'hits': 0, 'users': 0, 'standing': n})

    limits = getattr(settings, 'PLAN_LIMITS', {})
    plan_names = list(limits)
    keys = sorted({k for v in limits.values() for k in v})
    limit_rows = [{'key': k, 'values': [limits[p].get(k) for p in plan_names]} for k in keys]
    names = plan_names + sorted((set(stored) | set(effective)) - set(plan_names))
    plan_rows = [{'plan': p, 'stored': stored.get(p, 0), 'effective': effective.get(p, 0)} for p in names]
    return _page(request, 'internal/plans.html', 'plans', plan_rows=plan_rows,
                 plan_names=plan_names, buckets=dict(buckets),
                 paying=len(buckets['paying']), comp=len(buckets['comp']), grace=len(buckets['grace']),
                 lapsed=len(buckets['lapsed']),
                 triggers=triggers, limit_rows=limit_rows, hosted=hosted(), enforced=flags.enabled('plan_limits'),
                 grace_days=GRACE_DAYS, total_users=total_users)


# ── Squads and challenges ────────────────────────────────────────────────

@superuser_required
def squads(request):
    from squads.models import Board, BoardMembership, Challenge, ChallengeParticipant
    today = timezone.localdate()
    active_members = Count('memberships', filter=Q(memberships__status='active'))
    boards = (Board.objects.filter(type='squad').select_related('owner').annotate(members=active_members)
              .order_by('-created_at'))
    status = request.GET.get('status', '')
    if status:
        boards = boards.filter(status=status)
    q = (request.GET.get('q') or '').strip()
    if q:
        boards = boards.filter(Q(name__icontains=q) | Q(owner__email__icontains=q) | (Q(id=int(q)) if q.isdigit() else Q()))
    sizes = [b.members for b in Board.objects.filter(type='squad', status='active').annotate(members=active_members)]
    challenges = (Challenge.objects.select_related('host', 'board')
                  .annotate(people=Count('participants', filter=~Q(participants__status='removed')))
                  .order_by('ended', '-start_date'))
    stats = {
        'squads': Board.objects.filter(type='squad', status='active').count(),
        'squads_archived': Board.objects.filter(type='squad').exclude(status='active').count(),
        'members': BoardMembership.objects.filter(board__type='squad', status='active').values('user').distinct().count(),
        'avg_size': round(statistics.mean(sizes), 1) if sizes else 0,
        'solo': sum(1 for s in sizes if s <= 1),
        'challenges_live': Challenge.objects.filter(ended=False, start_date__lte=today, end_date__gte=today).count(),
        'challenges_public': Challenge.objects.filter(visibility='public', ended=False).count(),
        'participants': ChallengeParticipant.objects.exclude(user=None).values('user').distinct().count(),
    }
    return _page(request, 'internal/squads.html', 'squads', stats=stats, today=today, status=status, q=q,
                 boards=_paginate(request, boards), challenges=challenges[:60], query=_query_without_page(request))


@superuser_required
@require_POST
def squad_action(request):
    from squads.models import Board, Challenge
    op = request.POST.get('op')
    if op in ('archive', 'activate'):
        board = get_object_or_404(Board, pk=request.POST.get('board_id'), type__in=('squad', 'challenge'))
        board.status = 'archived' if op == 'archive' else 'active'
        board.save(update_fields=['status'])
        record(request, f'squad.{op}', f'board:{board.id}', name=board.name)
        messages.success(request, f'{board.name or "Board"} {"archived (read-only)" if op == "archive" else "reactivated"}.')
    elif op in ('end_challenge', 'unlist_challenge'):
        ch = get_object_or_404(Challenge, pk=request.POST.get('challenge_id'))
        if op == 'end_challenge':
            ch.ended = True
            ch.save(update_fields=['ended'])
        else:
            ch.visibility = 'squad'
            ch.save(update_fields=['visibility'])
        record(request, f'challenge.{op.split("_")[0]}', f'challenge:{ch.id}', title=ch.title)
        messages.success(request, f'"{ch.title}" {"ended" if op == "end_challenge" else "unlisted (squad-only)"}.')
    else:
        messages.error(request, 'Unknown action.')
    return _back(request, '/internal/squads/')


# ── Inbox: feedback, reports, uninstalls ─────────────────────────────────

@superuser_required
def feedback(request):
    from board.models import Feedback
    qs = Feedback.objects.select_related('user')
    status = request.GET.get('status', 'new')
    if status != 'all':
        qs = qs.filter(status=status)
    kind = request.GET.get('type', '')
    if kind:
        qs = qs.filter(type=kind)
    counts = dict(Feedback.objects.values('status').annotate(n=Count('id')).values_list('status', 'n'))
    return _page(request, 'internal/feedback.html', 'feedback', page=_paginate(request, qs), status=status, kind=kind,
                 statuses=Feedback.STATUSES, status_rows=[(k, lbl, counts.get(k, 0)) for k, lbl in Feedback.STATUSES], types=Feedback.TYPES, counts=counts, query=_query_without_page(request))


@superuser_required
@require_POST
def feedback_action(request):
    from board.models import Feedback
    ids = [int(i) for i in request.POST.getlist('ids') if i.isdigit()]
    status = request.POST.get('status')
    valid = {k for k, _ in Feedback.STATUSES}
    if not ids:
        messages.error(request, 'Nothing selected.')
        return _back(request, '/internal/inbox/feedback/')
    updates = {}
    if status in valid:
        updates['status'] = status
    if 'note' in request.POST and len(ids) == 1:
        updates['note'] = request.POST.get('note', '')[:4000]
    if updates:
        Feedback.objects.filter(id__in=ids).update(**updates)
        record(request, 'feedback.update', 'feedback:' + ','.join(map(str, ids)), **updates)
        messages.success(request, f'Updated {len(ids)} item{"s" if len(ids) != 1 else ""}.')
    nav.clear()
    return _back(request, '/internal/inbox/feedback/')


def _report_targets(reports):
    from squads.models import Board, Challenge
    by_type = defaultdict(set)
    for r in reports:
        by_type[r.target_type].add(r.target_id)
    users = {u.id: u for u in User.objects.filter(id__in=by_type['user'])}
    boards = {b.id: b for b in Board.objects.filter(id__in=by_type['squad'] | by_type['challenge'])}
    chals = {c.id: c for c in Challenge.objects.filter(Q(id__in=by_type['challenge']) | Q(board_id__in=by_type['challenge']))}
    chals_by_board = {c.board_id: c for c in chals.values()}
    out = {}
    for r in reports:
        t = {'label': f'{r.target_type} #{r.target_id}', 'url': '', 'missing': True}
        if r.target_type == 'user' and r.target_id in users:
            u = users[r.target_id]
            t = {'label': u.email or u.username, 'url': f'/internal/users/{u.id}/', 'user': u}
        elif r.target_type == 'squad' and r.target_id in boards:
            b = boards[r.target_id]
            t = {'label': f'{b.emoji} {b.name}'.strip(), 'url': f'/internal/squads/?q={b.id}', 'board': b}
        elif r.target_type == 'challenge':
            c = chals.get(r.target_id) or chals_by_board.get(r.target_id)
            if c:
                t = {'label': c.title, 'url': f'/internal/squads/#challenge-{c.id}', 'challenge': c}
        out[r.id] = t
    return out


@superuser_required
def reports(request):
    from squads.models import Report
    status = request.GET.get('status', 'open')
    qs = Report.objects.select_related('reporter')
    if status != 'all':
        qs = qs.filter(status=status)
    page = _paginate(request, qs)
    targets = _report_targets(page)
    counts = dict(Report.objects.values('status').annotate(n=Count('id')).values_list('status', 'n'))
    repeat = dict(Report.objects.filter(status='open').values('target_type', 'target_id')
                  .annotate(n=Count('id')).filter(n__gt=1).values_list('target_id', 'n'))
    rows = [(r, targets[r.id], repeat.get(r.target_id, 1)) for r in page]
    return _page(request, 'internal/reports.html', 'reports', page=page, rows=rows, status=status,
                 status_rows=[(k, counts.get(k, 0)) for k in ('open', 'actioned', 'dismissed')],
                 query=_query_without_page(request))


@superuser_required
@require_POST
def report_action(request, report_id):
    from squads.models import Report
    r = get_object_or_404(Report, pk=report_id)
    status = request.POST.get('status')
    if status not in ('open', 'actioned', 'dismissed'):
        messages.error(request, 'Unknown status.')
    else:
        r.status = status
        r.save(update_fields=['status'])
        record(request, f'report.{status}', f'report:{r.id}', reported=f'{r.target_type}:{r.target_id}')
        messages.success(request, f'Report #{r.id} marked {status}.')
    nav.clear()
    return _back(request, '/internal/inbox/reports/')


@superuser_required
def uninstalls(request):
    from main.models import ExtensionUninstallFeedback, UninstallReason
    reason_display = dict(UninstallReason.choices)
    breakdown = [{'label': reason_display.get(r['reason'], r['reason'] or 'No reason selected'), 'count': r['count']}
                 for r in ExtensionUninstallFeedback.objects.values('reason').annotate(count=Count('id')).order_by('-count')]
    qs = ExtensionUninstallFeedback.objects.order_by('-submitted_at')
    if request.GET.get('comments') == '1':
        qs = qs.exclude(comment='')
    since = timezone.now() - timedelta(days=30)
    return _page(request, 'internal/uninstalls.html', 'uninstalls', breakdown=breakdown, page=_paginate(request, qs),
                 total=ExtensionUninstallFeedback.objects.count(),
                 last30=ExtensionUninstallFeedback.objects.filter(submitted_at__gte=since).count(),
                 comments_only=request.GET.get('comments') == '1', query=_query_without_page(request))


# ── Comms ────────────────────────────────────────────────────────────────

@superuser_required
def comms(request):
    from main.models import AnnouncementLog, EmailPreference, ReleaseLog
    return _page(request, 'internal/comms.html', 'comms',
                 total_users=User.objects.filter(is_active=True).exclude(email='').count(),
                 opted_out_marketing=EmailPreference.objects.filter(marketing_emails=False).count(),
                 opted_out_announcements=EmailPreference.objects.filter(announcement_emails=False).count(),
                 prefs_created=EmailPreference.objects.count(),
                 latest_release=ReleaseLog.objects.order_by('-released_at', '-id').first(),
                 releases=ReleaseLog.objects.order_by('-released_at', '-id')[:6],
                 recent_announcements=AnnouncementLog.objects.select_related('release', 'sent_by')[:12])


# ── Badges ───────────────────────────────────────────────────────────────

@superuser_required
def badges(request):
    from board.models import Achievement, UserAchievement
    include_staff = request.GET.get('staff') == '1'
    users = User.objects.filter(is_active=True)
    if not include_staff:
        users = users.exclude(Q(is_staff=True) | Q(is_superuser=True))
    joined = dict(users.values_list('id', 'date_joined'))
    n_users = len(joined) or 1
    unlocks = defaultdict(list)
    per_user = Counter()
    for uid, ach_id, at in UserAchievement.objects.filter(user_id__in=list(joined)).values_list('user_id', 'achievement_id', 'unlocked_at'):
        unlocks[ach_id].append(max((at - joined[uid]).total_seconds() / 86400, 0))
        per_user[uid] += 1
    rows = []
    for a in Achievement.objects.order_by('category', 'name'):
        days = unlocks.get(a.id, [])
        rows.append({
            'a': a, 'count': len(days), 'pct': round(100 * len(days) / n_users),
            'median_days': round(statistics.median(days), 1) if days else None,
            'p90_days': round(sorted(days)[int(0.9 * (len(days) - 1))], 1) if days else None,
        })
    total = Achievement.objects.count()
    hist = Counter(per_user.get(uid, 0) for uid in joined)
    buckets = [('0', hist.get(0, 0))]
    for lo, hi in ((1, 3), (4, 7), (8, 12), (13, 20), (21, 10 ** 6)):
        label = f'{lo}–{hi}' if hi < 10 ** 6 else f'{lo}+'
        buckets.append((label, sum(v for k, v in hist.items() if lo <= k <= hi)))
    fast = sum(1 for r in rows if r['median_days'] is not None and r['median_days'] <= 3)
    never = sum(1 for r in rows if r['count'] == 0)
    return _page(request, 'internal/badges.html', 'badges', rows=rows, total=total, users=len(joined),
                 buckets=buckets, max_bucket=max([v for _, v in buckets] or [1]) or 1, fast=fast, never=never,
                 include_staff=include_staff)


# ── Feature flags ────────────────────────────────────────────────────────

@superuser_required
def flags(request):
    from squads import flags as f
    over = f.overrides()
    rows = [{'name': n, 'help': f.FLAG_HELP.get(n, ''), 'default': f.default(n),
             'override': None if n not in over else over[n].strip().lower() in f.TRUTHY, 'enabled': f.enabled(n)}
            for n in f.FLAGS]
    history = AdminAction.objects.filter(action__startswith='flag.').select_related('actor')[:20]
    return _page(request, 'internal/flags.html', 'flags', rows=rows, history=history,
                 hosted=getattr(settings, 'HOSTED', False))


@superuser_required
@require_POST
def flag_action(request):
    from squads import flags as f
    name = request.POST.get('name')
    value = {'on': True, 'off': False, 'default': None}.get(request.POST.get('value'), 'bad')
    if name not in f.FLAGS or value == 'bad':
        messages.error(request, 'Unknown flag or value.')
        return redirect('console-flags')
    before = f.enabled(name)
    f.set_override(name, value)
    after = f.enabled(name)
    record(request, 'flag.' + request.POST.get('value'), f'flag:{name}', before=before, after=after)
    messages.success(request, f'{name}: {"on" if after else "off"}'
                              + (' (env default)' if value is None else ' (override)')
                              + '. Other web workers pick it up within a minute.')
    return redirect('console-flags')


# ── Errors ───────────────────────────────────────────────────────────────

def _error_key(text):
    first = (text or '').strip().splitlines()[:1]
    return (first[0] if first else '(empty)')[:160]


@superuser_required
def errors(request):
    from main.models import ErrorLog
    status = request.GET.get('status', 'open')
    qs = ErrorLog.objects.order_by('-created_at')
    if status != 'all':
        qs = qs.filter(status=status)
    q = (request.GET.get('q') or '').strip()
    if q:
        qs = qs.filter(Q(error__icontains=q) | Q(request__icontains=q))
    since = timezone.now() - timedelta(days=7)
    groups = Counter()
    last = {}
    for err, at in qs.values_list('error', 'created_at')[:2000]:
        k = _error_key(err)
        groups[k] += 1
        last[k] = max(last.get(k, at), at)
    counts = dict(ErrorLog.objects.values('status').annotate(n=Count('id')).values_list('status', 'n'))
    return _page(request, 'internal/errors.html', 'errors', page=_paginate(request, qs, 30), status=status, q=q,
                 groups=[{'error': k, 'count': n, 'last': last[k]} for k, n in groups.most_common(12)],
                 status_rows=[(k, counts.get(k, 0)) for k in ('open', 'solved', 'ignored')],
                 week=ErrorLog.objects.filter(created_at__gte=since).count(),
                 query=_query_without_page(request))


@superuser_required
@require_POST
def error_action(request):
    from main.models import ErrorLog, ErrorStatus
    status = request.POST.get('status')
    if status not in ErrorStatus.values:
        messages.error(request, 'Unknown status.')
        return _back(request, '/internal/errors/')
    if request.POST.get('match'):
        key = request.POST['match']
        ids = [e.id for e in ErrorLog.objects.exclude(status=status).only('id', 'error') if _error_key(e.error) == key]
    else:
        ids = [int(i) for i in request.POST.getlist('ids') if i.isdigit()]
    n = ErrorLog.objects.filter(id__in=ids).update(status=status)
    record(request, f'error.{status}', 'errors', count=n, match=request.POST.get('match', '')[:160])
    messages.success(request, f'Marked {n} error{"s" if n != 1 else ""} {status}.')
    nav.clear()
    return _back(request, '/internal/errors/')


# ── Jobs ─────────────────────────────────────────────────────────────────

@superuser_required
def jobs(request):
    from console.jobs import STATE_ORDER, job_rows
    rows = job_rows()
    return _page(request, 'internal/jobs.html', 'jobs', rows=rows, now=timezone.now(),
                 states=sorted(Counter(r['state'] for r in rows).items(), key=lambda kv: STATE_ORDER[kv[0]]))


@superuser_required
@require_POST
def job_action(request):
    from django_celery_beat.models import PeriodicTask
    pt = get_object_or_404(PeriodicTask, pk=request.POST.get('pt_id'))
    op = request.POST.get('op')
    if op == 'run':
        try:
            from StepsWeb.celery import app
            app.send_task(pt.task, args=json.loads(pt.args or '[]'), kwargs=json.loads(pt.kwargs or '{}'),
                          queue=pt.queue or None)
            record(request, 'job.run', f'job:{pt.name}', task=pt.task)
            messages.success(request, f'Queued {pt.task}. Refresh in a moment to see the result.')
        except Exception as exc:
            messages.error(request, f'Could not queue it (is the broker up?): {exc}'[:300])
    elif op in ('enable', 'disable'):
        pt.enabled = op == 'enable'
        pt.save(update_fields=['enabled'])
        record(request, f'job.{op}', f'job:{pt.name}', task=pt.task)
        messages.success(request, f'{pt.name} {op}d.')
    else:
        messages.error(request, 'Unknown action.')
    nav.clear()
    return redirect('console-jobs')


# ── Audit log ────────────────────────────────────────────────────────────

@superuser_required
def audit(request):
    qs = AdminAction.objects.select_related('actor')
    q = (request.GET.get('q') or '').strip()
    if q:
        qs = qs.filter(Q(action__icontains=q) | Q(target__icontains=q))
    return _page(request, 'internal/audit.html', 'audit', page=_paginate(request, qs), q=q,
                 query=_query_without_page(request))
