from django.urls import path

from prep import views as v
from prep import webapp

# Mounted at /api/prep/ (bearer tokens: the extension)
api = [
    path('connect', v.connect, name='prep-connect'),
    path('disconnect', v.disconnect, name='prep-disconnect'),
    path('state', v.state, name='prep-state'),
    path('sync/push', v.sync_push, name='prep-sync-push'),
    path('sync/pull', v.sync_pull, name='prep-sync-pull'),
    path('habit', v.habit, name='prep-habit'),
    path('schedule', v.schedule, name='prep-schedule'),
    path('progress', v.progress, name='prep-progress'),
    path('lifecycle', v.lifecycle, name='prep-lifecycle'),
    path('routine', v.routine, name='prep-routine'),
    path('bank', v.bank, name='prep-bank'),
]

# Mounted at /board/api/prep/ (MYR session: Settings → Integrations, habit heatmap)
ui = [
    path('', v.ui_status, name='prep-ui-status'),
    path('profile/', v.ui_profile, name='prep-ui-profile'),
    path('heatmap/', v.ui_heatmap, name='prep-ui-heatmap'),
    path('today/', v.ui_today, name='prep-ui-today'),
]

# Site root
public = [
    path('prep/uninstalled', v.uninstalled, name='prep-uninstalled'),
    path('prep/app/', webapp.app_page, name='prep-app'),
    path('prep/app/token', webapp.app_token, name='prep-app-token'),
]
