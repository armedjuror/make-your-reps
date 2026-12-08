"""
Integrations: Strava (PRD "Strava integration") and the remote MCP server's
OAuth clients, tokens and AI change proposals (PRD "MCP server").
"""
import uuid

from django.contrib.auth.models import User
from django.db import models

from integrations.crypto import decrypt, encrypt


# ── Strava ─────────────────────────────────────────────────

class StravaConnection(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='strava')
    athlete_id = models.BigIntegerField(unique=True)
    athlete_name = models.CharField(max_length=120, blank=True, default='')
    access_token_enc = models.TextField()
    refresh_token_enc = models.TextField()
    expires_at = models.DateTimeField()
    scopes = models.CharField(max_length=200, blank=True, default='')   # "read,activity:read,activity:write"
    always_upload = models.BooleanField(default=False)                  # "Always save workouts to Strava"
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def access_token(self):
        return decrypt(self.access_token_enc)

    @access_token.setter
    def access_token(self, value):
        self.access_token_enc = encrypt(value)

    @property
    def refresh_token(self):
        return decrypt(self.refresh_token_enc)

    @refresh_token.setter
    def refresh_token(self, value):
        self.refresh_token_enc = encrypt(value)

    def has_scope(self, scope):
        return scope in (self.scopes or '').replace(' ', ',').split(',')

    def __str__(self):
        return f'{self.user} ↔ Strava {self.athlete_id}'


class StravaTypeMap(models.Model):
    """Per user: a Strava sport_type ticks a habit, or one subtask (by stable key) of a habit."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='strava_maps')
    sport_type = models.CharField(max_length=40)                 # Walk, WeightTraining, Run...
    habit = models.ForeignKey('board.Habit', on_delete=models.CASCADE, related_name='strava_maps')
    subtask_key = models.CharField(max_length=64, blank=True, default='')   # '' = the whole habit

    class Meta:
        unique_together = ('user', 'sport_type')


class StravaActivity(models.Model):
    """
    One Strava activity MYR has seen. Only what is needed to tick logs is kept: id, sport type,
    local start and elapsed time, and for walks and runs a step estimate worked out from the
    distance (the distance itself, pace, heart rate, power, calories, GPS and photos are never kept).
    ``ticks`` lists the logs this activity created, so a delete or a type change can undo them.
    """
    INBOUND, OUTBOUND = 'inbound', 'outbound'
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='strava_activities')
    activity_id = models.BigIntegerField(unique=True)
    direction = models.CharField(max_length=8, default=INBOUND)
    sport_type = models.CharField(max_length=40, blank=True, default='')
    start_date_local = models.DateTimeField(null=True, blank=True)   # naive athlete-local, stored as given
    elapsed_time = models.PositiveIntegerField(default=0)
    steps = models.PositiveIntegerField(null=True, blank=True)       # estimate added to the Steps tracker
    date = models.DateField(null=True, blank=True)                   # MYR logical day it counted for
    ticks = models.JSONField(default=list)        # [{"type": "habit", "id": log_id} | {"type": "step", "id": ...}]
    result = models.CharField(max_length=24, blank=True, default='')  # ticked / unmapped / nothing_today / own_upload
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=['user', 'date'], name='strava_user_date')]


# ── MCP: OAuth 2.1 ─────────────────────────────────────────

class OAuthClient(models.Model):
    """A dynamically registered MCP client (RFC 7591). Public clients: PKCE, no secret."""
    client_id = models.CharField(max_length=64, unique=True)
    name = models.CharField(max_length=120, default='AI app')
    redirect_uris = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class OAuthCode(models.Model):
    code_hash = models.CharField(max_length=64, unique=True)
    client = models.ForeignKey(OAuthClient, on_delete=models.CASCADE)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    redirect_uri = models.TextField()
    code_challenge = models.CharField(max_length=128)
    scope = models.CharField(max_length=200, default='myr')
    resource = models.CharField(max_length=255, blank=True, default='')
    expires_at = models.DateTimeField()
    used = models.BooleanField(default=False)


class OAuthToken(models.Model):
    """An access + refresh token pair. Only hashes are stored."""
    access_hash = models.CharField(max_length=64, unique=True)
    refresh_hash = models.CharField(max_length=64, unique=True)
    client = models.ForeignKey(OAuthClient, on_delete=models.CASCADE, related_name='tokens')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='mcp_tokens')
    scope = models.CharField(max_length=200, default='myr')
    access_expires_at = models.DateTimeField()
    refresh_expires_at = models.DateTimeField()
    revoked = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)


# ── MCP: proposals ─────────────────────────────────────────

class ProposalStatus(models.TextChoices):
    PENDING = 'pending'
    APPLIED = 'applied'
    UNDONE = 'undone'
    REJECTED = 'rejected'    # failed validation; can never be applied
    EXPIRED = 'expired'


class Proposal(models.Model):
    """A set of changes an AI proposed. Applies once, all or nothing, within 30 minutes; undo within 7 days."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='ai_proposals')
    client = models.ForeignKey(OAuthClient, null=True, blank=True, on_delete=models.SET_NULL)
    changes = models.JSONField(default=list)
    summary = models.TextField(blank=True, default='')
    validation = models.JSONField(default=list)      # [{index, ok, summary, error}]
    status = models.CharField(max_length=10, choices=ProposalStatus.choices, default=ProposalStatus.PENDING)
    undo = models.JSONField(default=list)            # inverse operations, applied in reverse order
    result = models.JSONField(default=list)          # what changed, per change
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    applied_at = models.DateTimeField(null=True, blank=True)
    undone_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
