from django.apps import AppConfig


class SquadsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'squads'

    def ready(self):
        from squads import signals  # noqa: F401  (ledger, personal boards, deletion)
        from django.db.models.signals import post_delete, post_save

        from main.models import Config
        from squads.flags import clear_cache
        post_save.connect(clear_cache, sender=Config, dispatch_uid='squads-flag-cache-save')
        post_delete.connect(clear_cache, sender=Config, dispatch_uid='squads-flag-cache-delete')
