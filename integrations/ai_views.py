"""Settings → Integrations: AI apps connected through the MCP server, and the AI changes log with Undo."""
from datetime import timedelta

from django.utils import timezone
from rest_framework.views import APIView

from board.day_views import auth, fail, ok
from integrations import proposals as P
from integrations.mcp_prompts import get_prompt
from integrations.models import OAuthToken, Proposal, ProposalStatus
from integrations.oauth import resource_url


class AIStatusView(APIView):
    @auth
    def get(self, request, user_id):
        now = timezone.now()
        apps = {}
        for t in OAuthToken.objects.filter(user_id=user_id, revoked=False, refresh_expires_at__gt=now) \
                .select_related('client').order_by('created_at'):
            a = apps.setdefault(t.client.client_id, {'id': t.client.client_id, 'name': t.client.name,
                                                     'connected_at': t.created_at.isoformat(), 'last_used_at': None})
            if t.last_used_at and (not a['last_used_at'] or t.last_used_at.isoformat() > a['last_used_at']):
                a['last_used_at'] = t.last_used_at.isoformat()
        changes = Proposal.objects.filter(user_id=user_id, status__in=[ProposalStatus.APPLIED, ProposalStatus.UNDONE],
                                          applied_at__gte=now - timedelta(days=30)).select_related('client')[:30]
        rows = []
        for p in changes:
            j = P.proposal_json(p)
            j['can_undo'] = p.status == ProposalStatus.APPLIED and now - p.applied_at <= P.UNDO_WINDOW
            j['undone_at'] = p.undone_at.isoformat() if p.undone_at else None
            rows.append(j)
        prompts = {k: get_prompt(k, {})['messages'][0]['content']['text'] for k in ('curate_fitness_plan', 'analyse_habits')}
        return ok({'mcp_url': resource_url(), 'apps': list(apps.values()), 'changes': rows, 'prompts': prompts})


class AIAppView(APIView):
    @auth
    def delete(self, request, user_id, client_id):
        n = OAuthToken.objects.filter(user_id=user_id, client__client_id=client_id, revoked=False).update(revoked=True)
        if not n:
            return fail('App not connected')
        return ok({'revoked': n})


class AIUndoView(APIView):
    @auth
    def post(self, request, user_id, pk):
        try:
            p = P.undo(user_id, pk)
        except (P.ChangeError, ValueError) as e:
            return fail(str(e))
        return ok(P.proposal_json(p))
