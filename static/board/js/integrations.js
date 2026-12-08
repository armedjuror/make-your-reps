/**
 * integrations.js — Settings → Integrations: Strava (connect, sport-type mapping, always save),
 * AI apps connected through the MCP server, and the AI changes log with Undo.
 * Identical in the web app and the Chrome extension (no inline handlers).
 */
const Integrations = {
    loaded: false,
    strava: null,
    ai: null,
    showAll: false,
    COMMON: ['Walk', 'Hike', 'Run', 'WeightTraining', 'Workout', 'Yoga'],
    RESULT: {
        ticked: 'Logged', unmapped: 'Not mapped', nothing_today: 'Nothing planned that day', already_done: 'Already done',
        own_upload: 'Saved from MYR', future: 'In the future', no_date: 'No start time', unavailable: 'Couldn’t read it from Strava',
    },

    esc(s) { const d = document.createElement('div'); d.textContent = s == null ? '' : String(s); return d.innerHTML; },
    isExtension() { return location.protocol === 'chrome-extension:'; },
    when(iso) {
        if (!iso) return '';
        return new Date(iso).toLocaleString(undefined, { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' });
    },
    note(id, text, ok = true) {
        const el = document.getElementById(id);
        if (!el) return;
        el.textContent = text;
        el.className = 'small mt-2 ' + (ok ? 'text-success' : 'text-danger');
        clearTimeout(this['_t' + id]);
        this['_t' + id] = setTimeout(() => { el.textContent = ''; }, 4000);
    },

    async load(force = false) {
        if (this.loaded && !force) return;
        this.loaded = true;
        const [s, a] = await Promise.all([
            apiClient.get('board/api/integrations/strava/', { silent: true }),
            apiClient.get('board/api/integrations/ai/', { silent: true }),
        ]);
        if (s.status === 'success') { this.strava = s.data; this.renderStrava(); }
        if (a.status === 'success') { this.ai = a.data; this.renderAI(); }
    },

    /** The line next to a folded card's title: what it's connected to, at a glance. */
    foldStatus(id, text, on) {
        const el = document.getElementById(id);
        if (!el) return;
        el.textContent = text;
        el.classList.toggle('on', !!on);
    },

    // ── Strava ───────────────────────────────────────────
    renderStrava() {
        const box = document.getElementById('strava-body');
        if (!box) return;
        const d = this.strava || {};
        this.foldStatus('fold-strava', !d.configured ? 'Not available' : d.connected ? `Connected as ${d.athlete || 'you'}`
            : d.limited ? 'Beta full' : 'Not connected', d.connected);
        if (!d.configured) {
            box.innerHTML = '<p class="text-brown small mb-0">Strava isn’t set up on this server yet.</p>';
            return;
        }
        if (!d.connected) {
            box.innerHTML = d.limited
                ? '<button class="btn btn-paper btn-sm" disabled><i class="fab fa-strava me-1"></i>Strava sync is in limited beta</button><p class="text-brown small mt-2 mb-0">All beta spots are taken right now. It opens up once Strava approves more athletes.</p>'
                : '<button class="btn btn-paper btn-sm btn-strava" data-int="strava-connect"><i class="fab fa-strava me-1"></i>Connect Strava</button>';
            return;
        }
        const types = this.showAll ? d.sport_types : d.sport_types.filter(t => this.COMMON.includes(t) || d.maps[t]);
        const opts = (sport) => ['<option value="">Don’t log</option>'].concat(d.options.map(o =>
            `<option value="${this.esc(o.value)}" ${d.maps[sport] === o.value ? 'selected' : ''}>${this.esc(o.label)}</option>`)).join('');
        const label = (t) => t.replace(/([a-z])([A-Z])/g, '$1 $2');
        box.innerHTML = `
            <div class="d-flex align-items-center justify-content-between flex-wrap gap-2 mb-3">
                <div class="small"><i class="fab fa-strava me-1 strava-mark"></i>Connected as <strong>${this.esc(d.athlete)}</strong></div>
                <button class="btn btn-paper btn-sm" data-int="strava-disconnect"><i class="fas fa-unlink me-1"></i>Disconnect</button>
            </div>
            <label class="d-flex align-items-center gap-2 small mb-3" style="cursor:pointer">
                <input type="checkbox" data-int="strava-always" ${d.always_upload ? 'checked' : ''} ${d.can_upload ? '' : 'disabled'}>
                Always save finished workouts to Strava
            </label>
            ${d.can_upload ? '' : '<p class="small text-brown">Uploads weren’t allowed when you connected. Disconnect and connect again to allow them.</p>'}
            ${d.can_read_private ? '' : '<p class="small text-brown">Activities set to “Only me” won’t sync, because private activity access wasn’t allowed. Disconnect and connect again to allow it.</p>'}
            <h6 class="small fw-bold mb-2">When I log this on Strava, tick…</h6>
            <div class="strava-map">
                ${types.map(t => `<div class="strava-map-row"><span>${this.esc(label(t))}</span>
                    <select class="form-select form-select-sm" data-sport="${this.esc(t)}">${opts(t)}</select></div>`).join('')}
            </div>
            <div class="d-flex gap-2 align-items-center mt-2 flex-wrap">
                <button class="btn btn-paper btn-sm btn-primary" data-int="strava-save">Save</button>
                <button class="btn btn-paper btn-sm" data-int="strava-sync"><i class="fas fa-rotate me-1"></i>Sync last 7 days</button>
                <button class="btn btn-link btn-sm p-0 strava-more" data-int="strava-all">${this.showAll ? 'Show fewer sport types' : 'Show all sport types'}</button>
            </div>
            <div id="strava-note" class="small mt-2"></div>
            ${(d.recent || []).length ? `<h6 class="small fw-bold mt-3 mb-1">Recent</h6><ul class="small text-brown mb-0 ps-3">${d.recent.map(r =>
                `<li>${this.esc(label(r.sport_type))}${r.date ? ' · ' + this.esc(r.date) : ''} — ${this.esc(this.RESULT[r.result] || r.result)}</li>`).join('')}</ul>` : ''}
            <p class="small text-brown mt-3 mb-0">MYR keeps only the activity type, start time and duration. Walks and runs also add an estimate to your Steps tracker (about 1,300 steps a km walking); the distance itself, pace, heart rate and maps stay on Strava. Typing the day’s steps from your phone replaces the estimate.</p>`;
    },

    async stravaConnect() {
        const res = await apiClient.get('board/api/integrations/strava/auth/');
        if (res.status !== 'success') {
            if (res.limited) { this.strava = { ...this.strava, limited: true }; this.renderStrava(); }
            return showError(res.error || 'Could not start Strava');
        }
        if (this.isExtension()) window.open(res.data.url, '_blank');
        else window.location.href = res.data.url;
    },

    async stravaSync(btn) {
        btn.disabled = true;
        const res = await apiClient.post('board/api/integrations/strava/sync/', {}, { silent: true });
        btn.disabled = false;
        if (res.status !== 'success') return this.note('strava-note', res.error || 'Could not sync', false);
        this.strava = res.data;
        this.renderStrava();
        this.note('strava-note', res.message || 'Synced');
        if (typeof Resilient !== 'undefined') Resilient._refresh();
    },

    async stravaSave() {
        const maps = {};
        document.querySelectorAll('#strava-body select[data-sport]').forEach(s => { maps[s.dataset.sport] = s.value; });
        // Keep mappings for sport types hidden by "show fewer"
        Object.entries(this.strava.maps || {}).forEach(([k, v]) => { if (!(k in maps)) maps[k] = v; });
        const res = await apiClient.put('board/api/integrations/strava/', { maps });
        if (res.status === 'success') { this.strava = res.data; this.renderStrava(); this.note('strava-note', 'Saved. Your last week of activities was re-checked.'); }
        else this.note('strava-note', res.error || 'Could not save', false);
    },

    async stravaAlways(on) {
        const res = await apiClient.patch('board/api/integrations/strava/', { always_upload: on });
        if (res.status === 'success') this.strava = res.data;
    },

    async stravaDisconnect() {
        if (!confirm('Disconnect Strava? Logs already ticked from Strava stay.')) return;
        const res = await apiClient.delete('board/api/integrations/strava/');
        if (res.status === 'success') { this.strava = res.data; this.renderStrava(); }
    },

    // ── AI apps (MCP) ────────────────────────────────────
    renderAI() {
        const box = document.getElementById('ai-body');
        const log = document.getElementById('ai-changes');
        const d = this.ai || {};
        const apps = (d.apps || []).length;
        this.foldStatus('fold-ai', apps ? `${apps} app${apps === 1 ? '' : 's'} connected` : 'Not connected', apps);
        const changes = d.changes || [];
        const undoable = changes.filter(c => c.can_undo).length;
        this.foldStatus('fold-ai-changes', changes.length ? `${changes.length} change${changes.length === 1 ? '' : 's'}${undoable ? ` · ${undoable} can be undone` : ''}` : 'None yet', false);
        if (box) {
            const card = (key, icon, title, text) => `
                <div class="ai-card">
                    <div class="ai-card-head"><i class="fas ${icon}"></i><strong>${title}</strong></div>
                    <p class="small text-brown mb-2">${text}</p>
                    <button class="btn btn-paper btn-sm" data-int="copy-prompt" data-prompt="${key}"><i class="far fa-copy me-1"></i>Copy prompt</button>
                </div>`;
            box.innerHTML = `
                <p class="text-brown small mb-2">Connect Claude or any app that supports MCP. It can read your board and suggest changes; it applies a change only after you say yes in the chat.</p>
                <ol class="small text-brown ps-3 mb-2">
                    <li>In your AI app, add a custom connector (remote MCP server) with this URL.</li>
                    <li>Sign in to Make Your Reps when it asks, and allow access.</li>
                    <li>Run one of the prompts below, or the built-in prompts the server provides.</li>
                </ol>
                <div class="input-group input-group-sm mb-3">
                    <input class="form-control" readonly value="${this.esc(d.mcp_url)}" aria-label="MCP server URL">
                    <button class="btn btn-paper" data-int="copy-url"><i class="far fa-copy me-1"></i>Copy URL</button>
                </div>
                <div class="ai-cards">
                    ${card('curate_fitness_plan', 'fa-dumbbell', 'Curate fitness plan with AI', 'Tune your plan around moves you dislike and the days that suit you.')}
                    ${card('analyse_habits', 'fa-chart-line', 'Analyse habits with AI', 'Find habits that slip and get smaller versions or better slots.')}
                </div>
                <h6 class="small fw-bold mt-3 mb-1">Connected apps</h6>
                ${(d.apps || []).length ? `<ul class="list-unstyled small mb-0">${d.apps.map(a => `
                    <li class="d-flex align-items-center justify-content-between gap-2 py-1">
                        <span><i class="fas fa-plug me-1"></i>${this.esc(a.name)} <span class="text-brown">· connected ${this.esc(this.when(a.connected_at))}${a.last_used_at ? ' · used ' + this.esc(this.when(a.last_used_at)) : ''}</span></span>
                        <button class="btn btn-paper btn-sm" data-int="ai-revoke" data-id="${this.esc(a.id)}">Disconnect</button>
                    </li>`).join('')}</ul>` : '<p class="small text-brown mb-0">None yet.</p>'}
                <div id="ai-note" class="small mt-2"></div>`;
        }
        if (log) {
            const rows = d.changes || [];
            log.innerHTML = rows.length ? rows.map(p => `
                <div class="ai-change ${p.status === 'undone' ? 'undone' : ''}">
                    <div class="d-flex justify-content-between align-items-start gap-2">
                        <div class="small text-brown">${this.esc(this.when(p.applied_at))}${p.client ? ' · ' + this.esc(p.client) : ''}${p.status === 'undone' ? ' · undone' : ''}</div>
                        ${p.can_undo ? `<button class="btn btn-paper btn-sm" data-int="ai-undo" data-id="${this.esc(p.proposal_id)}"><i class="fas fa-rotate-left me-1"></i>Undo</button>` : ''}
                    </div>
                    <div class="ai-change-summary">${this.esc(p.summary)}</div>
                </div>`).join('') : '<p class="small text-brown mb-0">Nothing yet. Changes an AI applies show here, with Undo for 7 days.</p>';
        }
    },

    async copy(text, noteId, msg) {
        try { await navigator.clipboard.writeText(text); this.note(noteId, msg); }
        catch (e) { this.note(noteId, 'Copy isn’t available here. Select the text and copy it.', false); }
    },

    async undo(id, btn) {
        btn.disabled = true;
        const res = await apiClient.post(`board/api/integrations/ai/changes/${id}/undo/`, {});
        if (res.status !== 'success') { btn.disabled = false; return showError(res.error || 'Could not undo'); }
        await this.load(true);
    },

    async revoke(id) {
        if (!confirm('Disconnect this AI app? It will need your permission again to connect.')) return;
        await apiClient.delete(`board/api/integrations/ai/apps/${encodeURIComponent(id)}/`);
        await this.load(true);
    },

    onClick(e) {
        const b = e.target.closest('[data-int]');
        if (!b) return;
        const a = b.dataset.int;
        if (a === 'strava-connect') return this.stravaConnect();
        if (a === 'strava-save') return this.stravaSave();
        if (a === 'strava-sync') return this.stravaSync(b);
        if (a === 'strava-disconnect') return this.stravaDisconnect();
        if (a === 'strava-all') { this.showAll = !this.showAll; return this.renderStrava(); }
        if (a === 'copy-url') return this.copy(this.ai.mcp_url, 'ai-note', 'MCP URL copied.');
        if (a === 'copy-prompt') return this.copy(this.ai.prompts[b.dataset.prompt] || '', 'ai-note', 'Prompt copied. Paste it into your AI app.');
        if (a === 'ai-undo') return this.undo(b.dataset.id, b);
        if (a === 'ai-revoke') return this.revoke(b.dataset.id);
    },

    init() {
        if (this._ready) return;
        this._ready = true;
        const pane = document.getElementById('sp-integrations');
        if (!pane) return;
        pane.addEventListener('click', (e) => this.onClick(e));
        pane.addEventListener('change', (e) => {
            if (e.target.matches('[data-int="strava-always"]')) this.stravaAlways(e.target.checked);
        });
        const tab = document.getElementById('tab-integrations');
        if (tab) tab.addEventListener('shown.bs.tab', () => this.load(true));
        // Back from Strava's consent page
        const params = new URLSearchParams(window.location.search);
        const st = params.get('strava');
        if (st) {
            history.replaceState({}, '', window.location.pathname);
            setTimeout(() => {
                if (typeof switchPane === 'function') switchPane('settings');
                if (tab) tab.click();
                const msg = { connected: 'Strava connected.', denied: 'Strava wasn’t connected.', scope: 'Allow activity access on Strava to connect.',
                              limited: 'Strava sync is in limited beta: all spots are taken.', error: 'Strava connection failed. Try again.' }[st];
                if (msg) (st === 'connected' ? showSuccess : showError)(msg);
            }, 300);
        }
    },
};

document.addEventListener('DOMContentLoaded', () => Integrations.init());
if (document.readyState !== 'loading') Integrations.init();
