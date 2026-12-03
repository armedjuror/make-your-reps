"""import_exercises --inbox: pipeline batches + zips -> static/fitness + exercises.json -> import."""
import json
import shutil
import tempfile
import zipfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.management import CommandError, call_command
from django.test import TestCase

from fitness.inbox import to_contract
from fitness.library import load_schema, static_asset_root
from fitness.models import Exercise

from .base import FIXTURE
from .test_library import make_glb

ITEMS = json.loads(FIXTURE.read_text())
KEYS = list(load_schema()['properties'])
CMD = 'fitness.management.commands.import_exercises'
SEED = static_asset_root()


def pipeline_entry(item, **extra):
    """An exercise as the animation pipeline writes it: metadata nested, keyframe source alongside."""
    meta = {k: v for k, v in item.items() if k not in ('animation', 'primary_muscles', 'secondary_muscles')}
    anim = item['animation']
    return {
        'metadata': meta,
        'exercise_id': item['id'],
        'loop_ms': anim['loop_ms'],
        'camera': {'default': anim['camera']},
        'peak': anim['peak'],
        'muscles': {'primary': item['primary_muscles'], 'secondary': item['secondary_muscles']},
        'keyframes': [{'at': 0, 'bones': {}}],
        'props': [],
        'unilateral': item['unilateral'],
        'side': anim.get('side'),
        **extra,
    }


class InboxTest(TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.static = self.tmp / 'static' / 'fitness'
        self.static.mkdir(parents=True)
        self.fixture = self.tmp / 'exercises.json'
        self.fixture.write_text('[]')
        self.inbox = self.tmp / 'inbox'
        self.inbox.mkdir()

    def write_inbox(self, items, batch=1, extra=None):
        (self.inbox / f'exercises_batch_{batch}.json').write_text(
            json.dumps([pipeline_entry(i, **(extra or {})) for i in items]))
        with zipfile.ZipFile(self.inbox / 'stills.zip', 'w') as z:
            for i in items:
                z.write(SEED / 'stills' / f'{i["id"]}.png', f'out/stills/{i["id"]}.png')
            z.writestr('out/stills/.DS_Store', b'')
        clip = self.tmp / 'clip.glb'
        make_glb(clip, ['root'])
        with zipfile.ZipFile(self.inbox / 'clips.zip', 'w') as z:
            for i in items:
                z.write(clip, f'clips/{i["id"]}.glb')
            z.writestr('../../evil.glb', b'x')            # path traversal must be flattened or skipped

    def run_cmd(self, *args):
        out = StringIO()
        with mock.patch(f'{CMD}.asset_root', return_value=self.static), \
                mock.patch(f'{CMD}.static_asset_root', return_value=self.tmp / 'no-seed'):
            call_command('import_exercises', str(self.fixture), '--inbox', str(self.inbox), *args, stdout=out)
        return out.getvalue()

    def test_to_contract_strips_pipeline_keys_and_builds_animation(self):
        item, dropped = to_contract(pipeline_entry(ITEMS[0], alternating=False), KEYS)
        self.assertEqual(item, ITEMS[0])
        self.assertIn('keyframes', dropped)

    def test_alternating_forces_side_both(self):
        item, _ = to_contract(pipeline_entry(ITEMS[0], alternating=True, side='right'), KEYS)
        self.assertEqual(item['animation']['side'], 'both')

    def test_dry_run_changes_nothing(self):
        self.write_inbox(ITEMS)
        out = self.run_cmd('--dry-run')
        self.assertIn('Dry run', out)
        self.assertEqual(Exercise.objects.count(), 0)
        self.assertEqual(self.fixture.read_text(), '[]')
        self.assertFalse((self.static / 'clips').exists())

    def test_import_stages_assets_merges_fixture_and_upserts(self):
        self.write_inbox(ITEMS)
        self.run_cmd()
        self.assertEqual(Exercise.objects.count(), len(ITEMS))
        self.assertEqual(len(list((self.static / 'clips').glob('*.glb'))), len(ITEMS))
        self.assertEqual(len(list((self.static / 'stills').glob('*.png'))), len(ITEMS))
        self.assertFalse((self.tmp / 'evil.glb').exists())
        self.assertEqual(json.loads(self.fixture.read_text()), sorted(ITEMS, key=lambda i: i['id']))

    def test_second_batch_keeps_first(self):
        self.write_inbox(ITEMS[:6], batch=1)
        self.run_cmd()
        (self.inbox / 'exercises_batch_1.json').unlink()
        self.write_inbox(ITEMS[6:], batch=2)
        self.run_cmd()
        self.assertEqual(Exercise.objects.filter(retired=False).count(), len(ITEMS))

    def test_missing_still_aborts_before_anything_lands(self):
        self.write_inbox(ITEMS)
        with zipfile.ZipFile(self.inbox / 'stills.zip', 'w') as z:
            z.writestr('readme.txt', 'no stills')
        with self.assertRaises(CommandError):
            self.run_cmd()
        self.assertEqual(Exercise.objects.count(), 0)
        self.assertEqual(self.fixture.read_text(), '[]')
        self.assertFalse((self.static / 'clips').exists())


class DashboardImportTest(TestCase):
    """/internal/exercises/: superuser-only upload, check, then apply."""
    def setUp(self):
        from django.contrib.auth.models import User
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.media = self.tmp / 'media' / 'fitness'
        self.admin = User.objects.create_superuser('boss', 'boss@example.com', 'pw')
        self.user = User.objects.create_user('joe', 'joe@example.com', 'pw')
        mod = 'fitness.internal_views'
        for target, value in [(f'{mod}.asset_root', self.media), (f'{mod}.static_asset_root', self.tmp / 'no-seed'),
                              (f'{mod}.library_fixture', self.tmp / 'seed.json')]:
            p = mock.patch(target, return_value=value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch(f'{mod}.STAGING', self.tmp / 'staging')
        p.start()
        self.addCleanup(p.stop)
        (self.tmp / 'seed.json').write_text('[]')

    def bundle(self, items):
        inner = self.tmp / 'inner'
        inner.mkdir(exist_ok=True)
        with zipfile.ZipFile(inner / 'stills.zip', 'w') as z:
            for i in items:
                z.write(SEED / 'stills' / f'{i["id"]}.png', f'stills/{i["id"]}.png')
        clip = self.tmp / 'clip.glb'
        make_glb(clip, ['root'])
        with zipfile.ZipFile(inner / 'clips.zip', 'w') as z:
            for i in items:
                z.write(clip, f'clips/{i["id"]}.glb')
        path = self.tmp / 'bundle.zip'
        with zipfile.ZipFile(path, 'w') as z:
            z.writestr('export/exercises_batch_1.json', json.dumps([pipeline_entry(i) for i in items]))
            z.write(inner / 'stills.zip', 'export/stills.zip')
            z.write(inner / 'clips.zip', 'export/clips.zip')
            z.writestr('export/notes.txt', 'ignored')
        return path

    def check(self, path):
        with open(path, 'rb') as f:
            return self.client.post('/internal/exercises/check/', {'bundle': f, 'keep_missing': '1'})

    def test_non_superuser_forbidden(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get('/internal/exercises/').status_code, 403)
        self.assertEqual(self.client.post('/internal/exercises/check/').status_code, 403)

    def test_page_renders(self):
        self.client.force_login(self.admin)
        res = self.client.get('/internal/exercises/')
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Upload a bundle')
        self.assertContains(res, 'id="library-data"')

    def test_library_lists_every_exercise_with_flags(self):
        from fitness.internal_views import library_rows
        from fitness.library import import_items
        import_items(copy_items := json.loads(FIXTURE.read_text()))
        rows = library_rows()
        self.assertEqual(len(rows), len(copy_items))
        self.assertTrue(all('no clip' in r['flags'] for r in rows))      # the seed ships stills only

    def test_check_then_apply(self):
        self.client.force_login(self.admin)
        data = self.check(self.bundle(ITEMS)).json()
        self.assertTrue(data['ok'], data['lines'])
        self.assertEqual(data['summary']['created'], len(ITEMS))
        self.assertEqual(Exercise.objects.count(), 0)                 # check never writes
        res = self.client.post(f'/internal/exercises/apply/{data["token"]}/').json()
        self.assertTrue(res['ok'], res['lines'])
        self.assertEqual(Exercise.objects.count(), len(ITEMS))
        self.assertEqual(len(list((self.media / 'clips').glob('*.glb'))), len(ITEMS))
        self.assertTrue((self.media / 'exercises.json').exists())
        self.assertEqual(res['status']['active'], len(ITEMS))
        # token is single-use
        again = self.client.post(f'/internal/exercises/apply/{data["token"]}/')
        self.assertEqual(again.status_code, 410)

    def test_bad_bundle_has_no_token(self):
        self.client.force_login(self.admin)
        path = self.tmp / 'bad.zip'
        path.write_bytes(b'not a zip')
        res = self.check(path)
        self.assertEqual(res.status_code, 400)
        self.assertNotIn('token', res.json())

    def test_server_error_is_reported_not_a_bare_500(self):
        self.client.force_login(self.admin)
        err = PermissionError(13, 'Permission denied', '/srv/media/fitness')
        with mock.patch('fitness.internal_views.import_inbox', side_effect=err):
            res = self.check(self.bundle(ITEMS[:1]))
        self.assertEqual(res.status_code, 500)
        self.assertIn('cannot write /srv/media/fitness', res.json()['lines'][0])

    def test_missing_stills_fail_check(self):
        self.client.force_login(self.admin)
        path = self.tmp / 'nostills.zip'
        with zipfile.ZipFile(path, 'w') as z:
            z.writestr('exercises_batch_1.json', json.dumps([pipeline_entry(i) for i in ITEMS]))
        data = self.check(path).json()
        self.assertFalse(data['ok'])
        self.assertNotIn('token', data)


class PipelineShapeTest(TestCase):
    """The field names and types the animation pipeline actually exports."""
    def entry(self, **over):
        item = {k: v for k, v in ITEMS[0].items() if k not in ('settings', 'regression', 'progression')}
        item.update(setting=['home', 'gym'], regression_id=None, progression_id=None,
                    avoid='Shrugging your shoulders.', sec_per_rep=None,
                    animation={'exercise_id': item['id'], 'loop_ms': 6000, 'camera': {'default': 'front'},
                               'side': None, 'alternating': False, 'peak': 0.25, 'keyframes': [], 'props': []})
        item.update(over)
        return item

    def test_maps_pipeline_names_and_types(self):
        item, dropped = to_contract(self.entry(regression_id='band_squat'), KEYS)
        self.assertEqual(item['settings'], ['home', 'gym'])
        self.assertEqual(item['regression'], 'band_squat')
        self.assertEqual(item['avoid'], ['Shrugging your shoulders.'])
        self.assertEqual(item['sec_per_rep'], 6.0)                      # timed move: one loop
        self.assertEqual(item['animation']['camera'], 'front')
        self.assertEqual(item['animation']['side'], 'both')
        self.assertNotIn('setting', dropped)

    def test_alternating_is_one_clip_not_split(self):
        e = self.entry(unilateral=True)
        e['animation']['alternating'] = True
        item, _ = to_contract(e, KEYS)
        self.assertEqual(item['animation']['side'], 'both')
        self.assertFalse(item['unilateral'])

    def test_rep_pace_kept(self):
        item, _ = to_contract(self.entry(sec_per_rep=3), KEYS)
        self.assertEqual(item['sec_per_rep'], 3)
