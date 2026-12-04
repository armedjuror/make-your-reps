"""Sidebar sections and the attention counts shown beside them."""
from datetime import timedelta

from django.core.cache import cache
from django.utils import timezone

NAV = [
    ('Overview', [
        ('overview', 'Overview', '/internal/'),
    ]),
    ('Analytics', [
        ('growth', 'Growth & retention', '/internal/analytics/growth/'),
        ('adoption', 'Feature adoption', '/internal/analytics/adoption/'),
        ('usage', 'Usage (PostHog)', '/internal/analytics/usage/'),
    ]),
    ('People', [
        ('users', 'Users', '/internal/users/'),
        ('plans', 'Plans', '/internal/plans/'),
        ('squads', 'Squads & challenges', '/internal/squads/'),
    ]),
    ('Inbox', [
        ('feedback', 'Feedback', '/internal/inbox/feedback/'),
        ('reports', 'Reports', '/internal/inbox/reports/'),
        ('uninstalls', 'Uninstall feedback', '/internal/inbox/uninstalls/'),
    ]),
    ('Operate', [
        ('comms', 'Email & releases', '/internal/comms/'),
        ('exercises', 'Exercise library', '/internal/exercises/'),
        ('badges', 'Badges', '/internal/badges/'),
        ('flags', 'Feature flags', '/internal/flags/'),
    ]),
    ('System', [
        ('errors', 'Errors', '/internal/errors/'),
        ('jobs', 'Jobs', '/internal/jobs/'),
        ('audit', 'Audit log', '/internal/audit/'),
    ]),
]

CACHE_KEY = 'console:attention'


def attention(refresh=False):
    """Counts that need a human: {nav key: n}. Cached for a minute."""
    data = None if refresh else cache.get(CACHE_KEY)
    if data is not None:
        return data
    from board.models import Feedback
    from main.models import ErrorLog
    from squads.models import Report, UserPlan
    data = {
        'feedback': Feedback.objects.filter(status='new').count(),
        'reports': Report.objects.filter(status='open').count(),
        'errors': ErrorLog.objects.filter(status='open').count(),
        'plans': UserPlan.objects.exclude(plan='free').filter(
            paid_until__isnull=False, paid_until__lte=timezone.now() + timedelta(days=7)).count(),
    }
    try:
        from console.jobs import job_rows
        data['jobs'] = sum(1 for r in job_rows() if r['state'] in ('failing', 'overdue'))
    except Exception:
        data['jobs'] = 0
    cache.set(CACHE_KEY, data, 60)
    return data


def clear():
    cache.delete(CACHE_KEY)


def context(request, active):
    counts = attention()
    sections = [(title, [{'key': k, 'label': lbl, 'url': url, 'count': counts.get(k, 0), 'active': k == active}
                         for k, lbl, url in items]) for title, items in NAV]
    return {'nav_sections': sections, 'nav_active': active, 'attention': counts}
