"""
Unpack an animation-pipeline export into the library contract.

An inbox folder holds what the pipeline produces:

    exercises_batch_*.json   metadata + keyframe source, one file per batch
    mannequin.glb            shared model (optional)
    *.zip                    clips (<id>.glb) and stills (<id>.png), any folder layout inside

``stage_inbox`` copies the assets into the library asset folder (MEDIA_ROOT/fitness) and merges
the batch entries into the library file (batch wins on the same id, every other
entry is kept). The caller then runs the normal import on that file.
"""
import json
import re
import shutil
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from fitness.library import asset_root, load_schema

ASSET_NAME = re.compile(r'^[a-z0-9_]+\.(glb|png)$')
BATCH_GLOB = 'exercises_batch_*.json'
BUNDLE_MEMBER = re.compile(r'^(exercises_batch_[A-Za-z0-9_-]+\.json|[A-Za-z0-9_.-]+\.zip|mannequin\.glb)$')
MAX_BUNDLE_BYTES = 1024 ** 3            # 1 GB uncompressed, whole bundle
MAX_ASSET_BYTES = 50 * 1024 ** 2        # 50 MB per clip/still/mannequin
MAX_MEMBERS = 5000


@dataclass
class StageReport:
    batches: list = field(default_factory=list)
    entries: int = 0
    clips: int = 0
    stills: int = 0
    mannequin: bool = False
    skipped: list = field(default_factory=list)     # zip members that were not <id>.glb / <id>.png
    dropped: dict = field(default_factory=dict)     # id -> pipeline-only keys left out of the contract
    errors: list = field(default_factory=list)

    def lines(self):
        out = [f'batches: {", ".join(self.batches) or "none"}',
               f'{self.entries} exercise(s), {self.clips} clip(s), {self.stills} still(s)'
               + (', mannequin.glb' if self.mannequin else '')]
        if self.skipped:
            out.append(f'skipped {len(self.skipped)} zip member(s): {", ".join(self.skipped[:5])}'
                       + (' ...' if len(self.skipped) > 5 else ''))
        keys = sorted({k for ks in self.dropped.values() for k in ks})
        if keys:
            out.append(f'pipeline-only keys not imported: {", ".join(keys)}')
        out += [f'ERROR {e}' for e in self.errors]
        return out


def _batch_entries(doc):
    """A batch file is a list, or a dict holding the list under a common key."""
    if isinstance(doc, list):
        return doc
    for key in ('exercises', 'items', 'entries', 'data'):
        if isinstance(doc.get(key), list):
            return doc[key]
    raise ValueError('no exercise list found (expected a list, or "exercises": [...])')


def _as_list(value):
    """'One sentence.' -> ['One sentence.']; None -> []; lists pass through."""
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    return list(value)


def _settings(value):
    if isinstance(value, str):
        value = [v.strip() for v in re.split(r'[|,/]', value) if v.strip()]
    value = [v.lower() for v in (value or [])]
    if any(v in ('both', 'any', 'all') for v in value):
        return ['home', 'gym']
    return [v for v in ('home', 'gym') if v in value] or ['home', 'gym']


def to_contract(entry, contract_keys):
    """Map one pipeline entry to the library contract. Returns (item, dropped_keys)."""
    flat = dict(entry)
    for nest in ('metadata', 'meta'):                       # {"metadata": {...}, "source": {...}}
        if isinstance(flat.get(nest), dict):
            flat = {**flat.pop(nest), **flat}
    source = flat.get('source') if isinstance(flat.get('source'), dict) else {}
    anim = dict(flat.get('animation') or {})

    muscles = flat.get('muscles') or anim.get('muscles') or source.get('muscles') or {}
    flat.setdefault('primary_muscles', muscles.get('primary', []))
    flat.setdefault('secondary_muscles', muscles.get('secondary', []))
    if 'id' not in flat and 'exercise_id' in flat:
        flat['id'] = flat['exercise_id']
    # Pipeline field names -> contract names
    for src, dst in (('setting', 'settings'), ('regression_id', 'regression'), ('progression_id', 'progression')):
        if flat.get(dst) is None and src in flat:
            flat[dst] = flat.pop(src)
    flat['settings'] = _settings(flat.get('settings'))
    for key in ('avoid', 'steps', 'aliases', 'contraindications', 'equipment'):
        flat[key] = _as_list(flat.get(key))

    ex_id = flat['id']
    loop_ms = int(anim.get('loop_ms', flat.get('loop_ms', source.get('loop_ms', 3000))))
    if flat.get('sec_per_rep') is None:
        # Timed moves have no rep pace in the export; one animation loop is the natural unit
        flat['sec_per_rep'] = min(20.0, max(0.5, round(loop_ms / 1000 * 2) / 2))
    camera = anim.get('camera', flat.get('camera', source.get('camera', 'front')))
    if isinstance(camera, dict) and 'default' in camera:
        camera = camera['default']
    if flat.get('alternating') or anim.get('alternating'):
        # One clip covers both sides: never split into right/left sets, never mirrored (contract: dead_bug)
        side = 'both'
        flat['unilateral'] = False
    else:
        side = anim.get('side') or flat.get('side') or ('right' if flat.get('unilateral') else 'both')
    flat['animation'] = {
        'clip': f'clips/{ex_id}.glb',
        'loop_ms': loop_ms,
        'camera': camera,
        'peak': float(anim.get('peak', flat.get('peak', source.get('peak', 0.5)))),
        'still': f'stills/{ex_id}.png',
        'side': side,
    }
    item = {k: flat.get(k) for k in contract_keys}
    dropped = sorted(k for k in flat if k not in contract_keys)
    return item, dropped


def _extract(zip_path, dest_root, report):
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            member = PurePosixPath(info.filename.replace('\\', '/'))
            name = member.name                             # flatten; never trust the member's path
            if '__MACOSX' in member.parts or name.startswith('._') or name == '.DS_Store':
                continue                                   # macOS zip noise
            if '..' in member.parts or member.is_absolute() or not ASSET_NAME.match(name):
                report.skipped.append(info.filename)
                continue
            if info.file_size > MAX_ASSET_BYTES:
                report.skipped.append(f'{info.filename} (over 50 MB)')
                continue
            kind = 'clips' if name.endswith('.glb') else 'stills'
            if name == 'mannequin.glb':
                target = dest_root / name
                report.mannequin = True
            else:
                target = dest_root / kind / name
                setattr(report, kind, getattr(report, kind) + 1)
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, 'wb') as out:
                shutil.copyfileobj(src, out)


def stage_inbox(inbox, fixture_path, dest_root=None):
    """Copy assets into ``dest_root`` and write the merged fixture. Returns (report, items).

    Nothing is written when a batch cannot be read or mapped."""
    inbox, report = Path(inbox), StageReport()
    dest_root = Path(dest_root) if dest_root else asset_root()
    contract_keys = list(load_schema()['properties'])

    merged = {}
    for path in sorted(inbox.glob(BATCH_GLOB), key=lambda p: [int(t) if t.isdigit() else t
                                                              for t in re.split(r'(\d+)', p.name)]):
        report.batches.append(path.name)
        try:
            entries = _batch_entries(json.loads(path.read_text()))
        except (ValueError, json.JSONDecodeError) as e:
            report.errors.append(f'{path.name}: {e}')
            continue
        for n, entry in enumerate(entries):
            try:
                item, dropped = to_contract(entry, contract_keys)
            except (KeyError, TypeError, ValueError) as e:
                report.errors.append(f'{path.name} #{n}: cannot map ({e})')
                continue
            merged[item['id']] = item
            if dropped:
                report.dropped[item['id']] = dropped
    if not report.batches:
        report.errors.append(f'no {BATCH_GLOB} in {inbox}')
    report.entries = len(merged)
    if report.errors:
        return report, []

    fixture_path = Path(fixture_path)
    current = json.loads(fixture_path.read_text()) if fixture_path.exists() else []
    by_id = {i['id']: i for i in current}
    by_id.update(merged)
    items = sorted(by_id.values(), key=lambda i: i['id'])

    dest_root.mkdir(parents=True, exist_ok=True)
    if (inbox / 'mannequin.glb').exists():
        shutil.copy2(inbox / 'mannequin.glb', dest_root / 'mannequin.glb')
        report.mannequin = True
    for z in sorted(inbox.glob('*.zip')):
        try:
            _extract(z, dest_root, report)
        except zipfile.BadZipFile as e:
            report.errors.append(f'{z.name}: not a zip file ({e})')
    fixture_path.parent.mkdir(parents=True, exist_ok=True)
    fixture_path.write_text(json.dumps(items, indent=1, ensure_ascii=False) + '\n')
    return report, items


# ── Bundle upload (internal dashboard) ─────────────────────



class BundleError(ValueError):
    pass


def unpack_bundle(bundle, inbox):
    """Unpack the uploaded zip (batch JSONs, clips zip, stills zip, mannequin.glb) into ``inbox``.

    Members are flattened; anything that is not a batch JSON, a zip or mannequin.glb is skipped.
    Returns the list of skipped member names."""
    inbox = Path(inbox)
    inbox.mkdir(parents=True, exist_ok=True)
    skipped, total = [], 0
    try:
        zf = zipfile.ZipFile(bundle)
    except zipfile.BadZipFile as e:
        raise BundleError(f'not a zip file ({e})')
    with zf:
        members = [m for m in zf.infolist() if not m.is_dir()]
        if len(members) > MAX_MEMBERS:
            raise BundleError(f'{len(members)} files in the bundle; the limit is {MAX_MEMBERS}')
        for info in members:
            member = PurePosixPath(info.filename.replace('\\', '/'))
            name = member.name
            if '__MACOSX' in member.parts or name.startswith('._') or name == '.DS_Store':
                continue                                   # macOS zip noise
            if '..' in member.parts or member.is_absolute() or not BUNDLE_MEMBER.match(name):
                skipped.append(info.filename)
                continue
            total += info.file_size
            if total > MAX_BUNDLE_BYTES:
                raise BundleError('bundle is larger than 1 GB uncompressed')
            with zf.open(info) as src, open(inbox / name, 'wb') as out:
                shutil.copyfileobj(src, out)
    return skipped


# ── One entry point for the command and the dashboard ──────

def import_inbox(inbox, fixture_in, fixture_out, root, static_root=None, dry_run=False, keep_missing=False):
    """Rehearse the whole import in a temporary copy; apply it for real only when that passes.

    Returns (stage_report, import_report). ``import_report`` is None when the inbox itself could not
    be read. Nothing under ``root``, ``fixture_out`` or the database changes unless both reports are
    clean and ``dry_run`` is False."""
    import tempfile
    from fitness.library import import_items

    root, fixture_in, fixture_out = Path(root), Path(fixture_in), Path(fixture_out)
    extra = [Path(static_root)] if static_root else []
    tmp = Path(tempfile.mkdtemp(prefix='exercises-'))
    try:
        if root.exists():
            shutil.copytree(root, tmp / 'fitness')
        tmp_fixture = tmp / 'exercises.json'
        if fixture_in.exists():
            shutil.copy2(fixture_in, tmp_fixture)
        staged, items = stage_inbox(inbox, tmp_fixture, dest_root=tmp / 'fitness')
        if staged.errors:
            return staged, None
        report = import_items(items, dry_run=True, retire_missing=not keep_missing,
                              root=tmp / 'fitness', extra_roots=extra)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if dry_run or not report.ok:
        return staged, report

    if fixture_in != fixture_out and fixture_in.exists() and not fixture_out.exists():
        fixture_out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(fixture_in, fixture_out)
    staged, items = stage_inbox(inbox, fixture_out, dest_root=root)
    report = import_items(items, retire_missing=not keep_missing, root=root, extra_roots=extra)
    return staged, report


def log_import(root, entry, keep=20):
    """Append ``entry`` to root/import_log.json (newest first, last ``keep`` runs)."""
    path = Path(root) / 'import_log.json'
    try:
        log = json.loads(path.read_text())
    except (OSError, ValueError):
        log = []
    log = [entry] + log[:keep - 1]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(log, indent=1, ensure_ascii=False))
    return log


def read_import_log(root):
    try:
        return json.loads((Path(root) / 'import_log.json').read_text())
    except (OSError, ValueError):
        return []
