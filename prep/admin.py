from django.contrib import admin

from prep.models import BankRelease, PrepConnection, PrepPlan, PrepProfile, SyncRecord


@admin.register(PrepConnection)
class PrepConnectionAdmin(admin.ModelAdmin):
    list_display = ('user', 'state', 'client_version', 'connected_at', 'last_sync_at', 'disconnected_at')
    list_filter = ('state',)


@admin.register(PrepPlan)
class PrepPlanAdmin(admin.ModelAdmin):
    list_display = ('user', 'plan_id', 'habit', 'updated_at')


@admin.register(SyncRecord)
class SyncRecordAdmin(admin.ModelAdmin):
    list_display = ('user', 'entity_type', 'record_id', 'deleted', 'server_seq', 'source')
    list_filter = ('entity_type', 'source')


@admin.register(PrepProfile)
class PrepProfileAdmin(admin.ModelAdmin):
    list_display = ('user', 'version', 'source', 'updated_at')


@admin.register(BankRelease)
class BankReleaseAdmin(admin.ModelAdmin):
    list_display = ('version', 'imported_at')
