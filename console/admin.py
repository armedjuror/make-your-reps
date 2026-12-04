from django.contrib import admin

from console.models import AdminAction, JobRun


@admin.register(JobRun)
class JobRunAdmin(admin.ModelAdmin):
    list_display = ('task', 'last_success_at', 'last_failure_at', 'runs', 'failures')
    readonly_fields = [f.name for f in JobRun._meta.fields]


@admin.register(AdminAction)
class AdminActionAdmin(admin.ModelAdmin):
    list_display = ('at', 'actor', 'action', 'target')
    list_filter = ('action',)
    search_fields = ('target', 'action')
    readonly_fields = ('at', 'actor', 'action', 'target', 'detail')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
