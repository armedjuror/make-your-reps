"""Manage the app's single Strava webhook subscription.

  python manage.py strava_webhook view
  python manage.py strava_webhook create [--callback URL]   # needs STRAVA_VERIFY_TOKEN; prints the id
  python manage.py strava_webhook delete <id>

Put the printed id in STRAVA_SUBSCRIPTION_ID so events from other subscriptions are rejected.
"""
import requests
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

URL = 'https://www.strava.com/api/v3/push_subscriptions'


class Command(BaseCommand):
    help = 'View, create or delete the Strava webhook subscription'

    def add_arguments(self, parser):
        parser.add_argument('action', choices=['view', 'create', 'delete'])
        parser.add_argument('id', nargs='?')
        parser.add_argument('--callback', default=f'{settings.SITE_URL}/integrations/strava/webhook')

    def handle(self, action, id=None, callback=None, **_):
        creds = {'client_id': settings.STRAVA_CLIENT_ID, 'client_secret': settings.STRAVA_CLIENT_SECRET}
        if not all(creds.values()):
            raise CommandError('Set STRAVA_CLIENT_ID and STRAVA_CLIENT_SECRET')
        if action == 'view':
            r = requests.get(URL, params=creds, timeout=15)
        elif action == 'create':
            if not settings.STRAVA_VERIFY_TOKEN:
                raise CommandError('Set STRAVA_VERIFY_TOKEN')
            r = requests.post(URL, data={**creds, 'callback_url': callback,
                                         'verify_token': settings.STRAVA_VERIFY_TOKEN}, timeout=30)
        else:
            if not id:
                raise CommandError('Give the subscription id')
            r = requests.delete(f'{URL}/{id}', params=creds, timeout=15)
        self.stdout.write(f'{r.status_code} {r.text}')
