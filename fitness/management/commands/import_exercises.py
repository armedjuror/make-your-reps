from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from fitness.inbox import import_inbox
from fitness.library import REPO_FIXTURE, asset_root, import_file, library_fixture, static_asset_root


class Command(BaseCommand):
    help = ('Validate exercises.json against fitness/schemas/exercise.schema.json and its assets, '
            'then upsert by id. Ids missing from the file are retired, never deleted. '
            'With --inbox, first unpack an animation-pipeline export (batch JSONs, mannequin.glb, '
            'clip and still zips) into MEDIA_ROOT/fitness/ and merge it into the library file.')

    def add_arguments(self, parser):
        parser.add_argument('path', nargs='?', help=f'Library file (default: {REPO_FIXTURE}; with --inbox, '
                                                    'the server copy MEDIA_ROOT/fitness/exercises.json)')
        parser.add_argument('--inbox', help='Folder with exercises_batch_*.json, mannequin.glb and the zips')
        parser.add_argument('--dry-run', action='store_true', help='Validate and print the diff; change nothing')
        parser.add_argument('--keep-missing', action='store_true',
                            help='Do not retire exercises that are absent from the file (partial batches)')

    def handle(self, path, inbox, dry_run, keep_missing, **opts):
        if inbox:
            return self.handle_inbox(Path(inbox), path, dry_run, keep_missing)
        path = path or str(REPO_FIXTURE)
        if not Path(path).exists():
            raise CommandError(f'{path} not found')
        report = import_file(path, dry_run=dry_run, retire_missing=not keep_missing)
        self.finish(report, dry_run)

    def handle_inbox(self, inbox, path, dry_run, keep_missing):
        if not inbox.is_dir():
            raise CommandError(f'{inbox} is not a folder')
        root = asset_root()
        fixture_in = Path(path) if path else library_fixture()
        fixture_out = Path(path) if path else root / 'exercises.json'
        staged, report = import_inbox(inbox, fixture_in, fixture_out, root, static_root=static_asset_root(),
                                      dry_run=dry_run, keep_missing=keep_missing)
        for line in staged.lines():
            self.stdout.write(line)
        if report is None:
            raise CommandError(f'{len(staged.errors)} error(s) reading the inbox; nothing staged')
        self.finish(report, dry_run)
        if not dry_run:
            self.stdout.write(f'Assets in {root}, library file {fixture_out}.')

    def finish(self, report, dry_run):
        for line in report.lines():
            self.stdout.write(line)
        if not report.ok:
            raise CommandError(f'{len(report.errors)} error(s); nothing imported')
        self.stdout.write(self.style.SUCCESS('Dry run: nothing written' if dry_run else 'Imported'))
