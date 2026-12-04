from functools import wraps
from urllib.parse import quote

from django.http import HttpResponseForbidden
from django.shortcuts import redirect


def superuser_required(view):
    """Logged out: off to the admin login and back. Logged in but not a superuser: 403."""
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect(f'/admin/login/?next={quote(request.get_full_path())}')
        if not request.user.is_superuser:
            return HttpResponseForbidden('Superusers only.')
        return view(request, *args, **kwargs)
    return wrapper
