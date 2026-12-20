"""
Software Prep Companion integration: the extension's synced records, its connection, the prep
habit's schedule, the AI-parsed profile and problem-bank releases. MYR does not model problems or
applications relationally: records are opaque JSON owned by the extension (schema_version tagged).
"""
from django.contrib.auth.models import User
from django.db import models


class ConnectionState(models.TextChoices):
    ACTIVE = 'active'
    DISCONNECTED = 'disconnected'   # uninstalled or no sync for a while; habit paused, prompt shown
    ARCHIVED = 'archived'           # disconnected and left unanswered: habit archived
    REVOKED = 'revoked'             # explicit disconnect


class PrepConnection(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='prep_connections')
    install_id = models.CharField(max_length=64, unique=True)
    device_id = models.CharField(max_length=64, blank=True, default='')
    client = models.ForeignKey('integrations.OAuthClient', null=True, blank=True, on_delete=models.SET_NULL)
    client_version = models.CharField(max_length=20, blank=True, default='')
    state = models.CharField(max_length=12, choices=ConnectionState.choices, default=ConnectionState.ACTIVE)
    connected_at = models.DateTimeField(auto_now_add=True)
    last_sync_at = models.DateTimeField(null=True, blank=True)
    disconnected_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f'{self.user} {self.install_id[:8]} {self.state}'


class SyncSeq(models.Model):
    """A row per change; its id is the global sync sequence number."""
    id = models.BigAutoField(primary_key=True)


class SyncRecord(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='prep_records')
    entity_type = models.CharField(max_length=24)
    record_id = models.CharField(max_length=80)
    payload = models.JSONField(default=dict)
    updated_at = models.BigIntegerField()            # client clock, ms: last write wins
    deleted = models.BooleanField(default=False)
    server_seq = models.BigIntegerField(db_index=True)
    source = models.CharField(max_length=10, default='extension')   # extension / mcp

    class Meta:
        unique_together = ('user', 'entity_type', 'record_id')
        indexes = [models.Index(fields=['user', 'server_seq']), models.Index(fields=['user', 'entity_type'])]


class PrepPlan(models.Model):
    """The extension's active (or past) learning plan, as far as the habit needs it."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='prep_plans')
    plan_id = models.CharField(max_length=64)
    habit = models.ForeignKey('board.Habit', null=True, blank=True, on_delete=models.SET_NULL, related_name='prep_plans')
    data = models.JSONField(default=dict)            # name, modules, floors, study_days, status, dates
    schedule = models.JSONField(default=dict)        # {date: {day_type, targets: {dsa: n, revision: n, ...}}}
    updated_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'plan_id')


class PrepProfile(models.Model):
    """Structured profile an AI parsed from the user's resume (via MCP). Never the resume file."""
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='prep_profile')
    data = models.JSONField(default=dict)
    version = models.PositiveIntegerField(default=1)
    source = models.CharField(max_length=10, default='mcp')    # mcp / manual
    updated_at = models.DateTimeField(auto_now=True)


class PrepProfileVersion(models.Model):
    profile = models.ForeignKey(PrepProfile, on_delete=models.CASCADE, related_name='versions')
    version = models.PositiveIntegerField()
    data = models.JSONField(default=dict)
    source = models.CharField(max_length=10, default='mcp')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-version']


class BankRelease(models.Model):
    version = models.CharField(max_length=20, unique=True)
    data = models.JSONField()
    imported_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-imported_at']
