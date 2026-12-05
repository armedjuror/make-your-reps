from django.contrib import admin

from integrations.models import (
    OAuthClient, OAuthToken, Proposal, StravaActivity, StravaConnection, StravaTypeMap,
)


@admin.register(StravaConnection)
class StravaConnectionAdmin(admin.ModelAdmin):
    list_display = ('user', 'athlete_id', 'athlete_name', 'scopes', 'always_upload', 'created_at')
    exclude = ('access_token_enc', 'refresh_token_enc')


@admin.register(StravaTypeMap)
class StravaTypeMapAdmin(admin.ModelAdmin):
    list_display = ('user', 'sport_type', 'habit', 'subtask_key')


@admin.register(StravaActivity)
class StravaActivityAdmin(admin.ModelAdmin):
    list_display = ('activity_id', 'user', 'direction', 'sport_type', 'date', 'result', 'updated_at')
    list_filter = ('direction', 'result')


@admin.register(OAuthClient)
class OAuthClientAdmin(admin.ModelAdmin):
    list_display = ('name', 'client_id', 'created_at')


@admin.register(OAuthToken)
class OAuthTokenAdmin(admin.ModelAdmin):
    list_display = ('user', 'client', 'created_at', 'last_used_at', 'revoked')
    exclude = ('access_hash', 'refresh_hash')


@admin.register(Proposal)
class ProposalAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'client', 'status', 'created_at', 'applied_at')
    list_filter = ('status',)
