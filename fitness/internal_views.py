"""Internal dashboard: upload an animation-pipeline bundle, check it, then import it."""
import logging
import shutil
import tempfile
import time
import uuid
from pathlib import Path

from django.db.models import Count, Max, Q
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from console.access import superuser_required
from fitness.inbox import BundleError, import_inbox, log_import, read_import_log, unpack_bundle
from fitness.library import asset_root, library_fixture, static_asset_root
from fitness.models import Exercise

STAGING = Path(tempfile.gettempdir()) / 'mreps-exercise-import'
STAGING_TTL = 24 * 3600
SESSION_KEY = 'exercise_import_tokens'
log = logging.getLogger(__name__)


def _superuser(request):
    return request.user.is_authenticated and request.user.is_superuser


def _cleanup_staging():
    if not STAGING.exists():
        return
    cutoff = time.time() - STAGING_TTL
    for d in STAGING.iterdir():
        if d.is_dir() and d.stat().st_mtime < cutoff:
            shutil.rmtree(d, ignore_errors=True)


def _count(kind, suffix):
    names = set()
    for root in (asset_root(), static_asset_root()):
        if (root / kind).exists():
            names |= {p.name for p in (root / kind).glob(f'*{suffix}')}
    return len(names)


def library_status():
    agg = Exercise.objects.aggregate(
        total=Count('id'), retired=Count('id', filter=Q(retired=True)), version=Max('library_version'))
    root = asset_root()
    return {
        'active': agg['total'] - agg['retired'],
        'retired': agg['retired'],
        'version': agg['version'] or 0,
        'clips': _count('clips', '.glb'),
        'stills': _count('stills', '.png'),
        'mannequin': (root / 'mannequin.glb').exists() or (static_asset_root() / 'mannequin.glb').exists(),
        'library_file': str(library_fixture()),
    }


def _payload(staged, report, dry_run):
    lines = staged.lines() + (report.lines() if report else [])
    ok = report is not None and report.ok
    return {
        'ok': ok,
        'dry_run': dry_run,
        'lines': lines,
        'summary': {
            'created': len(report.created) if report else 0,
            'changed': len(report.changed) if report else 0,
            'retired': len(report.retired) if report else 0,
            'revived': len(report.revived) if report else 0,
            'unchanged': len(report.unchanged) if report else 0,
            'warnings': len(report.warnings) if report else 0,
            'errors': (len(report.errors) if report else 0) + len(staged.errors),
            'version': report.version if report else 0,
        },
    }


def _failure(step, exc):
    """Superuser-only screen: show the real cause instead of a bare 500."""
    log.exception('exercise import %s failed', step)
    hint = ''
    if isinstance(exc, PermissionError):
        hint = f' (the app user cannot write {getattr(exc, "filename", "") or "there"}; check owner/permissions)'
    return JsonResponse({'ok': False, 'lines': [f'ERROR {step} failed: {type(exc).__name__}: {exc}{hint}']},
                        status=500)


def _run(inbox, dry_run, keep_missing):
    root = asset_root()
    staged, report = import_inbox(
        inbox, library_fixture(), root / 'exercises.json', root,
        static_root=static_asset_root(), dry_run=dry_run, keep_missing=keep_missing)
    return _payload(staged, report, dry_run)


@require_GET
@superuser_required
def exercise_import_page(request):
    from console.nav import context as nav_context
    return render(request, 'internal/exercises.html', {
        'status': library_status(),
        'log': read_import_log(asset_root())[:10],
        'library': library_rows(),
        **nav_context(request, 'exercises'),
    })


def library_rows():
    """Every exercise (retired too) as the app's full exercise JSON, plus admin-only flags."""
    from fitness.views import exercise_json
    rows = []
    for ex in Exercise.objects.order_by('name'):
        row = exercise_json(ex, full=True)
        row['flags'] = [f for f, missing in (('no clip', not row['animation'].get('clip_url')),
                                             ('no still', not row['still'])) if missing]
        rows.append(row)
    return rows


@require_POST
def exercise_import_check(request):
    """Upload the bundle, unpack it to a staging folder and dry-run it. Returns a token for apply."""
    if not _superuser(request):
        return HttpResponseForbidden()
    try:
        bundle = request.FILES.get('bundle')     # reading the upload can fail on a bad temp dir
    except Exception as e:
        return _failure('receiving the upload', e)
    if not bundle:
        return JsonResponse({'ok': False, 'lines': ['ERROR no file uploaded']}, status=400)
    _cleanup_staging()
    token = uuid.uuid4().hex
    inbox = STAGING / token
    try:
        skipped = unpack_bundle(bundle, inbox)
    except BundleError as e:
        shutil.rmtree(inbox, ignore_errors=True)
        return JsonResponse({'ok': False, 'lines': [f'ERROR {e}']}, status=400)
    except Exception as e:
        shutil.rmtree(inbox, ignore_errors=True)
        return _failure('unpacking the bundle', e)

    keep_missing = request.POST.get('keep_missing') == '1'
    try:
        data = _run(inbox, dry_run=True, keep_missing=keep_missing)
    except Exception as e:
        shutil.rmtree(inbox, ignore_errors=True)
        return _failure('check', e)
    if skipped:
        data['lines'].insert(0, f'skipped in bundle: {", ".join(skipped[:8])}' + (' ...' if len(skipped) > 8 else ''))
    if data['ok']:
        tokens = request.session.get(SESSION_KEY, {})
        tokens[token] = {'keep_missing': keep_missing, 'name': bundle.name}
        request.session[SESSION_KEY] = tokens
        data['token'] = token
    else:
        shutil.rmtree(inbox, ignore_errors=True)
    return JsonResponse(data)


@require_POST
def exercise_import_apply(request, token):
    """Import a bundle that passed its check in this session."""
    if not _superuser(request):
        return HttpResponseForbidden()
    tokens = request.session.get(SESSION_KEY, {})
    meta = tokens.pop(token, None)
    request.session[SESSION_KEY] = tokens
    inbox = STAGING / token
    if meta is None or not inbox.is_dir():
        return JsonResponse({'ok': False, 'lines': ['ERROR this upload expired; upload it again']}, status=410)
    try:
        data = _run(inbox, dry_run=False, keep_missing=meta['keep_missing'])
    except Exception as e:
        return _failure('import', e)
    finally:
        shutil.rmtree(inbox, ignore_errors=True)
    try:
        _log(request, meta, data)
    except Exception:
        log.exception('could not write the import log')
    data['status'] = library_status()
    return JsonResponse(data)


def _log(request, meta, data):
    log_import(asset_root(), {
        'at': timezone.now().isoformat(timespec='seconds'),
        'by': request.user.email or request.user.username,
        'file': meta['name'],
        'ok': data['ok'],
        **data['summary'],
    })
