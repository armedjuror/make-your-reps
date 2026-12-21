"""
Mock interviews for Software Prep Companion: the interviewer brief an AI fetches over MCP, the report card it
logs back, and which AI app the user has connected (so the extension can open it in one click).

The rubrics and the interviewer template come from the problem bank (bank.json "rubrics"), so this renders the
same prompt the extension renders for users who are not connected (extension/src/lib/interview.ts).
"""
import json
import re

from integrations.models import OAuthToken
from prep.models import PrepConnection

KIND_OF_TRACK = {'coding_round': 'coding', 'system_design': 'design'}
VOICE_MODES = ('voice',)
VERDICT_IDS = ('strong_no', 'no', 'lean_yes', 'yes', 'strong_yes')


def round_kind(item):
    kind = item.get('kind') or KIND_OF_TRACK.get(item.get('track'), 'design')
    return 'design' if kind == 'concept' else kind


def dimensions(rubrics, kind, voice=False):
    return list(rubrics['kinds'][kind]['dimensions']) + list(rubrics['communication']) + (list(rubrics['voice']) if voice else [])


def _fill(tpl, vars_):
    return re.sub(r'\{\{(\w+)\}\}', lambda m: str(vars_.get(m.group(1), '')), tpl)


def brief_text(item):
    b = item.get('brief')
    if not b:
        return item.get('summary') or ''

    def sec(name, xs):
        return ('\n' + name + ':\n' + '\n'.join(f'- {x}' for x in xs)) if xs else ''
    return (b.get('statement', '') + sec('Requirements (reveal when asked)', b.get('requirements', []))
            + sec('Scale (reveal when asked)', b.get('scale', [])) + sec('Out of scope', b.get('out_of_scope', [])))


def interviewer_prompt(rubrics, item, ending, session_id, level='mid-level (SDE-2)'):
    """Mirror of interviewerPrompt() in the extension. ending: 'tools' (log via MCP) or 'paste'."""
    kind = round_kind(item)
    spec = rubrics['kinds'][kind]
    dims = dimensions(rubrics, kind, voice=True)
    schema = json.dumps({**rubrics['report_schema'], 'item_id': item['id']}, separators=(',', ':'), ensure_ascii=False)
    vars_ = {'session_id': session_id, 'item_id': item['id'], 'report_schema': schema}
    phases = '\n'.join(f"  {p['id']} ({p['name']}, ~{p['minutes']} min): {' '.join(p['prompts'])}" for p in spec['phases'])
    dim_lines = '\n'.join(
        f"- {d['id']} ({d['name']}, weight {_num(d['weight'])}): 1 = {d['anchors']['1']}; 3 = {d['anchors']['3']}; "
        f"5 = {d['anchors']['5']}" + (f". {d['note']}" if d.get('note') else '') for d in dims)
    return _fill(rubrics['interviewer_template'], {
        'kind_name': spec['name'], 'level': level, 'item_id': item['id'], 'title': item.get('title', item['id']),
        'brief': brief_text(item), 'minutes': spec['minutes'], 'phases': phases,
        'timing': _fill(rubrics['timing'][ending], vars_),
        'key_points': '\n'.join(f'- {k}' for k in item.get('key_points') or []) or '- Use your own judgement of a strong answer.',
        'scale': rubrics['scale'], 'dimensions': dim_lines, 'ending': _fill(rubrics['endings'][ending], vars_),
    })


def _num(x):
    return int(x) if float(x).is_integer() else x


def verdict_for(rubrics, overall):
    v = 'strong_no'
    for x in rubrics['verdicts']:
        if overall >= x['min_overall']:
            v = x['id']
    return v


def clean_report(rubrics, item, raw):
    """Validate a report card from the AI. Overall and verdict are recomputed from the scores."""
    if not isinstance(raw, dict):
        raise ValueError('report must be an object')
    voice = raw.get('mode') in VOICE_MODES
    dims = dimensions(rubrics, round_kind(item), voice)
    scores = {}
    for d in dims:
        v = _to_num((raw.get('scores') or {}).get(d['id']))
        if v is not None:
            scores[d['id']] = max(1, min(5, round(v)))
    if len(scores) < (len(dims) + 1) // 2:
        raise ValueError(f'report scores only {len(scores)} of {len(dims)} rubric dimensions: score every one of '
                         + ', '.join(d['id'] for d in dims))
    total_w = sum(d['weight'] for d in dims if d['id'] in scores)
    overall = round(sum(scores[d['id']] * d['weight'] for d in dims if d['id'] in scores) / total_w, 2)
    phase_minutes = {}
    for k, v in (raw.get('phase_minutes') or {}).items():
        n = _to_num(v)
        if n is not None and n >= 0:
            phase_minutes[str(k)[:30]] = min(600, n)

    def strs(key, n):
        v = raw.get(key)
        return [str(x).strip()[:300] for x in v if str(x).strip()][:n] if isinstance(v, list) else []
    total = _to_num(raw.get('total_minutes'))
    return {
        'mode': 'voice' if voice else 'text', 'scores': scores, 'overall': overall, 'verdict': verdict_for(rubrics, overall),
        'phase_minutes': phase_minutes, 'total_minutes': max(0, min(600, total if total is not None else sum(phase_minutes.values()))),
        'hints_used': max(0, int(_to_num(raw.get('hints_used')) or 0)),
        'strengths': strs('strengths', 3), 'improvements': strs('improvements', 3),
        'follow_up_topics': strs('follow_up_topics', 6), 'summary': str(raw.get('summary') or '')[:1000],
    }


def _to_num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).strip()) if str(v).strip() else None
    except ValueError:
        return None


def phase_minutes_from_marks(marks, end_ms):
    """[{phase, at}] → {phase: minutes}, each phase running until the next mark (or the end)."""
    out = {}
    for i, m in enumerate(marks):
        to = marks[i + 1]['at'] if i + 1 < len(marks) else end_ms
        out[m['phase']] = round(out.get(m['phase'], 0) + max(0, to - m['at']) / 60000, 1)
    return out


# ── Which AI app is connected ──────────────────────────────

def classify_client(client):
    text = ' '.join([client.name or ''] + list(client.redirect_uris or [])).lower()
    if 'claude' in text or 'anthropic' in text:
        return 'claude'
    if 'chatgpt' in text or 'openai' in text:
        return 'chatgpt'
    if 'gemini' in text or 'google' in text:
        return 'gemini'
    if 'perplexity' in text:
        return 'perplexity'
    return 'other'


def connected_ai(user_id):
    """The AI app whose MCP connection the user used most recently, ignoring the extension and the web app."""
    own = set(PrepConnection.objects.filter(user_id=user_id).exclude(client=None).values_list('client_id', flat=True))
    toks = (OAuthToken.objects.filter(user_id=user_id, revoked=False).exclude(client_id__in=own)
            .exclude(client__client_id='prep-web').select_related('client').order_by('-last_used_at', '-created_at'))
    for t in toks[:10]:
        if any('chromiumapp.org' in u for u in (t.client.redirect_uris or [])):
            continue
        return classify_client(t.client)
    return None
