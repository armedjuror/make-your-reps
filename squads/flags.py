"""
Feature flags, one per build track. Defaults come from settings.FEATURE_FLAGS;
a Config row ``flag_<name>`` (value 'on' / 'off') overrides at runtime.
"""
from functools import wraps

from django.conf import settings
from django.http import JsonResponse

FLAGS = (
    'squads',          # squads core: create, invite, join, roles
    'squad_items',     # habits, todos, trackers on squads; linking
    'otp_login',       # email OTP sign-up and login
    'notifications',   # web push, email fallback, caps
    'streaks',         # squad streak, heatmap, nudges, away
    'leaderboard',     # points, goals, MVP
    'focus',           # scheduled focus sessions
    'challenges',      # challenges and Discover
    'share',           # recap image, completion card, public pages
    'plan_limits',     # PLAN_LIMITS enforcement
    'safety',          # block, report, export
)


FLAG_HELP = {
    'squads': 'Squads core: create, invite, join, roles',
    'squad_items': 'Habits, todos and trackers on squads; linking',
    'otp_login': 'Email OTP sign-up and login',
    'notifications': 'Web push, email fallback, caps',
    'streaks': 'Squad streak, heatmap, nudges, away',
    'leaderboard': 'Points, goals, MVP',
    'focus': 'Scheduled squad focus sessions',
    'challenges': 'Challenges and Discover',
    'share': 'Recap image, completion card, public pages',
    'plan_limits': 'PLAN_LIMITS enforcement (hosted only)',
    'safety': 'Block, report, export',
}
TRUTHY = ('1', 'on', 'true', 'yes')
CACHE_KEY = 'squads:flag-overrides'
CACHE_SECONDS = 60


def overrides():
    """{flag: raw value} from Config rows flag_<name>, cached briefly. Saving a Config row clears it."""
    from django.core.cache import cache
    data = cache.get(CACHE_KEY)
    if data is None:
        try:
            from main.models import Config
            data = {row.key[len('flag_'):]: row.value for row in Config.objects.filter(key__startswith='flag_')}
        except Exception:
            return {}
        cache.set(CACHE_KEY, data, CACHE_SECONDS)
    return data


def clear_cache(*args, **kwargs):
    from django.core.cache import cache
    cache.delete(CACHE_KEY)


def default(name):
    return bool(getattr(settings, 'FEATURE_FLAGS', {}).get(name, True))


def enabled(name):
    raw = overrides().get(name)
    if raw is not None:
        return raw.strip().lower() in TRUTHY
    return default(name)


def all_flags():
    return {name: enabled(name) for name in FLAGS}


def set_override(name, value):
    """value True/False writes flag_<name> = on/off; None removes the override (back to the env default)."""
    from main.models import Config
    if name not in FLAGS:
        raise ValueError(f'Unknown flag {name}')
    if value is None:
        Config.objects.filter(key=f'flag_{name}').delete()
    else:
        Config.objects.update_or_create(key=f'flag_{name}', defaults={'value': 'on' if value else 'off'})
    clear_cache()


def flag_required(name):
    """Decorator for function views and APIView methods."""
    def deco(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not enabled(name):
                return JsonResponse({'status': 'failed', 'error': 'This feature is not available yet'}, status=404)
            return fn(*args, **kwargs)
        return wrapper
    return deco
