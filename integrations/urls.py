from django.urls import path, re_path

from integrations import ai_views as av, mcp_server, oauth, strava_views as sv

# Mounted at /board/api/integrations/
urlpatterns = [
    path('strava/', sv.StravaStatusView.as_view(), name='strava-status'),
    path('strava/auth/', sv.StravaAuthView.as_view(), name='strava-auth'),
    path('strava/sync/', sv.StravaSyncView.as_view(), name='strava-sync'),
    path('strava/workouts/<int:pk>/', sv.StravaUploadView.as_view(), name='strava-upload'),
    path('ai/', av.AIStatusView.as_view(), name='ai-status'),
    path('ai/apps/<str:client_id>/', av.AIAppView.as_view(), name='ai-app'),
    path('ai/changes/<uuid:pk>/undo/', av.AIUndoView.as_view(), name='ai-undo'),
]

# Mounted at the site root
public = [
    path('integrations/strava/callback/', sv.StravaCallbackView.as_view(), name='strava-callback'),
    path('integrations/strava/webhook', sv.strava_webhook, name='strava-webhook'),
    path('integrations/strava/webhook/', sv.strava_webhook),
    # Remote MCP server + OAuth 2.1 (PRD "MCP server")
    path('mcp', mcp_server.mcp_endpoint, name='mcp'),
    path('mcp/', mcp_server.mcp_endpoint),
    path('.well-known/oauth-protected-resource', oauth.protected_resource),
    re_path(r'^\.well-known/oauth-protected-resource/(?P<suffix>.+)$', oauth.protected_resource),
    path('.well-known/oauth-authorization-server', oauth.authorization_server),
    re_path(r'^\.well-known/oauth-authorization-server/(?P<suffix>.+)$', oauth.authorization_server),
    path('oauth/register', oauth.register, name='oauth-register'),
    path('oauth/authorize', oauth.authorize, name='oauth-authorize'),
    path('oauth/token', oauth.token, name='oauth-token'),
    path('oauth/revoke', oauth.revoke, name='oauth-revoke'),
]
