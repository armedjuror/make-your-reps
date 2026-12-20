import json

from django.core.management.base import BaseCommand, CommandError

from prep.models import BankRelease


class Command(BaseCommand):
    help = 'Import a Software Prep Companion problem bank (bank.json from the extension repo) as a release.'

    def add_arguments(self, parser):
        parser.add_argument('path')

    def handle(self, path, **opts):
        try:
            with open(path) as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            raise CommandError(f'cannot read {path}: {e}')
        if not isinstance(data, dict) or 'version' not in data or not isinstance(data.get('items'), list):
            raise CommandError('not a bank.json (needs version and items)')
        rel, created = BankRelease.objects.update_or_create(version=data['version'], defaults={'data': data})
        self.stdout.write(f'{"imported" if created else "updated"} bank {rel.version}: {len(data["items"])} items')
