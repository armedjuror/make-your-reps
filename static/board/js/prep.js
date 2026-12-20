/**
 * prep.js — Software Prep Companion in Make Your Reps: the prep habit's quantity heatmap on the Habits
 * page, and Settings → Integrations → Software Prep Companion (connection, AI-parsed resume profile with
 * view / edit / export / delete). Identical in the web app and the Chrome extension (no inline handlers).
 */
const Prep = {
    base() { return location.protocol === 'chrome-extension:' ? 'https://makeyourreps.com/' : '/'; },
    esc(s) { const d = document.createElement('div'); d.textContent = s == null ? '' : String(s); return d.innerHTML; },
    css() {
        if (document.getElementById('prep-css')) return;
        const st = document.createElement('style');
        st.id = 'prep-css';
        st.textContent = `
.prep-heat{display:grid;grid-auto-flow:column;grid-template-rows:repeat(7,10px);gap:2px;margin:8px 0 2px;overflow-x:auto;justify-content:start}
.prep-heat i{width:10px;height:10px;border-radius:2px;background:var(--grid-dots,#454036);display:block}
.prep-heat i.l1{background:rgba(var(--accent-rgb,186,130,56),.35)}.prep-heat i.l2{background:rgba(var(--accent-rgb,186,130,56),.6)}
.prep-heat i.l3{background:rgba(var(--accent-rgb,186,130,56),.85)}.prep-heat i.l4{background:var(--gold,#d4af37)}
.prep-managed .habit-days{pointer-events:none;opacity:.85}
.prep-note{font-size:12px;color:var(--ink-gray,#918c73)}
.prep-profile{white-space:pre-wrap;font:12px/1.4 ui-monospace,monospace;max-height:280px;overflow:auto;background:var(--surface-raised,#2a2a2a);padding:8px;border-radius:6px}`;
        document.head.appendChild(st);
    },

    // ── Habits page ──────────────────────────────────────
    async decorateHabits(habits, container) {
        if (!container || !Array.isArray(habits)) return;
        const prep = habits.map((h, i) => [h, container.children[i]]).filter(([h, row]) => h.kind === 'prep' && row);
        if (!prep.length) return;
        this.css();
        const res = await apiClient.get('board/api/prep/heatmap/', { silent: true });
        const data = res.status === 'success' ? res.data : null;
        for (const [, row] of prep) {
            row.classList.add('prep-managed');
            const box = document.createElement('div');
            box.className = 'prep-heatbox';
            box.innerHTML = `<div class="prep-note"><i class="fas fa-laptop-code me-1"></i>Logged by Software Prep Companion and your AI. Squares show problems, revisions and applications per day.</div>`;
            if (data) box.appendChild(this.heat(data));
            row.appendChild(box);
        }
    },

    heat(data) {
        const grid = document.createElement('div');
        grid.className = 'prep-heat';
        const totals = {};
        for (const [d, v] of Object.entries(data.days || {})) totals[d] = Object.values(v).reduce((a, b) => a + b, 0);
        const max = Math.max(1, ...Object.values(totals));
        const start = new Date(data.from + 'T12:00:00');
        start.setDate(start.getDate() - ((start.getDay() + 6) % 7));   // back to Monday
        const end = new Date(data.to + 'T12:00:00');
        for (let d = new Date(start); d <= end; d.setDate(d.getDate() + 1)) {
            const key = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
            const n = totals[key] || 0;
            const i = document.createElement('i');
            if (n) i.className = n >= max * 0.75 ? 'l4' : n >= max * 0.5 ? 'l3' : n >= max * 0.25 ? 'l2' : 'l1';
            const parts = Object.entries((data.days || {})[key] || {}).map(([k, v]) => `${v} ${k.replace('_', ' ')}`);
            i.title = `${key}${parts.length ? ': ' + parts.join(', ') : ''}`;
            grid.appendChild(i);
        }
        return grid;
    },

    // ── Settings → Integrations ──────────────────────────
    async loadSettings() {
        const box = document.getElementById('prep-body');
        if (!box) return;
        this.css();
        const res = await apiClient.get('board/api/prep/', { silent: true });
        if (res.status !== 'success') { box.innerHTML = '<p class="text-brown small mb-0">Couldn’t load.</p>'; return; }
        this.state = res.data;
        this.render();
    },

    render(editing = false) {
        const box = document.getElementById('prep-body');
        const d = this.state || {};
        const live = (d.connections || []).filter(c => c.state === 'active');
        const fold = document.getElementById('fold-prep');
        if (fold) { fold.textContent = live.length ? 'Connected' : 'Not connected'; fold.classList.toggle('on', !!live.length); }
        const conn = (d.connections || []).slice(0, 3).map(c => `<li>${this.esc(c.state)}${c.version ? ' · v' + this.esc(c.version) : ''}${c.last_sync_at ? ' · last sync ' + new Date(c.last_sync_at).toLocaleString() : ''}</li>`).join('');
        const prof = d.profile;
        box.innerHTML = `
            <p class="text-brown small mb-2">The free Software Prep Companion Chrome extension turns your interview-prep plan into a habit here,
                and lets your AI run system design, coding and resume rounds through MCP. Connect it from the extension's Settings.</p>
            ${conn ? `<ul class="small mb-2">${conn}</ul>` : '<p class="small mb-2">No extension connected.</p>'}
            ${d.habit ? `<p class="small mb-3">Prep habit: <b>${this.esc(d.habit.name)}</b> (${this.esc(d.habit.status)})</p>` : ''}
            <h6 class="mt-2">Resume profile</h6>
            <p class="text-brown small mb-2">What your AI parsed from a resume you shared in chat, used for resume rounds. The resume file is never stored.</p>
            ${!prof ? '<p class="small mb-0">No profile yet.</p>' : editing
                ? `<textarea class="form-control" id="prep-profile-edit" rows="12">${this.esc(JSON.stringify(prof.data, null, 2))}</textarea>
                   <div class="mt-2"><button class="btn btn-paper btn-sm btn-primary" data-prep="save">Save</button>
                   <button class="btn btn-paper btn-sm" data-prep="cancel">Cancel</button></div>`
                : `<div class="prep-profile">${this.esc(JSON.stringify(prof.data, null, 2))}</div>
                   <div class="small text-brown mt-1">Version ${prof.version}</div>
                   <div class="mt-2"><button class="btn btn-paper btn-sm" data-prep="edit">Edit</button>
                   <a class="btn btn-paper btn-sm" href="${this.base()}board/api/prep/profile/?download=1">Export</a>
                   <button class="btn btn-paper btn-sm btn-danger" data-prep="delete">Delete</button></div>`}
            <div id="prep-note" class="small mt-2"></div>`;
    },

    async onClick(e) {
        const btn = e.target.closest('[data-prep]');
        if (!btn) return;
        const a = btn.dataset.prep;
        if (a === 'edit') return this.render(true);
        if (a === 'cancel') return this.render(false);
        if (a === 'save') {
            let data;
            try { data = JSON.parse(document.getElementById('prep-profile-edit').value); } catch { return showError('That isn’t valid JSON'); }
            const res = await apiClient.put('board/api/prep/profile/', { data });
            if (res.status === 'success') { showSuccess('Profile saved'); return this.loadSettings(); }
            return showError(res.error || 'Could not save');
        }
        if (a === 'delete') {
            if (!confirm('Delete your resume profile? Your AI will need a resume again for resume rounds.')) return;
            const res = await apiClient.delete('board/api/prep/profile/');
            if (res.status === 'success') { showSuccess('Profile deleted'); this.loadSettings(); }
        }
    },

    init() {
        if (this._ready) return;
        this._ready = true;
        const box = document.getElementById('prep-body');
        if (box) box.addEventListener('click', (e) => this.onClick(e));
        const tab = document.getElementById('tab-integrations');
        if (tab) tab.addEventListener('shown.bs.tab', () => this.loadSettings());
    },
};

document.addEventListener('DOMContentLoaded', () => Prep.init());
if (document.readyState !== 'loading') Prep.init();
