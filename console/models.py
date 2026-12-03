from django.contrib.auth.models import User
from django.db import models


class JobRun(models.Model):
    """Last outcome per Celery task name, written by the worker's task signals (console/jobs.py)."""
    task = models.CharField(max_length=200, unique=True)
    last_started_at = models.DateTimeField(null=True, blank=True)
    last_success_at = models.DateTimeField(null=True, blank=True)
    last_failure_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True, default='')
    last_runtime_ms = models.PositiveIntegerField(null=True, blank=True)
    runs = models.PositiveIntegerField(default=0)
    failures = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['task']

    def __str__(self):
        return self.task


class AdminAction(models.Model):
    """Audit trail for every change made from /internal/."""
    actor = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name='+')
    action = models.CharField(max_length=40)
    target = models.CharField(max_length=120, blank=True, default='')   # "user:7", "flag:squads", "report:3"
    detail = models.JSONField(default=dict, blank=True)
    at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-at']

    def __str__(self):
        return f'{self.action} {self.target}'


def record(request, action, target='', **detail):
    return AdminAction.objects.create(actor=request.user if request.user.is_authenticated else None,
                                      action=action, target=target, detail=detail)
