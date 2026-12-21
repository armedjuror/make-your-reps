"""
The remote MCP server at /mcp: Streamable HTTP transport, JSON responses (no SSE stream),
stateless. JSON-RPC 2.0 over POST; one message or a batch.
"""
import json
import logging

from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt

from integrations import mcp_prompts, mcp_tools
from integrations.oauth import site, user_for_bearer

logger = logging.getLogger(__name__)

SUPPORTED_VERSIONS = ['2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05']
SERVER_INFO = {'name': 'make-your-reps', 'title': 'Make Your Reps', 'version': '1.0.0',
               'websiteUrl': 'https://makeyourreps.com'}
INSTRUCTIONS = (
    "Make Your Reps is the user's personal board: habits, todos, a daily routine (timeline blocks), trackers, "
    "fitness (profile, plan, workouts) and focus sessions. Read with the get_* and list_* tools. Nothing is "
    "changed directly: send changes to propose_changes, show the user the summary it returns, and call "
    "apply_proposal only after the user explicitly says yes. There are no logging tools for the board: the user logs "
    "in the app. The exception is interview prep (prep_* tools, Software Prep Companion): run a system design, coding "
    "or resume round with prep_start_session, then record it with prep_log_performance; for a mock interview the user "
    "starts from the extension, call prep_get_interview_brief first and follow its instructions. "
    "Prompts (curate_fitness_plan, weekly_checkin, analyse_habits, routine_tuneup, focus_review) run the common flows."
)


def _cors(resp):
    resp['Access-Control-Allow-Origin'] = '*'
    resp['Access-Control-Allow-Headers'] = 'Authorization, Content-Type, Mcp-Protocol-Version, Mcp-Session-Id'
    resp['Access-Control-Allow-Methods'] = 'GET, POST, DELETE, OPTIONS'
    resp['Access-Control-Expose-Headers'] = 'WWW-Authenticate'
    return resp


def _unauthorized():
    resp = JsonResponse({'jsonrpc': '2.0', 'id': None,
                         'error': {'code': -32001, 'message': 'Authorization required'}}, status=401)
    resp['WWW-Authenticate'] = (f'Bearer resource_metadata="{site()}/.well-known/oauth-protected-resource", '
                                f'scope="myr"')
    return _cors(resp)


def _result(rid, result):
    return {'jsonrpc': '2.0', 'id': rid, 'result': result}


def _err(rid, code, message, data=None):
    e = {'code': code, 'message': message}
    if data is not None:
        e['data'] = data
    return {'jsonrpc': '2.0', 'id': rid, 'error': e}


def handle(msg, user_id, token):
    """One JSON-RPC message → response dict, or None for a notification."""
    if not isinstance(msg, dict) or msg.get('jsonrpc') != '2.0' or 'method' not in msg:
        return _err(msg.get('id') if isinstance(msg, dict) else None, -32600, 'Invalid Request')
    rid, method, params = msg.get('id'), msg['method'], msg.get('params') or {}
    is_notification = 'id' not in msg
    try:
        if method == 'initialize':
            asked = params.get('protocolVersion')
            version = asked if asked in SUPPORTED_VERSIONS else SUPPORTED_VERSIONS[0]
            out = {'protocolVersion': version,
                   'capabilities': {'tools': {'listChanged': False}, 'prompts': {'listChanged': False}},
                   'serverInfo': SERVER_INFO, 'instructions': INSTRUCTIONS}
        elif method == 'ping':
            out = {}
        elif method == 'tools/list':
            out = {'tools': mcp_tools.tool_list()}
        elif method == 'tools/call':
            name, args = params.get('name'), params.get('arguments') or {}
            if name not in mcp_tools.TOOL_MAP:
                return _err(rid, -32602, f'Unknown tool: {name}')
            try:
                data = mcp_tools.call(name, user_id, args, client=token.client if token else None)
                out = {'content': [{'type': 'text', 'text': json.dumps(data, default=str, ensure_ascii=False)}],
                       'structuredContent': data, 'isError': False}
            except mcp_tools.ToolError as e:
                out = {'content': [{'type': 'text', 'text': str(e)}], 'isError': True}
        elif method == 'prompts/list':
            out = {'prompts': mcp_prompts.prompt_list()}
        elif method == 'prompts/get':
            name = params.get('name')
            if name not in mcp_prompts.PROMPTS:
                return _err(rid, -32602, f'Unknown prompt: {name}')
            out = mcp_prompts.get_prompt(name, params.get('arguments'))
        elif method == 'resources/list':
            out = {'resources': []}
        elif method == 'resources/templates/list':
            out = {'resourceTemplates': []}
        elif method.startswith('notifications/'):
            return None
        else:
            return None if is_notification else _err(rid, -32601, f'Method not found: {method}')
    except Exception:
        logger.exception('MCP %s failed for user %s', method, user_id)
        return None if is_notification else _err(rid, -32603, 'Internal error')
    return None if is_notification else _result(rid, out)


@csrf_exempt
def mcp_endpoint(request):
    if request.method == 'OPTIONS':
        return _cors(HttpResponse(status=204))
    user_id, token = user_for_bearer(request)
    if not user_id:
        return _unauthorized()
    if request.method in ('GET', 'DELETE'):
        # No server-initiated stream and no sessions to end
        return _cors(HttpResponse(status=405, headers={'Allow': 'POST, OPTIONS'}))
    if request.method != 'POST':
        return _cors(HttpResponse(status=405))
    try:
        body = json.loads(request.body or b'null')
    except ValueError:
        return _cors(JsonResponse(_err(None, -32700, 'Parse error'), status=400))
    if isinstance(body, list):
        if not body:
            return _cors(JsonResponse(_err(None, -32600, 'Invalid Request'), status=400))
        out = [r for r in (handle(m, user_id, token) for m in body) if r is not None]
        return _cors(JsonResponse(out, safe=False) if out else HttpResponse(status=202))
    resp = handle(body, user_id, token)
    if resp is None:
        return _cors(HttpResponse(status=202))
    return _cors(JsonResponse(resp))
