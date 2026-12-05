/**
 * Squads UI: right dock (desktop), Squads | Bookmarks pager (mobile), slide-over,
 * Squads page, squad page (Today · Goals · Leaderboard · Focus · Challenges · Feed ·
 * Heatmap · Settings), Today pulse (at-risk + nudges), push setup.
 *
 * Forms are conversational sentences, like the New Habit modal.
 */
const Squads = {
    boards: [],
    current: null,       // squad detail being shown
    tab: 'today',
    flags: {},
    TABS: ['today', 'goals', 'leaderboard', 'focus', 'challenges', 'feed', 'heatmap', 'settings'],
    TAB_LABELS: { today: 'Today', goals: 'Goals', leaderboard: 'Leaderboard', focus: 'Focus', challenges: 'Challenges',
                  feed: 'Feed', heatmap: 'Heatmap', settings: 'Settings' },

    // ── plumbing ──
    esc(s) { const d = document.createElement('div'); d.textContent = s == null ? '' : String(s); return d.innerHTML; },
    api(path) { return `squads/api/${path}`; },
    async get(path) { return apiClient.get(this.api(path), { silent: true }); },
    async send(method, path, body) {
        return apiClient.makeRequest(this.api(path), { method, body: JSON.stringify(body || {}), silent: method === 'GET' });
    },
    ok(res) { return res && res.status === 'success'; },
    fail(res, fallback) {
        if (res && res.error === 'limit_reached') {
            showError(res.message + ' The owner can upgrade from Settings.', 'Plan limit');
        } else {
            showError((res && res.error) || fallback || 'Something went wrong');
        }
    },
    tz() { try { return Intl.DateTimeFormat().resolvedOptions().timeZone; } catch (e) { return null; } },
    when(iso) {
        const d = new Date(iso);
        return d.toLocaleString(undefined, { weekday: 'short', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' });
    },
    ago(iso) {
        const m = Math.round((Date.now() - new Date(iso)) / 60000);
        if (m < 1) return 'just now';
        if (m < 60) return `${m} min ago`;
        if (m < 1440) return `${Math.round(m / 60)} h ago`;
        return new Date(iso).toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
    },
    initials(name) { return (name || '?').split(/\s+/).slice(0, 2).map(w => w[0]).join('').toUpperCase(); },

    // ── boot ──
    async init() {
        this.bindDock();
        this.bindPager();
        document.getElementById('sq-slideover-backdrop')?.addEventListener('click', () => this.closeSlideover());
        document.addEventListener('click', (e) => {
            const opt = e.target.closest('[data-icon-for]');
            if (opt) this.setIcon(opt.dataset.iconFor, opt.dataset.icon, true);
        });
        await this.refresh();
        this.loadPrefs();
        setInterval(() => this.refresh(), 5 * 60 * 1000);
    },

    async refresh() {
        const res = await this.get('boards/');
        if (!this.ok(res)) return;
        this.boards = res.data;
        this.flags = res.flags || {};
        if (this.flags.squads === false) {
            document.querySelectorAll('[data-squads-entry]').forEach(el => el.setAttribute('hidden', ''));
            return;
        }
        this.renderDock();
        this.renderPager();
        this.renderPulse();
        if (document.getElementById('pane-squads')?.style.display === 'block') this.renderPage();
    },

    route(hash) {
        const parts = hash.split('/');            // squad/<id>[/<tab>|/join]
        const id = parseInt(parts[1], 10);
        if (!id) return switchPane('squads');
        this.open(id, parts[2] || 'today');
    },

    // ── right dock (desktop) ──
    tileHtml(b, compact) {
        const isChallenge = b.type === 'challenge';
        const badge = isChallenge ? `${b.day || 0}/${b.days || ''}` : (b.streak ? `🔥${b.streak}` : '');
        const dot = b.at_risk && b.pending_me ? '<span class="tile-dot" title="At risk and you are pending"></span>' : '';
        const title = `${b.name}${isChallenge ? ` · day ${b.day}/${b.days}` : b.streak ? ` · ${b.streak}-day streak` : ''}`;
        const click = isChallenge ? `window.location.href='/c/${b.slug}/'` : `Squads.openSlideover(${b.id})`;
        return `<button class="squad-tile ${isChallenge ? 'challenge' : ''}" data-alert="${b.at_risk && b.pending_me ? 1 : 0}"
                    onclick="${click}" title="${this.esc(title)}">${this.esc(b.emoji || '✨')}${dot}${badge && !compact ? `<span class="tile-badge">${this.esc(badge)}</span>` : ''}</button>`;
    },

    renderDock() {
        const el = document.getElementById('squad-dock-scroll');
        if (!el) return;
        el.innerHTML = this.boards.map(b => this.tileHtml(b)).join('');
        this.updateDockFades();
    },

    bindDock() {
        document.getElementById('squad-dock-scroll')?.addEventListener('scroll', () => this.updateDockFades(), { passive: true });
        window.addEventListener('resize', () => this.updateDockFades());
    },

    /** Fades only on the side where tiles are hidden; a red dot there if a hidden squad is alerting. */
    updateDockFades() {
        const list = document.getElementById('squad-dock-list');
        const sc = document.getElementById('squad-dock-scroll');
        if (!list || !sc) return;
        const top = sc.scrollTop > 2;
        const bottom = sc.scrollTop + sc.clientHeight < sc.scrollHeight - 2;
        list.classList.toggle('fade-top', top);
        list.classList.toggle('fade-bottom', bottom);
        let hiddenTop = false, hiddenBottom = false;
        const box = sc.getBoundingClientRect();
        sc.querySelectorAll('.squad-tile[data-alert="1"]').forEach(t => {
            const r = t.getBoundingClientRect();
            if (r.bottom <= box.top + 8) hiddenTop = true;
            if (r.top >= box.bottom - 8) hiddenBottom = true;
        });
        list.querySelector('.dock-edge-dot.top')?.classList.toggle('on', hiddenTop);
        list.querySelector('.dock-edge-dot.bottom')?.classList.toggle('on', hiddenBottom);
    },

    // ── mobile pager: Squads | Bookmarks ──
    PAGE_MAX: 8,   // 5 x 2 grid; the last two cells are All squads and New squad

    renderPager() {
        const el = document.getElementById('dock-page-squads');
        if (!el) return;
        const shown = this.boards.slice(0, this.PAGE_MAX);
        const extra = this.boards.length - shown.length;
        el.innerHTML = shown.map(b => this.tileHtml(b, false)).join('')
            + `<button class="squad-tile add" onclick="switchPane('squads')" title="All squads" aria-label="All squads">${extra > 0 ? `+${extra}` : '<i class="fas fa-grip"></i>'}</button>`
            + `<button class="squad-tile add" onclick="Squads.openCreate()" title="New squad" aria-label="New squad"><i class="fas fa-plus"></i></button>`;
        const alerting = this.boards.some(b => b.at_risk && b.pending_me);
        const pages = document.getElementById('dock-pages');
        if (!this._pagerPlaced && pages) {
            this._pagerPlaced = true;
            let last = 0;
            try { last = parseInt(localStorage.getItem('mr_dock_page') || '0', 10); } catch (e) {}
            this.goPage(alerting ? 0 : last, true);
            try {
                if (!localStorage.getItem('mr_dock_peeked')) {
                    pages.classList.add('peek');
                    localStorage.setItem('mr_dock_peeked', '1');
                }
            } catch (e) {}
        }
        this._alerting = alerting;
        this.syncPagerLabels();
    },

    bindPager() {
        const pages = document.getElementById('dock-pages');
        if (!pages) return;
        document.querySelectorAll('.dock-pager-labels button').forEach(b =>
            b.addEventListener('click', () => this.goPage(parseInt(b.dataset.page, 10))));
        pages.addEventListener('scroll', () => {
            clearTimeout(this._pagerT);
            this._pagerT = setTimeout(() => {
                const page = Math.round(pages.scrollLeft / Math.max(1, pages.clientWidth));
                try { localStorage.setItem('mr_dock_page', String(page)); } catch (e) {}
                this.syncPagerLabels();
            }, 80);
        }, { passive: true });
        // Bookmarks page: 5 x 2 grid with a +N tile, no horizontal scroll inside a page
        const bm = document.getElementById('dock-page-bookmarks');
        if (bm) new MutationObserver(() => this.trimBookmarks(bm)).observe(bm, { childList: true });
    },

    trimBookmarks(bm) {
        if (this._trimming) return;
        this._trimming = true;
        const tiles = [...bm.querySelectorAll('.reading-list-item')];
        if (tiles.length > this.PAGE_MAX) {
            tiles.slice(this.PAGE_MAX).forEach(t => t.remove());
            bm.querySelector('.reading-list-add-btn')?.remove();
            const more = document.createElement('button');
            more.className = 'reading-list-add-btn';
            more.textContent = `+${tiles.length - this.PAGE_MAX}`;
            more.onclick = () => switchPane('reading-list');
            bm.appendChild(more);
        }
        this._trimming = false;
    },

    goPage(n, instant) {
        const pages = document.getElementById('dock-pages');
        if (!pages) return;
        pages.scrollTo({ left: n * pages.clientWidth, behavior: instant ? 'auto' : 'smooth' });
        setTimeout(() => this.syncPagerLabels(), instant ? 0 : 350);
    },

    syncPagerLabels() {
        const pages = document.getElementById('dock-pages');
        if (!pages) return;
        const page = Math.round(pages.scrollLeft / Math.max(1, pages.clientWidth));
        document.querySelectorAll('.dock-pager-labels button').forEach(b =>
            b.classList.toggle('on', parseInt(b.dataset.page, 10) === page));
        const dot = document.querySelector('.dock-pager-labels button[data-page="0"] .label-dot');
        if (dot) dot.hidden = !(this._alerting && page === 1);
    },

    // ── slide-over (dock click) ──
    async openSlideover(id) {
        const panel = document.getElementById('sq-slideover');
        const b = this.boards.find(x => x.id === id) || { name: '', emoji: '' };
        panel.innerHTML = `<button class="sq-close" onclick="Squads.closeSlideover()" aria-label="Close"><i class="fas fa-times"></i></button>
            <h3>${this.esc(b.emoji)} ${this.esc(b.name)}</h3><div class="sq-empty">Loading…</div>`;
        panel.classList.add('open');
        document.getElementById('sq-slideover-backdrop').classList.add('open');
        const res = await this.get(`boards/${id}/today/`);
        if (!this.ok(res)) { panel.querySelector('.sq-empty').textContent = res.error || 'Could not load'; return; }
        const t = res.data;
        panel.innerHTML = `<button class="sq-close" onclick="Squads.closeSlideover()" aria-label="Close"><i class="fas fa-times"></i></button>
            <h3>${this.esc(b.emoji)} ${this.esc(b.name)}</h3>
            <p class="small text-brown mb-2">${t.started ? `${t.in}/${t.counted} in today · needs ${t.threshold}%` : this.esc(t.invite_prompt)}</p>
            ${this.membersToday(id, t)}
            ${t.goal ? this.goalHtml(t.goal) : ''}
            ${t.next_focus ? `<div class="mt-3 small"><i class="fas fa-stopwatch me-1"></i>Next focus: <strong>${this.esc(this.when(t.next_focus.start_at))}</strong>
                · ${t.next_focus.blocks} × ${t.next_focus.block_minutes} min <a href="${t.next_focus.room_url}">Room →</a></div>` : ''}
            <div class="mt-4"><button class="btn btn-paper btn-primary w-100" onclick="Squads.closeSlideover(); Squads.open(${id})">Open squad →</button></div>`;
    },

    closeSlideover() {
        document.getElementById('sq-slideover')?.classList.remove('open');
        document.getElementById('sq-slideover-backdrop')?.classList.remove('open');
    },

    membersToday(boardId, t) {
        const label = { in: 'in', out: 'pending', away: 'away', off: 'off day', first_day: 'first day', none: '—' };
        return `<ul class="sq-list">${t.members.map(m => `
            <li class="sq-member-row">
                <span class="sq-ring ${m.state}">${this.esc(m.initials)}</span>
                <span class="grow">${this.esc(m.name)}${m.pending && m.pending.length ? `<br><small>hasn't done ${this.esc(m.pending.join(', '))}</small>` : ''}</span>
                <span class="state ${m.state}">${label[m.state] || ''}</span>
                ${m.state === 'out' && t.can_nudge && !m.nudged && m.user_id !== AppConfig.userDetail?.user ? `<button class="btn btn-paper btn-sm" onclick="Squads.nudge(${boardId}, ${m.user_id}, this)">Nudge</button>` : ''}
                ${m.nudged ? '<small>nudged</small>' : ''}
            </li>`).join('')}</ul>`;
    },

    async nudge(boardId, userId, btn) {
        btn.disabled = true;
        const res = await this.send('POST', `boards/${boardId}/nudge/`, { user_id: userId });
        if (this.ok(res)) { btn.outerHTML = '<small>nudged</small>'; } else { btn.disabled = false; this.fail(res); }
    },

    // ── Challenges: log today and leave, from Today and the Squads page ──
    /** Log control for a challenge: a check for a daily habit, an amount box for a target or ladder. */
    chActions(c, withLeave) {
        const slug = this.esc(c.slug);
        let html = '';
        if (c.can_log && (c.kind === 'target' || c.kind === 'ladder')) {
            const n = (x) => Number(x || 0).toLocaleString(undefined, { maximumFractionDigits: 1 });
            html += `<span class="sq-ch-amount">${n(c.value_today)}/${n(c.target_today)}${c.unit ? ` ${this.esc(c.unit)}` : ''}</span>
                <input class="form-control" type="number" min="0" step="any" inputmode="decimal" placeholder="+ add" aria-label="Amount for ${this.esc(c.name)}"
                    onclick="event.stopPropagation()" onkeydown="if(event.key==='Enter')Squads.logChallenge('${slug}', this)">
                <button class="btn btn-paper btn-sm" onclick="event.stopPropagation(); Squads.logChallenge('${slug}', this)">Log</button>`;
        } else if (c.can_log) {
            html += `<button class="sq-ch-check ${c.done_today ? 'on' : ''}" aria-pressed="${!!c.done_today}"
                title="${c.done_today ? 'Done today · tap to undo' : 'Mark today done'}" aria-label="${this.esc(c.name)}: ${c.done_today ? 'done today, undo' : 'mark today done'}"
                onclick="event.stopPropagation(); Squads.logChallenge('${slug}', this)"><i class="fas fa-check"></i></button>`;
        }
        if (c.item_missing) {
            html += `<button class="sq-ch-more sq-ch-fix" title="Your ${c.kind === 'target' || c.kind === 'ladder' ? 'tracker' : 'habit'} for this was deleted: create or link one"
                aria-label="Fix ${this.esc(c.name)}: its ${c.kind === 'target' || c.kind === 'ladder' ? 'tracker' : 'habit'} was deleted"
                onclick="event.stopPropagation(); Squads.fixChallenge('${slug}')"><i class="fas fa-link-slash"></i></button>`;
        }
        if (withLeave && c.is_host) {
            html += `<button class="sq-ch-more" title="Delete challenge" aria-label="Delete ${this.esc(c.name)}"
                onclick="event.stopPropagation(); Squads.deleteChallenge('${slug}')"><i class="fas fa-trash-can"></i></button>`;
        }
        if (withLeave && c.can_leave) {
            html += `<button class="sq-ch-more" title="Leave challenge" aria-label="Leave ${this.esc(c.name)}"
                onclick="event.stopPropagation(); Squads.leaveChallenge('${slug}')"><i class="fas fa-right-from-bracket"></i></button>`;
        }
        return html;
    },

    async logChallenge(slug, el) {
        const c = this.boards.find(b => b.type === 'challenge' && b.slug === slug);
        if (!c) return;
        let body = {};
        if (c.kind === 'target' || c.kind === 'ladder') {
            const input = el.closest('.sq-ch-actions')?.querySelector('input');
            const value = parseFloat(input?.value);
            if (!(value > 0)) { input?.focus(); return; }
            body = { value };
        } else if (c.done_today) {
            body = { done: false };
        }
        el.disabled = true;
        const res = await this.send('POST', `challenges/${slug}/log/`, body);
        el.disabled = false;
        if (!this.ok(res)) return this.fail(res);
        Object.assign(c, { done_today: res.data.done_today, value_today: res.data.value_today, target_today: res.data.target_today });
        this.renderPulse();
        this.renderPage();
    },

    /** The linked habit or tracker was deleted: make a fresh one or link one of the user's own. */
    async fixChallenge(slug) {
        const c = this.boards.find(b => b.type === 'challenge' && b.slug === slug);
        if (!c) return;
        const res = await this.get(`challenges/${slug}/relink/`);
        if (!this.ok(res)) return this.fail(res);
        const what = res.data.item;
        const opts = res.data.options.map(o => `<option value="${o.id}">use my ${what} “${this.esc(o.name)}”</option>`).join('');
        const body = `<div class="sq-sentence">Your ${what} for <strong>${this.esc(c.emoji || '🏁')} ${this.esc(c.name)}</strong> was deleted.
            For this challenge, I'll <select class="form-select d-inline-block w-auto" id="sqr-choice">
                <option value="">create it again</option>${opts}</select>.</div>
            <p class="small text-brown mt-2 mb-0">Days already done stay counted. From now on the challenge reads this ${what}.</p>`;
        this.modal('sq-relink-modal', 'Fix the challenge', body, 'Fix it', async (el) => {
            const id = el.querySelector('#sqr-choice').value;
            const r = await this.send('POST', `challenges/${slug}/relink/`, id ? { item_id: parseInt(id, 10) } : {});
            if (!this.ok(r)) { this.fail(r); return false; }
            await this.refresh();
            return true;
        });
    },

    async deleteChallenge(slug) {
        const c = this.boards.find(b => b.type === 'challenge' && b.slug === slug);
        const name = c && c.name;
        if (!name) return;
        const typed = prompt(`Delete "${name}" for everyone? Its leaderboard and progress go; people keep their habits.\n\nType the challenge's name to confirm:`);
        if (typed === null) return;
        const res = await this.send('DELETE', `challenges/${slug}/`, { confirm_title: typed });
        if (!this.ok(res)) return this.fail(res);
        await this.refresh();
        if (this.current && this.tab === 'challenges') this.tabChallenges();
    },

    async leaveChallenge(slug) {
        const c = this.boards.find(b => b.type === 'challenge' && b.slug === slug);
        if (!c || !confirm(`Leave ${c.name}? You drop off the leaderboard. You can rejoin while joining is open.`)) return;
        const res = await this.send('POST', `challenges/${slug}/leave/`, {});
        if (!this.ok(res)) return this.fail(res);
        await this.refresh();
    },

    // ── Today: at-risk alerts and nudge rows ──
    async renderPulse() {
        const el = document.getElementById('sq-pulse');
        if (!el) return;
        const squads = this.boards.filter(b => b.type === 'squad' && b.started);
        const atRisk = squads.filter(b => b.at_risk && b.pending_me);
        const canNudge = squads.filter(b => b.my_state === 'in' && b.counted_today > b.in_today);
        let html = atRisk.map(b => `
            <div class="sq-pulse-card anomaly-card">
                <div class="head"><span>${this.esc(b.emoji)}</span><span class="grow">${this.esc(b.name)} streak at risk</span>
                    <span class="small">${b.in_today}/${b.counted_today} in · needs ${b.threshold}%</span></div>
                <div class="small mt-1">Your check-in could save ${b.streak ? `the ${b.streak}-day streak` : 'today'}.
                    <a href="#squad/${b.id}" class="ms-1">Open →</a></div>
            </div>`).join('');
        const toLog = this.boards.filter(b => b.type === 'challenge' && b.can_log);
        if (toLog.length) {
            html += `<div class="sq-pulse-card sq-pulse-chs">
                <div class="head"><span>🏁</span><span class="grow">Challenges today</span>
                    <span class="small">${toLog.filter(c => c.done_today).length}/${toLog.length} done</span></div>
                ${toLog.map(c => `<div class="sq-pulse-ch mt-2">
                    <span>${this.esc(c.emoji || '🏁')}</span>
                    <span class="grow"><a class="title" href="/c/${this.esc(c.slug)}/">${this.esc(c.name)}</a>
                        <small class="sub">Day ${c.day}/${c.days}</small></span>
                    <span class="sq-ch-actions">${this.chActions(c, false)}</span></div>`).join('')}
            </div>`;
        }
        const panels = await Promise.all(canNudge.slice(0, 3).map(b => this.get(`boards/${b.id}/today/`).then(r => [b, r])));
        panels.forEach(([b, res]) => {
            if (!this.ok(res)) return;
            res.data.members.filter(m => m.state === 'out' && !m.nudged).forEach(m => {
                const what = (m.pending || [])[0] || 'their check-in';
                html += `<div class="sq-pulse-row accountability-row">
                    <span class="sq-ring out">${this.esc(m.initials)}</span>
                    <span class="grow">${this.esc(m.name)} hasn't done <em>${this.esc(what)}</em> · ${res.data.in}/${res.data.counted} in
                        <small class="text-brown">${this.esc(b.emoji)} ${this.esc(b.name)}</small></span>
                    <button class="btn btn-paper btn-sm" onclick="Squads.nudge(${b.id}, ${m.user_id}, this)">Nudge</button>
                    <button class="btn btn-paper btn-sm" onclick="Squads.openSlideover(${b.id})">Check</button>
                </div>`;
            });
        });
        el.innerHTML = html;
    },

    // ── Squads page ──
    loadPage() { this.renderPage(); this.refresh(); },

    renderPage() {
        const grid = document.getElementById('squads-grid');
        if (!grid) return;
        const squads = this.boards.filter(b => b.type === 'squad');
        const setCount = (id, n) => { const el = document.getElementById(id); if (el) el.textContent = n || ''; };
        setCount('squads-count', squads.length);
        grid.innerHTML = squads.map(b => {
            const pct = b.started && b.counted_today ? Math.round(100 * b.in_today / b.counted_today) : 0;
            const status = b.status !== 'active' ? `<span class="sq-chip sq-chip-quiet">${this.esc(b.status.replace('_', '-'))}</span>`
                : !b.started ? '<span class="sq-chip sq-chip-quiet">invite 1 friend</span>'
                : b.at_risk && b.pending_me ? '<span class="sq-chip sq-chip-risk">at risk</span>'
                : `<span class="sq-today-pill ${b.in_today === b.counted_today ? 'all' : ''}">${b.in_today}/${b.counted_today} in</span>`;
            return `<li class="sq-home-row" onclick="Squads.open(${b.id})" tabindex="0" onkeydown="if(event.key==='Enter')Squads.open(${b.id})">
                <span class="sq-home-emoji">${this.esc(b.emoji || '✨')}</span>
                <span class="grow"><span class="title">${this.esc(b.name)}</span>
                    <small class="sub">${b.members} member${b.members === 1 ? '' : 's'}${b.started ? ` · 🔥 ${b.streak} day${b.streak === 1 ? '' : 's'}` : ''}</small>
                    ${b.started ? `<span class="sq-minibar"><span style="width:${pct}%"></span></span>` : ''}</span>
                ${status}<i class="fas fa-chevron-right sq-chev"></i></li>`;
        }).join('') || `<li class="sq-none sq-home-empty"><div class="sq-join-emoji">👥</div><strong>No squads yet</strong>
            <span>Pick a habit, invite a friend, keep the streak alive together.</span>
            <button class="btn btn-paper btn-sm btn-primary mt-2" onclick="Squads.openCreate()">Create a squad</button></li>`;
        const ch = document.getElementById('challenges-grid');
        const challenges = this.boards.filter(b => b.type === 'challenge');
        setCount('challenges-count', challenges.length);
        if (ch) ch.innerHTML = challenges.map(c => {
            const pct = c.days ? Math.min(100, Math.round(100 * (c.day || 0) / c.days)) : 0;
            return `<li class="sq-home-row" onclick="location.href='/c/${c.slug}/'">
                <span class="sq-home-emoji">${this.esc(c.emoji || '🏁')}</span>
                <span class="grow"><span class="title">${this.esc(c.name)}</span>
                    <small class="sub">Day ${c.day}/${c.days}</small>
                    <span class="sq-minibar"><span style="width:${pct}%"></span></span></span>
                ${c.can_log || c.can_leave || c.is_host ? `<span class="sq-ch-actions">${this.chActions(c, true)}</span>` : ''}
                <span class="sq-chip ${c.status === 'active' ? '' : 'sq-chip-quiet'}">${this.esc(c.status)}</span><i class="fas fa-chevron-right sq-chev"></i></li>`;
        }).join('') || '<li class="sq-none">No challenges yet. <a href="/discover/" target="_blank" rel="noopener">Find one</a> or start your own.</li>';
        const notices = document.getElementById('squads-notices');
        if (notices) notices.innerHTML = squads.filter(b => b.needs_ack).map(b => `
            <div class="sq-notice"><span class="grow">${this.esc(b.added_by || 'Someone')} added you to <strong>${this.esc(b.emoji)} ${this.esc(b.name)}</strong></span>
                <button class="btn btn-paper btn-sm btn-primary" onclick="Squads.ack(${b.id}, true)">Stay</button>
                <button class="btn btn-paper btn-sm" onclick="Squads.ack(${b.id}, false)">Leave</button></div>`).join('');
    },

    async ack(id, stay) {
        const res = await this.send('POST', `boards/${id}/ack/`, { stay });
        if (!this.ok(res)) return this.fail(res);
        await this.refresh();
        if (!stay && this.current?.id === id) switchPane('squads');
        else if (this.current?.id === id) this.open(id, this.tab);
    },

    // ── modal helper ──
    modal(id, title, body, saveLabel, onSave) {
        document.getElementById(id)?.remove();
        const wrap = document.createElement('div');
        wrap.innerHTML = `<div class="modal fade" id="${id}" tabindex="-1"><div class="modal-dialog modal-dialog-centered modal-lg"><div class="modal-content">
            <div class="modal-header"><h5 class="modal-title">${title}</h5><button type="button" class="btn-close" data-bs-dismiss="modal"></button></div>
            <div class="modal-body">${body}</div>
            <div class="modal-footer"><button class="btn btn-paper" data-bs-dismiss="modal">Cancel</button>
                <button class="btn btn-paper btn-primary" id="${id}-save">${saveLabel}</button></div></div></div></div>`;
        document.body.appendChild(wrap.firstElementChild);
        const el = document.getElementById(id);
        const m = new bootstrap.Modal(el);
        document.getElementById(`${id}-save`).addEventListener('click', async () => {
            const btn = document.getElementById(`${id}-save`);
            btn.disabled = true;
            try { if (await onSave(el)) m.hide(); } finally { btn.disabled = false; }
        });
        el.addEventListener('hidden.bs.modal', () => el.remove());
        m.show();
        return el;
    },

    // ── squad icon picker ──
    ICONS: ['📚', '💻', '🧠', '✍️', '🎯', '📈', '💡', '🗣️',
        '💪', '🏃', '🧘', '🚴', '🏊', '⚽', '🥗', '💧',
        '😴', '🏡', '❤️', '🙏', '🌱', '🧹', '💰', '☕',
        '🎨', '🎵', '🎸', '📷', '🌍', '⏰', '🔥', '✨'],

    /** A button showing the icon, opening a grid of icons; the value sits in a hidden input #id. */
    iconPicker(id, value) {
        const v = value || '✨';
        const icons = this.ICONS.includes(v) ? this.ICONS : [v, ...this.ICONS];
        return `<div class="dropdown sq-icon-pick">
            <button type="button" class="sq-icon-btn" id="${id}-btn" data-bs-toggle="dropdown" aria-expanded="false" aria-label="Squad icon ${this.esc(v)}, change">
                <span id="${id}-show">${this.esc(v)}</span><i class="fas fa-chevron-down" aria-hidden="true"></i></button>
            <input type="hidden" id="${id}" value="${this.esc(v)}">
            <div class="dropdown-menu sq-icon-menu" role="listbox" aria-label="Squad icon">${icons.map(e =>
                `<button type="button" class="sq-icon-opt${e === v ? ' active' : ''}" role="option" aria-selected="${e === v}" data-icon-for="${id}" data-icon="${this.esc(e)}">${this.esc(e)}</button>`).join('')}</div>
        </div>`;
    },

    /** Set the picker's icon; `picked` marks a choice the user made (templates stop overriding it). */
    setIcon(id, icon, picked) {
        const input = document.getElementById(id);
        if (!input) return;
        input.value = icon;
        if (picked) delete input.dataset.auto;
        const show = document.getElementById(`${id}-show`);
        if (show) show.textContent = icon;
        document.getElementById(`${id}-btn`)?.setAttribute('aria-label', `Squad icon ${icon}, change`);
        input.parentElement.querySelectorAll('[data-icon-for]').forEach(b => {
            const on = b.dataset.icon === icon;
            b.classList.toggle('active', on);
            b.setAttribute('aria-selected', on);
        });
    },

    // ── create a squad (B1) ──
    TEMPLATE_EMOJI: { study: '📚', fitness: '💪', family: '🏡', custom: '✨' },

    openCreate() {
        // Name and emoji only: nothing lands on anyone's board until habits are added inside the squad.
        const body = `
            <div class="sq-sentence">I'm starting a squad called
                <input class="form-control" id="sqc-name" placeholder="DSA grind" maxlength="80">
                ${this.iconPicker('sqc-emoji', '📚')}
                for <select class="form-select" id="sqc-template">
                    <option value="study">studying</option><option value="fitness">fitness</option>
                    <option value="family">family</option><option value="custom">something else</option></select>.</div>
            <p class="small text-brown mt-3 mb-0">You'll pick the squad's habits next. Nothing is added to your board until you do.</p>`;
        const el = this.modal('sq-create-modal', 'New squad', body, 'Create squad', () => this.saveCreate());
        el.querySelector('#sqc-emoji').dataset.auto = '1';   // follows the template until the user picks one
        el.querySelector('#sqc-template').addEventListener('change', e => {
            if (el.querySelector('#sqc-emoji').dataset.auto) this.setIcon('sqc-emoji', this.TEMPLATE_EMOJI[e.target.value] || '✨');
        });
        setTimeout(() => el.querySelector('#sqc-name')?.focus(), 300);
    },




    async saveCreate() {
        const name = document.getElementById('sqc-name').value.trim();
        if (!name) { showError('Give your squad a name'); return false; }
        const res = await this.send('POST', 'boards/', {
            name, emoji: document.getElementById('sqc-emoji').value.trim(),
            template: document.getElementById('sqc-template').value, timezone: this.tz() });
        if (!this.ok(res)) { this.fail(res); return false; }
        await this.refresh();
        this.open(res.data.id, 'today');
        return true;
    },

    // ── squad page ──
    async open(id, tab) {
        if (currentPane !== 'squad') switchPane('squad');
        this.tab = this.TABS.includes(tab) ? tab : 'today';
        const joining = tab === 'join';
        history.replaceState(null, '', `#squad/${id}/${this.tab}`);
        const page = document.getElementById('squad-page');
        if (!this.current || this.current.id !== id) page.innerHTML = '<div class="sq-empty">Loading…</div>';
        const res = await this.get(`boards/${id}/`);
        if (!this.ok(res)) { page.innerHTML = `<div class="sq-empty">${this.esc(res.error || 'Squad not found')}</div>`; return; }
        this.current = res.data;
        this.renderSquad(joining);
    },

    isAdmin() { return ['owner', 'admin'].includes(this.current?.role); },

    renderSquad(joining) {
        const b = this.current;
        const page = document.getElementById('squad-page');
        const rings = b.member_list.map(m => {
            return `<span class="sq-ring" data-ring="${m.user_id}" title="${this.esc(m.name)}">${this.esc(m.initials)}</span>`;
        }).join('');
        page.innerHTML = `
            ${b.needs_ack ? `<div class="sq-notice"><span class="grow">${this.esc(b.added_by || 'Someone')} added you to <strong>${this.esc(b.name)}</strong></span>
                <button class="btn btn-paper btn-sm btn-primary" onclick="Squads.ack(${b.id}, true)">Stay</button>
                <button class="btn btn-paper btn-sm" onclick="Squads.ack(${b.id}, false)">Leave</button></div>` : ''}
            ${b.status !== 'active' ? `<div class="sq-notice"><span class="grow">This squad is ${b.status === 'archived' ? 'archived' : 'read-only on the current plan'}: you can look, not log.</span></div>` : ''}
            <div class="sq-header">
                <span class="emoji">${this.esc(b.emoji || '✨')}</span>
                <div><h2>${this.esc(b.name)}</h2>
                    <div class="stats"><span>🔥 <strong>${b.streak}</strong> day streak</span><span>best <strong>${b.best_streak}</strong></span>
                        <span><strong>${b.members}</strong> member${b.members === 1 ? '' : 's'}</span><span id="sq-team-score"></span></div></div>
                <span class="spacer"></span>
                <button class="btn btn-paper btn-primary" onclick="Squads.share()"><i class="fa-brands fa-whatsapp me-1"></i>Invite</button>
            </div>
            <div class="sq-rings" id="sq-rings">${rings}</div>
            <div class="sq-tabs">${this.TABS.map(t => `<button class="${t === this.tab ? 'on' : ''}" onclick="Squads.switchTab('${t}')">${this.TAB_LABELS[t]}</button>`).join('')}</div>
            <div id="sq-tab-body"></div>`;
        this.loadTab(joining);
        this.get(`boards/${b.id}/leaderboard/`).then(r => {
            if (this.ok(r)) { const s = document.getElementById('sq-team-score'); if (s) s.innerHTML = `team <strong>${r.data.team_score}</strong> this week`; }
        });
    },

    switchTab(t) {
        this.tab = t;
        history.replaceState(null, '', `#squad/${this.current.id}/${t}`);
        document.querySelectorAll('.sq-tabs button').forEach(b => b.classList.toggle('on', b.textContent === this.TAB_LABELS[t]));
        this.loadTab();
    },

    body() { return document.getElementById('sq-tab-body'); },

    async loadTab(joining) {
        const fn = { today: 'tabToday', goals: 'tabGoals', leaderboard: 'tabLeaderboard', focus: 'tabFocus',
                     challenges: 'tabChallenges', feed: 'tabFeed', heatmap: 'tabHeatmap', settings: 'tabSettings' }[this.tab];
        this.body().innerHTML = '<div class="sq-empty">Loading…</div>';
        try { await this[fn](joining); } catch (e) { this.body().innerHTML = `<div class="sq-empty">${this.esc(e.message)}</div>`; }
    },

    // Today tab: one card per section, add-forms tucked behind "+ Add".
    section(id, title, count, aside, body, addForm, opts = {}) {
        const addBtn = opts.addOnclick
            ? `<button class="sq-add-btn" onclick="${opts.addOnclick}"><i class="fas fa-plus"></i> ${opts.addLabel || 'Add'}</button>`
            : addForm ? `<button class="sq-add-btn" onclick="Squads.toggleAdd('${id}')"><i class="fas fa-plus"></i> ${opts.addLabel || 'Add'}</button>` : '';
        return `<section class="sq-sec ${opts.cls || ''}" id="sq-sec-${id}">
            <header class="sq-sec-head">
                <h3>${title}${count != null && count !== '' ? ` <span class="sq-count">${count}</span>` : ''}</h3>
                <span class="sq-sec-aside">${aside || ''}</span>
                ${opts.actions || ''}${addBtn}
            </header>
            ${body}
            ${addForm ? `<div class="sq-sec-add" id="sq-add-${id}" ${opts.open ? '' : 'hidden'}>${addForm}</div>` : ''}
            ${opts.foot ? `<footer class="sq-sec-foot">${opts.foot}</footer>` : ''}
        </section>`;
    },

    toggleAdd(id) {
        const el = document.getElementById(`sq-add-${id}`);
        if (!el) return;
        el.hidden = !el.hidden;
        if (!el.hidden) el.querySelector('input')?.focus();
    },

    act(icon, title, onclick, on) {
        return `<button class="sq-act${on ? ' on' : ''}" title="${title}" aria-label="${title}" onclick="${onclick}"><i class="${icon}"></i></button>`;
    },

    async tabToday(joining) {
        const b = this.current;
        const wantTpl = this.isAdmin() && (!b.habits.length || !b.trackers.length);
        const [today, overlaps, tpl] = await Promise.all([this.get(`boards/${b.id}/today/`), this.get(`boards/${b.id}/overlaps/`),
            wantTpl ? this.get(`templates/${b.template || 'custom'}/`) : null]);
        const sugg = tpl && this.ok(tpl) ? tpl.data : null;
        const suggestBox = (items, label) => items.length ? `<div class="sq-suggest"><span class="sq-label">${label}</span>${items.join('')}</div>` : '';
        const t = today.data;
        if (this.ok(today)) t.members.forEach(m => document.querySelector(`[data-ring="${m.user_id}"]`)?.classList.add(m.state));
        let html = '';

        if (this.ok(today) && !t.started) {
            html += `<div class="sq-invite-bar"><span class="wave">👋</span>
                <span class="grow"><strong>${this.esc(t.invite_prompt)}</strong><small>Streak, leaderboard and heatmap start once there are 2 of you.</small></span>
                <button class="btn btn-paper btn-sm btn-primary" onclick="Squads.share()"><i class="fa-brands fa-whatsapp me-1"></i>Invite</button></div>`;
        }

        if (this.ok(overlaps) && overlaps.data.length) {
            html += this.section('overlaps', 'Already tracking this?', null, '', `<ul class="sq-list">${overlaps.data.map(o => `<li>
                <span class="grow">${this.esc(o.squad_name)} <small>↔ yours: ${this.esc(o.personal_name)}</small></span>
                <button class="btn btn-paper btn-sm btn-primary" onclick="Squads.resolve('${o.type}', ${o.squad_item}, ${o.personal_item}, 'link')" title="One log counts for both">Link</button>
                <button class="btn btn-paper btn-sm" onclick="Squads.resolve('${o.type}', ${o.squad_item}, ${o.personal_item}, 'adopt')" title="Your item takes the squad's setup">Adopt</button>
                <button class="btn btn-paper btn-sm" onclick="Squads.resolve('${o.type}', ${o.squad_item}, ${o.personal_item}, 'separate')">Keep separate</button></li>`).join('')}</ul>`);
        }

        if (this.ok(today)) {
            html += this.section('members', 'Who\'s in', null,
                t.started ? `<strong>${t.in}/${t.counted}</strong> in · needs ${t.threshold}%` : '', this.membersToday(b.id, t));
        }

        const habitRows = b.habits.map(h => {
            const meta = [];
            if (h.steps.length) meta.push(h.steps.map(s => this.esc(s.name + (s.target ? ' ' + s.target : ''))).join(' · '));
            if (h.pending_rule) meta.push(`${h.pending_rule.is_core ? 'core' : 'optional'} from ${this.esc(h.pending_rule.from)}`);
            if (!h.assigned_to_me) meta.push('not assigned to you');
            else if (h.opted_out) meta.push('you opted out');
            if (h.my_reminder) meta.push(`<i class="far fa-bell"></i> ${this.esc(h.my_reminder.slice(0, 5))}`);
            const acts = [];
            if (h.my_copy) acts.push(this.act('far fa-clock', 'My timing', `Squads.myTiming(${h.id})`));
            if (!h.is_core && h.assigned_to_me) acts.push(h.opted_out
                ? this.act('fas fa-user-plus', 'Opt in', `Squads.opt(${h.id}, true)`)
                : this.act('fas fa-user-minus', 'Opt out', `Squads.opt(${h.id}, false)`));
            if (this.isAdmin()) acts.push(this.act(h.is_core ? 'fas fa-star' : 'far fa-star',
                h.is_core ? 'Core: decides the streak. Click to make optional (from tomorrow)' : 'Optional. Click to make core (from tomorrow)',
                `Squads.toggleCore(${h.id}, ${!h.is_core})`, h.is_core));
            return `<li class="${h.opted_out || !h.assigned_to_me ? 'dim' : ''}">
                <span class="grow"><span class="title">${this.esc(h.habit)}</span>
                    <span class="sq-chip ${h.is_core ? '' : 'sq-chip-quiet'}">${h.is_core ? 'core' : 'optional'}</span>
                    ${meta.length ? `<small class="sub">${meta.join(' · ')}</small>` : ''}</span>
                <span class="sq-acts">${acts.join('')}</span></li>`;
        }).join('');
        const habitSugg = !b.habits.length && sugg ? sugg.habits.map(h =>
            `<button class="sq-suggest-chip" onclick="Squads.addSuggestedHabit(this, ${this.esc(JSON.stringify(h.habit))}, ${!!h.is_core})"><i class="fas fa-plus"></i> ${this.esc(h.habit)}${h.is_core ? ' <small>core</small>' : ''}</button>`) : [];
        const noHabits = this.isAdmin()
            ? '<li class="sq-none">No habits yet. Add the ones you\'ll do together: each member gets them on their own board.</li>'
            : '<li class="sq-none">No habits yet. An admin adds them.</li>';
        html += this.section('habits', 'Habits', b.habits.length || null, 'log in your Today · counts everywhere',
            `<ul class="sq-list">${habitRows || noHabits}</ul>${suggestBox(habitSugg, 'Ideas')}`,
            this.isAdmin() ? `<div class="sq-inline-form sq-sentence">We all
                <input class="form-control form-control-sm" id="sq-new-habit" placeholder="solve 2 problems" onkeydown="if(event.key==='Enter')Squads.addHabit()">
                every day, and it <select class="form-select form-select-sm" id="sq-new-habit-core"><option value="1">decides the streak</option><option value="0">is optional</option></select>
                <button class="btn btn-paper btn-sm btn-primary" onclick="Squads.addHabit()">Add</button></div>` : '', { open: !b.habits.length });

        const me = AppConfig.userDetail?.user;
        const open = b.todos.filter(td => !td.is_done).length;
        const todoRows = b.todos.map(td => {
            const meta = [td.completion_mode === 'assigned' ? this.esc(td.assignee_name) : 'anyone'];
            if (td.deadline) meta.push(`due ${this.esc(this.when(td.deadline))}`);
            if (td.completed_by) meta.push(`done by ${this.esc(td.completed_by)}`);
            return `<li class="${td.is_done ? 'done' : ''}">
                <input type="checkbox" class="form-check-input" ${td.is_done ? 'checked' : ''} ${td.completion_mode === 'assigned' && td.assignee !== me ? 'disabled title="Only the assignee can close this"' : ''}
                    onchange="Squads.closeTodo(${td.id}, this.checked, this)">
                <span class="grow"><span class="title">${this.esc(td.task_name)}</span><small class="sub">${meta.join(' · ')}</small></span></li>`;
        }).join('');
        html += this.section('todos', 'Todos', b.todos.length ? `${open} open` : null, '',
            `<ul class="sq-list">${todoRows || '<li class="sq-none">No squad todos.</li>'}</ul>`,
            `<div class="sq-inline-form sq-sentence">Someone needs to
                <input class="form-control form-control-sm" id="sq-new-todo" placeholder="book the court" onkeydown="if(event.key==='Enter')Squads.addTodo()">
                and <select class="form-select form-select-sm" id="sq-new-todo-who"><option value="">anyone can close it</option>
                    ${b.member_list.map(m => `<option value="${m.user_id}">${this.esc(m.name)} closes it</option>`).join('')}</select>
                <button class="btn btn-paper btn-sm btn-primary" onclick="Squads.addTodo()">Add</button></div>`);

        if (b.trackers.length || this.isAdmin()) {
            const trackerRows = b.trackers.map(m => `<li>
                <span class="grow"><span class="title">${this.esc(m.name)}</span>${m.unit ? ` <small>${this.esc(m.unit)}</small>` : ''}</span>
                <span class="sq-chip ${m.my_copy ? '' : 'sq-chip-quiet'}" title="${m.my_copy ? 'Logs from your tracker count' : 'Not linked to your trackers'}">${m.my_copy ? 'linked' : 'not linked'}</span></li>`).join('');
            const trackerSugg = !b.trackers.length && sugg && sugg.tracker ? [
                `<button class="sq-suggest-chip" onclick="Squads.addSuggestedTracker(this, ${this.esc(JSON.stringify(sugg.tracker.name))}, ${this.esc(JSON.stringify(sugg.tracker.unit || ''))})"><i class="fas fa-plus"></i> ${this.esc(sugg.tracker.name)}${sugg.tracker.unit ? ` <small>${this.esc(sugg.tracker.unit)}</small>` : ''}</button>`] : [];
            html += this.section('trackers', 'Trackers', b.trackers.length || null, '',
                `<ul class="sq-list">${trackerRows || '<li class="sq-none">No trackers yet.</li>'}</ul>${suggestBox(trackerSugg, 'Idea')}`,
                this.isAdmin() ? `<div class="sq-inline-form sq-sentence">Track
                    <input class="form-control form-control-sm" id="sq-new-tracker" placeholder="problems solved" onkeydown="if(event.key==='Enter')Squads.addTracker()"> in
                    <input class="form-control form-control-sm" id="sq-new-tracker-unit" placeholder="problems" style="width:110px">
                    <button class="btn btn-paper btn-sm btn-primary" onclick="Squads.addTracker()">Add</button></div>` : '');
        }

        this.body().innerHTML = `<div class="sq-today">${html}</div>`;
        if (joining) window.scrollTo({ top: 0 });
    },

    async resolve(type, squadItem, personalItem, choice) {
        const res = await this.send('POST', `boards/${this.current.id}/overlaps/`, { type, squad_item: squadItem, personal_item: personalItem, choice });
        if (!this.ok(res)) return this.fail(res);
        this.open(this.current.id, 'today');
    },

    /** Each member sets their own reminder time on their linked copy. */
    myTiming(squadHabitId) {
        const h = this.current.habits.find(x => x.id === squadHabitId);
        if (!h || !h.my_copy) return;
        if (typeof showHabitSettings === 'function') showHabitSettings(String(h.my_copy), h.habit, h.detail || '', h.habit, h.my_reminder);
        else switchPane('trackers');
    },

    async opt(habitId, optIn) {
        const res = await this.send('POST', `boards/${this.current.id}/opt/`, { habit: habitId, opt_in: optIn });
        if (!this.ok(res)) return this.fail(res);
        this.open(this.current.id, 'today');
    },

    async toggleCore(habitId, isCore) {
        const res = await this.send('PATCH', `boards/${this.current.id}/habits/${habitId}/`, { is_core: isCore });
        if (!this.ok(res)) return this.fail(res);
        showSuccess('This applies from tomorrow. Nothing already logged is recomputed.', 'Scheduled');
        this.open(this.current.id, 'today');
    },

    async addHabit() {
        const habit = document.getElementById('sq-new-habit').value.trim();
        if (!habit) return;
        const res = await this.send('POST', `boards/${this.current.id}/habits/`, { habit, is_core: document.getElementById('sq-new-habit-core').value === '1' });
        if (!this.ok(res)) return this.fail(res);
        this.open(this.current.id, 'today');
    },

    async addSuggestedHabit(btn, habit, isCore) {
        btn.disabled = true;
        const res = await this.send('POST', `boards/${this.current.id}/habits/`, { habit, is_core: isCore });
        if (!this.ok(res)) { btn.disabled = false; return this.fail(res); }
        this.open(this.current.id, 'today');
    },

    async addSuggestedTracker(btn, name, unit) {
        btn.disabled = true;
        const res = await this.send('POST', `boards/${this.current.id}/trackers/`, { name, unit });
        if (!this.ok(res)) { btn.disabled = false; return this.fail(res); }
        this.open(this.current.id, 'today');
    },

    async addTracker() {
        const name = document.getElementById('sq-new-tracker').value.trim();
        if (!name) return;
        const res = await this.send('POST', `boards/${this.current.id}/trackers/`, { name, unit: document.getElementById('sq-new-tracker-unit').value.trim() });
        if (!this.ok(res)) return this.fail(res);
        this.open(this.current.id, 'today');
    },

    async addTodo() {
        const task_name = document.getElementById('sq-new-todo').value.trim();
        if (!task_name) return;
        const who = document.getElementById('sq-new-todo-who').value;
        const res = await this.send('POST', `boards/${this.current.id}/todos/`, who
            ? { task_name, completion_mode: 'assigned', assignee: parseInt(who, 10) } : { task_name });
        if (!this.ok(res)) return this.fail(res);
        this.open(this.current.id, 'today');
    },

    async closeTodo(id, done, box) {
        const res = await apiClient.put(`board/api/tasks/${id}/`, { is_done: done }, { silent: true });
        if (!res || res.status === 'failed') { box.checked = !done; return this.fail(res); }
        this.open(this.current.id, 'today');
    },

    // Goals tab
    goalHtml(g) {
        return `<div class="sq-goal"><div class="top"><strong>${this.esc(g.title)}</strong><span><strong>${g.total}</strong> / ${g.target} ${this.esc(g.unit)}</span></div>
            <div class="sq-bar"><span style="width:${Math.min(100, g.pct)}%"></span></div>
            <div class="small text-brown mt-1">${g.pct}% · ${g.pace_per_day != null && g.days_left ? `${g.pace_per_day}/day to finish · ${g.days_left} days left` : 'period over'}</div></div>`;
    },

    async tabGoals() {
        const b = this.current;
        const res = await this.get(`boards/${b.id}/goals/`);
        if (!this.ok(res)) throw new Error(res.error);
        let html = res.data.map(g => {
            const max = Math.max(1, ...g.shares.map(s => Math.max(s.value, s.fair_share)));
            const shares = g.shares.map(s => `<li><span class="grow"><span class="title">${this.esc(s.name)}</span>
                    <span class="sq-minibar"><span style="width:${Math.round(100 * s.value / max)}%"></span><i style="left:${Math.round(100 * s.fair_share / max)}%" title="fair share ${s.fair_share}"></i></span></span>
                <span class="sq-num">${s.value}<small> / ${s.fair_share}</small></span></li>`).join('');
            return this.section(`goal-${g.id}`, this.esc(g.title), null,
                g.pace_per_day != null && g.days_left ? `${g.days_left} days left` : 'period over',
                `<div class="sq-goal-hero"><div class="sq-big">${g.total}<small> / ${g.target} ${this.esc(g.unit)}</small></div>
                    <div class="sq-bar lg"><span style="width:${Math.min(100, g.pct)}%"></span></div>
                    <div class="sq-sub-line"><span>${g.pct}% done</span>${g.pace_per_day != null && g.days_left ? `<span>${g.pace_per_day}/day to finish</span>` : ''}</div></div>
                 ${shares ? `<div class="sq-label mt-3 mb-1">Who's carried what <small class="text-brown">· line = fair share</small></div><ul class="sq-list">${shares}</ul>` : ''}`,
                '', { actions: this.isAdmin() ? this.act('far fa-trash-can', 'Remove goal', `Squads.deleteGoal(${g.id})`) : '' });
        }).join('');
        if (!res.data.length) html += `<div class="sq-sec sq-empty-card"><div class="sq-join-emoji">🎯</div><strong>No team goal yet</strong>
            <p class="small text-brown mb-0">${this.isAdmin() ? 'Pick a number to hit together. Everyone\'s logs add up.' : 'An admin can set one: everyone\'s logs add up toward it.'}</p></div>`;
        if (this.isAdmin()) {
            const sources = b.trackers.map(m => `<option value="t:${m.id}">${this.esc(m.unit || m.name)} (${this.esc(m.name)})</option>`)
                .concat(b.habits.map(h => `<option value="h:${h.id}">check-ins of ${this.esc(h.habit)}</option>`)).join('');
            html += this.section('newgoal', 'New goal', null, '', '', sources ? `<div class="sq-inline-form sq-sentence">Together we'll hit
                <input class="form-control form-control-sm" type="number" id="sq-goal-target" placeholder="500" style="width:100px">
                <select class="form-select form-select-sm" id="sq-goal-source">${sources}</select> by
                <input class="form-control form-control-sm" type="date" id="sq-goal-end" style="width:160px">
                <button class="btn btn-paper btn-sm btn-primary" onclick="Squads.addGoal()">Set goal</button></div>
                <p class="small text-brown mb-2">The unit is locked once set. Late joiners' shares are pro-rated.</p>`
                : '<p class="small text-brown my-2">Add a squad tracker or habit on the Today tab first.</p>',
                { cls: 'sq-sec-ghost', addLabel: 'Set a goal', open: !res.data.length });
        }
        this.body().innerHTML = `<div class="sq-today">${html}</div>`;
    },

    async addGoal() {
        const [kind, id] = document.getElementById('sq-goal-source').value.split(':');
        const body = { target: document.getElementById('sq-goal-target').value, period_end: document.getElementById('sq-goal-end').value || null };
        body[kind === 't' ? 'tracker' : 'habit'] = parseInt(id, 10);
        if (kind === 'h') body.aggregation = 'count';
        const res = await this.send('POST', `boards/${this.current.id}/goals/`, body);
        if (!this.ok(res)) return this.fail(res);
        this.tabGoals();
    },

    async deleteGoal(id) {
        const res = await this.send('DELETE', `boards/${this.current.id}/goals/${id}/`);
        if (!this.ok(res)) return this.fail(res);
        this.tabGoals();
    },

    // Leaderboard tab (cooperative: team score prominent, no last place)
    async tabLeaderboard(week) {
        const b = this.current;
        const res = await this.get(`boards/${b.id}/leaderboard/${week ? `?week=${week}` : ''}`);
        if (!this.ok(res)) throw new Error(res.error);
        const d = res.data;
        const prev = new Date(d.week_start); prev.setDate(prev.getDate() - 7);
        const next = new Date(d.week_start); next.setDate(next.getDate() + 7);
        const nav = `<span class="sq-weeknav">${this.act('fas fa-chevron-left', 'Previous week', `Squads.tabLeaderboard('${prev.toISOString().slice(0, 10)}')`)}
            <span>Week of ${this.esc(d.week_start)}</span>${this.act('fas fa-chevron-right', 'Next week', `Squads.tabLeaderboard('${next.toISOString().slice(0, 10)}')`)}</span>`;
        if (d.hidden) {
            this.body().innerHTML = `<div class="sq-today">${this.section('lb', 'Leaderboard', null, nav, '<div class="sq-empty">History beyond your plan\'s window is hidden, not deleted.</div>')}</div>`;
            return;
        }
        const max = Math.max(1, ...d.rows.map(r => r.points));
        const rows = d.rows.map((r, i) => `<li class="${r.me ? 'me' : ''}"><span class="sq-rank">${i + 1}</span>
            <span class="grow"><span class="title">${this.esc(r.name)}</span>${r.me ? ' <small>you</small>' : ''} ${r.mvp ? '<span class="sq-mvp">★ MVP</span>' : ''}
                <span class="sq-minibar"><span style="width:${Math.round(100 * r.points / max)}%"></span></span></span>
            <span class="sq-num">${r.points}<small> pts</small></span></li>`).join('');
        this.body().innerHTML = `<div class="sq-today">
            ${this.section('team', 'Team score', null, nav,
                `<div class="sq-goal-hero text-center"><div class="sq-big">${d.team_score}</div><div class="sq-sub-line justify-content-center"><span>resets ${this.esc(d.resets)}</span></div></div>`,
                '', { actions: this.act('fas fa-share-nodes', 'Weekly recap card', `Squads.recap('${d.week_start}')`) })}
            ${this.section('lb', 'This week', d.rows.length || null, '', `<ul class="sq-list sq-lb">${rows || '<li class="sq-none">No points yet this week.</li>'}</ul>`, '',
                { foot: `<details><summary>How points work</summary><ul class="sq-points">
                    <li><b>10</b> your own core check-in</li><li><b>+5</b> each, when the day survives</li><li><b>+5</b> the check-in that saves the day</li>
                    <li><b>15</b> focus session with 2+ people completing</li><li><b>+3</b> when your nudge works</li></ul></details>` })}
        </div>`;
    },

    async recap(week) {
        const res = await this.get(`boards/${this.current.id}/recap/?week=${week}`);
        if (!this.ok(res)) return this.fail(res);
        window.open(res.data.share_url, '_blank', 'noopener');
    },

    // Focus tab
    async tabFocus() {
        const b = this.current;
        const res = await this.get(`boards/${b.id}/focus/`);
        if (!this.ok(res)) throw new Error(res.error);
        const me = AppConfig.userDetail?.user;
        const up = res.data.upcoming.map(s => `<li>
            <span class="grow"><span class="title">${this.esc(this.when(s.start_at))}</span>
                <small class="sub">${s.blocks} × ${s.block_minutes} min · ${this.esc(s.title)} · host ${this.esc(s.host)} · ${s.rsvp.yes} going</small></span>
            <span class="sq-seg" title="RSVP is optional">
                <button class="${s.rsvp.mine === 'yes' ? 'on' : ''}" onclick="Squads.rsvp(${s.id}, 'yes')">Going</button>
                <button class="${s.rsvp.mine === 'no' ? 'on' : ''}" onclick="Squads.rsvp(${s.id}, 'no')">Can't</button></span>
            <span class="sq-acts"><a class="sq-act" href="${s.room_url}" title="Open room" aria-label="Open room"><i class="fas fa-door-open"></i></a>
                ${s.host_id === me || this.isAdmin() ? this.act('fas fa-xmark', 'Cancel (sends a calendar cancellation)', `Squads.cancelFocus(${s.id})`) : ''}</span></li>`).join('');
        const past = res.data.past.map(s => `<li>
            <span class="grow"><span class="title">${this.esc(new Date(s.start_at).toLocaleDateString(undefined, { day: 'numeric', month: 'short' }))}</span>
                <span class="sq-chip ${s.quorum_met ? '' : 'sq-chip-quiet'}">${s.quorum_met ? 'points' : 'solo'}</span>
                <small class="sub">${s.attendance.map(a => `${this.esc(a.name)} ${a.minutes}m${a.completed ? ' ✓' : ''}`).join(' · ') || 'nobody joined'}</small></span>
            <span class="sq-num">${s.duration_minutes}<small> min</small></span></li>`).join('');
        const habits = b.habits.map(h => `<option value="${h.id}">${this.esc(h.habit)}</option>`).join('');
        this.body().innerHTML = `<div class="sq-today">
            ${this.section('focus-up', 'Upcoming sessions', res.data.upcoming.length || null, '',
                `<ul class="sq-list">${up || '<li class="sq-none">Nothing scheduled.</li>'}</ul>`,
                `<div class="sq-inline-form sq-sentence">Let's focus on <input class="form-control form-control-sm" type="datetime-local" id="sq-f-start" style="width:220px">
                    for <input class="form-control form-control-sm" type="number" id="sq-f-blocks" value="2" min="1" max="8" style="width:64px"> ×
                    <input class="form-control form-control-sm" type="number" id="sq-f-min" value="50" min="5" max="180" style="width:72px"> min
                    ${habits ? `and count it as <select class="form-select form-select-sm" id="sq-f-habit"><option value="">nothing</option>${habits}</select>` : ''}
                    <button class="btn btn-paper btn-sm btn-primary" onclick="Squads.scheduleFocus()">Schedule</button></div>
                 <p class="small text-brown mb-2">Calendar invite for everyone. Stay 80% of the time to complete; points need 2+ people completing.</p>`,
                { addLabel: 'Schedule', open: !res.data.upcoming.length })}
            ${this.section('focus-past', 'Past sessions', res.data.past.length || null, '', `<ul class="sq-list">${past || '<li class="sq-none">No sessions yet.</li>'}</ul>`)}
        </div>`;
    },

    async scheduleFocus() {
        const start = document.getElementById('sq-f-start').value;
        if (!start) return showError('Pick a time');
        const body = { start_at: new Date(start).toISOString(), blocks: parseInt(document.getElementById('sq-f-blocks').value, 10),
                       block_minutes: parseInt(document.getElementById('sq-f-min').value, 10) };
        const habit = document.getElementById('sq-f-habit')?.value;
        if (habit) body.linked_habit = parseInt(habit, 10);
        const res = await this.send('POST', `boards/${this.current.id}/focus/`, body);
        if (!this.ok(res)) return this.fail(res);
        this.tabFocus();
    },

    async rsvp(id, response) {
        const res = await this.send('POST', `focus/${id}/rsvp/`, { response });
        if (!this.ok(res)) return this.fail(res);
        this.tabFocus();
    },

    async cancelFocus(id) {
        if (!confirm('Cancel this session for everyone?')) return;
        const res = await this.send('DELETE', `boards/${this.current.id}/focus/${id}/`);
        if (!this.ok(res)) return this.fail(res);
        this.tabFocus();
    },

    // Challenges tab
    async tabChallenges() {
        const b = this.current;
        const res = await this.get(`challenges/?board=${b.id}`);
        if (!this.ok(res)) throw new Error(res.error);
        const kinds = { streak: 'Streak', target: 'Daily target', ladder: 'Ladder', versus: 'Squad vs squad' };
        const rows = res.data.map(c => {
            const status = c.me ? `<span class="sq-chip">day ${c.me.day}/${c.me.days}</span>`
                : c.join_open ? `<button class="btn btn-paper btn-sm btn-primary" onclick="Squads.joinChallenge('${c.slug}')">Join</button>`
                : `<span class="sq-chip sq-chip-quiet">${this.esc(c.phase || 'closed')}</span>`;
            const del = c.is_host ? `<button class="sq-ch-more" title="Delete challenge" aria-label="Delete ${this.esc(c.title)}"
                onclick="Squads.deleteChallenge('${this.esc(c.slug)}')"><i class="fas fa-trash-can"></i></button>` : '';
            return `<li><span class="sq-row-emoji">${this.esc(c.emoji || '🏁')}</span>
                <span class="grow"><a class="title" href="${c.url}">${this.esc(c.title)}</a>
                    <small class="sub">${kinds[c.kind] || this.esc(c.kind)} · ${c.days} days from ${this.esc(c.start_date)} · ${c.participant_count} in${c.me ? ` · ${c.me.skips_left} skips left` : ''}</small></span>
                ${status}${del}</li>`;
        }).join('');
        this.body().innerHTML = `<div class="sq-today">
            ${this.section('ch', 'Challenges', res.data.length || null, '',
                `<ul class="sq-list">${rows || '<li class="sq-none">No challenges in this squad yet.</li>'}</ul>`, '',
                { addOnclick: `Squads.openChallenge(${b.id})`, addLabel: 'New challenge',
                  foot: '<a href="/discover/" target="_blank" rel="noopener">Browse public challenges <i class="fas fa-arrow-right"></i></a>' })}
        </div>`;
    },

    async joinChallenge(slug) {
        const res = await this.send('POST', `challenges/${slug}/join/`, { timezone: this.tz() });
        if (!this.ok(res)) return this.fail(res);
        this.refresh();
        if (this.current) this.tabChallenges();
    },

    openChallenge(boardId) {
        const squads = this.boards.filter(b => b.type === 'squad');
        const parent = boardId || this.current?.id || squads[0]?.id;
        const start = new Date(); start.setDate(start.getDate() + 1);
        const body = `<div class="sq-sentence">I challenge
                <select class="form-select" id="chc-vis">${squads.length ? `<option value="squad">my squad</option>` : ''}<option value="link">anyone with the link</option><option value="public">everyone</option></select>
                ${squads.length ? `<select class="form-select" id="chc-parent">${squads.map(s => `<option value="${s.id}" ${s.id === parent ? 'selected' : ''}>${this.esc(s.emoji)} ${this.esc(s.name)}</option>`).join('')}</select>` : ''}
                to <input class="form-control" id="chc-item" placeholder="solve 2 problems">
                <span id="chc-target-wrap" hidden><input class="form-control" type="number" id="chc-target" placeholder="10" style="width:90px">
                    <input class="form-control" id="chc-unit" placeholder="reps" style="width:100px">
                    <span id="chc-step-wrap" hidden>, adding <input class="form-control" type="number" id="chc-step" value="1" style="width:80px"> each day</span></span>
                every day for <input class="form-control" type="number" id="chc-days" value="30" min="1" max="365" style="width:90px"> days,
                starting <input class="form-control" type="date" id="chc-start" value="${start.toISOString().slice(0, 10)}" style="width:170px">,
                with <input class="form-control" type="number" id="chc-skips" value="2" min="0" max="30" style="width:80px"> skips.</div>
            <div class="sq-sentence mt-2">It's a <select class="form-select" id="chc-kind"><option value="streak">streak</option><option value="target">daily target</option>
                <option value="ladder">ladder</option><option value="versus">squad versus squad</option></select> challenge;
                late joiners <select class="form-select" id="chc-late"><option value="prorate">count pro-rated</option><option value="ineligible">can't complete officially</option></select>.</div>`;
        const el = this.modal('sq-challenge-modal', 'New challenge', body, 'Start challenge', () => this.saveChallenge());
        const kind = el.querySelector('#chc-kind');
        kind.addEventListener('change', () => {
            el.querySelector('#chc-target-wrap').hidden = !['target', 'ladder'].includes(kind.value);
            el.querySelector('#chc-step-wrap').hidden = kind.value !== 'ladder';
        });
        const vis = el.querySelector('#chc-vis');
        vis.addEventListener('change', () => { const p = el.querySelector('#chc-parent'); if (p) p.hidden = vis.value !== 'squad' && kind.value !== 'versus'; });
    },

    async saveChallenge() {
        const g = id => document.getElementById(id);
        const item = g('chc-item').value.trim();
        if (!item) { showError('What is the challenge?'); return false; }
        const body = { title: item.charAt(0).toUpperCase() + item.slice(1), item_name: item, visibility: g('chc-vis').value, kind: g('chc-kind').value,
                       days: parseInt(g('chc-days').value, 10) || 30, start_date: g('chc-start').value, skip_tokens: parseInt(g('chc-skips').value, 10) || 0,
                       late_join: g('chc-late').value, timezone: this.tz(), daily_target: g('chc-target').value || null,
                       unit: g('chc-unit').value, ladder_step: g('chc-step').value || null };
        if (g('chc-parent') && (body.visibility === 'squad' || body.kind === 'versus')) body.parent_board = parseInt(g('chc-parent').value, 10);
        const res = await this.send('POST', 'challenges/', body);
        if (!this.ok(res)) { this.fail(res); return false; }
        await this.refresh();
        if (body.visibility !== 'squad') {
            const url = `${location.origin}${res.data.url}`;
            try { await navigator.clipboard.writeText(url); } catch (e) {}
            showSuccess(`Share it: ${url} (copied)`, 'Challenge created');
        }
        if (this.current && this.tab === 'challenges') this.tabChallenges();
        return true;
    },

    // Feed tab
    async tabFeed() {
        const b = this.current;
        const res = await this.get(`boards/${b.id}/feed/`);
        if (!this.ok(res)) throw new Error(res.error);
        const emojis = res.emojis || [];
        const items = res.data.map(f => `<li class="sq-feed-row">
            <span class="grow"><span class="sq-feed-text">${this.esc(f.text)}</span>
                ${f.reactable ? `<span class="sq-reacts">${emojis.map(e => {
                    const n = f.reactions.counts[e] || 0;
                    return `<button class="sq-react ${f.reactions.mine === e ? 'mine' : ''} ${n ? '' : 'zero'}" onclick="Squads.react(${f.id}, '${e}', ${f.reactions.mine === e})">${e}${n ? ` ${n}` : ''}</button>`;
                }).join('')}</span>` : ''}</span>
            <time>${this.esc(this.ago(f.created_at))}</time></li>`).join('');
        this.body().innerHTML = `<div class="sq-today">${this.section('feed', 'Activity', null, '',
            `<ul class="sq-list">${items || '<li class="sq-none">Nothing yet. Check-ins, sessions and milestones show up here.</li>'}</ul>`)}</div>`;
    },

    async react(feedId, emoji, isMine) {
        const res = await this.send(isMine ? 'DELETE' : 'POST', `boards/${this.current.id}/feed/${feedId}/react/`, { emoji });
        if (!this.ok(res)) return this.fail(res);
        this.tabFeed();
    },

    // Heatmap tab
    async tabHeatmap() {
        const b = this.current;
        const res = await this.get(`boards/${b.id}/heatmap/`);
        if (!this.ok(res)) throw new Error(res.error);
        const first = res.data[0] ? (new Date(res.data[0].day).getDay() + 6) % 7 : 0;
        const pad = Array(first).fill('<span></span>').join('');
        const survived = res.data.filter(c => c.status === 'survived').length;
        const broken = res.data.filter(c => c.status === 'broken').length;
        this.body().innerHTML = `<div class="sq-today">
            ${this.section('heat', 'Streak history', null, `<strong>${survived}</strong> survived · <strong>${broken}</strong> broken`,
                `<div class="sq-heatmap">${pad}${res.data.map(c => `<button class="sq-cell ${c.status}" style="--pct:${c.pct || 0}"
                    title="${this.esc(c.day)}: ${this.esc(c.status.replace('_', ' '))}${c.counted ? ` · ${c.in}/${c.counted} in` : ''}"
                    onclick="Squads.heatDay('${c.day}')"></button>`).join('')}</div>`, '',
                { foot: `<div class="sq-legend"><span><span class="sq-cell survived"></span>survived</span><span><span class="sq-cell broken"></span>broken</span>
                    <span><span class="sq-cell below" style="--pct:50"></span>below threshold</span><span><span class="sq-cell off"></span>off / away</span>
                    <span><span class="sq-cell pre_start"></span>before start</span><span class="ms-auto">tap a day for details</span></div>` })}
            <div id="sq-heat-day"></div></div>`;
    },

    async heatDay(day) {
        const res = await this.get(`boards/${this.current.id}/heatmap/${day}/`);
        const box = document.getElementById('sq-heat-day');
        if (!this.ok(res) || !box) return;
        const d = res.data;
        const label = new Date(day).toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' });
        box.innerHTML = this.section('heat-day', this.esc(label), null, d.status ? `${this.esc(d.status.replace('_', ' '))} · <strong>${d.pct}%</strong> in` : '',
            d.status ? `<ul class="sq-list">${d.members.map(m => `<li><span class="sq-ring ${this.esc(m.state)}">${this.esc((m.name || '?').slice(0, 2).toUpperCase())}</span>
                <span class="grow"><span class="title">${this.esc(m.name)}</span><small class="sub">${this.esc(m.state.replace('_', ' '))}</small></span>
                <span class="sq-num">${m.points}<small> pts</small></span></li>`).join('')}</ul>`
            : '<p class="small text-brown my-2">Not evaluated yet: a day closes at the late-log cutoff.</p>');
        box.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    },

    // Settings tab
    async tabSettings() {
        const b = this.current;
        const admin = this.isAdmin();
        const [members, suggestions] = await Promise.all([this.get(`boards/${b.id}/members/`), admin ? this.get(`boards/${b.id}/suggestions/`) : null]);
        const me = AppConfig.userDetail?.user;
        const friends = this.ok(members) ? members.data.addable_friends : [];
        const sugg = suggestions && this.ok(suggestions) ? suggestions.data : [];

        const invite = this.section('invite', 'Invite', null, 'links expire after 7 days',
            `<div class="sq-btn-row"><button class="btn btn-paper btn-primary btn-sm" onclick="Squads.share()"><i class="fa-brands fa-whatsapp me-1"></i>Share link</button>
                <button class="btn btn-paper btn-sm" onclick="Squads.copyInvite()"><i class="fas fa-link me-1"></i>Copy link</button>
                ${admin ? `<span class="ms-auto"></span><button class="sq-textbtn" onclick="Squads.regenerate()">New link</button><button class="sq-textbtn" onclick="Squads.revoke()">Revoke all</button>` : ''}</div>
             ${sugg.length ? `<div class="sq-label mt-3 mb-1">Suggestions</div><ul class="sq-list">${sugg.map(x => `<li><span class="grow"><span class="title">${this.esc(x.name)}</span><small class="sub">suggested by ${this.esc(x.suggested_by)}</small></span>
                <button class="btn btn-paper btn-sm btn-primary" onclick="Squads.decide(${x.id}, true)">Add</button><button class="btn btn-paper btn-sm" onclick="Squads.decide(${x.id}, false)">Decline</button></li>`).join('')}</ul>` : ''}`,
            friends.length ? `<div class="sq-inline-form sq-sentence">${admin ? 'Add' : 'Suggest'} <select class="form-select form-select-sm" id="sq-add-friend">${friends.map(f => `<option value="${f.user_id}">${this.esc(f.name)}</option>`).join('')}</select>
                ${admin ? 'to the squad' : 'to an admin'} <button class="btn btn-paper btn-sm btn-primary" onclick="Squads.addFriend()">${admin ? 'Add' : 'Suggest'}</button></div>` : '',
            { addLabel: admin ? 'Add a friend' : 'Suggest a friend' });

        const memberRows = b.member_list.map(m => {
            const acts = [];
            if (admin && m.role !== 'owner' && m.user_id !== me) {
                acts.push(this.act(m.role === 'admin' ? 'fas fa-user-shield' : 'fas fa-shield-halved', m.role === 'admin' ? 'Make member' : 'Make admin',
                    `Squads.setRole(${m.user_id}, '${m.role === 'admin' ? 'member' : 'admin'}')`, m.role === 'admin'));
            }
            if (b.role === 'owner' && m.user_id !== me) acts.push(this.act('fas fa-crown', 'Make owner', `Squads.transfer(${m.user_id})`));
            if (admin && m.role !== 'owner' && m.user_id !== me) acts.push(this.act('fas fa-user-minus', 'Remove from squad', `Squads.remove(${m.user_id})`));
            if (m.user_id !== me) acts.push(this.act('fas fa-ban', 'Block', `Squads.blockUser(${m.user_id})`));
            return `<li><span class="sq-ring">${this.esc(m.initials)}</span>
                <span class="grow"><span class="title">${this.esc(m.name)}</span>${m.user_id === me ? ' <small>you</small>' : ''}</span>
                ${m.role !== 'member' ? `<span class="sq-chip">${this.esc(m.role)}</span>` : ''}
                <span class="sq-acts">${acts.join('')}</span></li>`;
        }).join('');
        const membersSec = this.section('members-set', 'Members', b.member_list.length, '', `<ul class="sq-list">${memberRows}</ul>`);

        const mine = this.section('me', 'Just me', null, '',
            `<div class="sq-setting"><div><div class="title">Away</div><small class="sub">Away days don't count against the streak.</small></div>
                <div class="sq-setting-ctl"><input class="form-control form-control-sm" type="date" id="sq-away" value="${this.esc(b.my_away_until || '')}">
                    <button class="btn btn-paper btn-sm" onclick="Squads.setAway()">Save</button>
                    ${b.my_away_until ? '<button class="sq-textbtn" onclick="Squads.setAway(true)">I\'m back</button>' : ''}</div></div>
             <div class="sq-setting"><div><div class="title">Mute squad</div><small class="sub">You still hear about being added and calendar events.</small></div>
                <div class="form-check form-switch m-0"><input class="form-check-input" type="checkbox" id="sq-mute" ${b.muted ? 'checked' : ''} onchange="Squads.mute(this.checked)" aria-label="Mute this squad"></div></div>`);

        const squad = admin ? this.section('squad-set', 'Squad rules', null, 'changes apply from tomorrow',
            `<div class="sq-setting"><div class="title">Name</div><div class="sq-setting-ctl">
                    ${this.iconPicker('sq-set-emoji', b.emoji)}
                    <input class="form-control form-control-sm" id="sq-set-name" value="${this.esc(b.name)}"></div></div>
             <div class="sq-setting"><div><div class="title">Day survives at</div><small class="sub">auto: 100% for 2, 70% for 3+${b.settings.pending_threshold ? ` · ${b.settings.pending_threshold.pct || 'auto'}% from ${this.esc(b.settings.pending_threshold.from)}` : ''}</small></div>
                <div class="sq-setting-ctl"><input class="form-control form-control-sm" type="number" id="sq-set-threshold" min="10" max="100" placeholder="auto" value="${b.settings.streak_threshold_pct || ''}" style="width:80px"> % in</div></div>
             <div class="sq-setting"><div><div class="title">Late logs close</div><small class="sub">next day, in the squad's time zone</small></div>
                <div class="sq-setting-ctl"><input class="form-control form-control-sm" type="number" id="sq-set-cutoff" min="0" max="23" value="${b.settings.late_log_cutoff_hour}" style="width:64px">:00
                    <input class="form-control form-control-sm" id="sq-set-tz" value="${this.esc(b.timezone)}" style="width:160px"></div></div>
             <div class="text-end my-2"><button class="btn btn-paper btn-sm btn-primary" onclick="Squads.saveSettings()">Save changes</button></div>`) : '';

        const more = this.section('more', 'More', null, '',
            `<div class="sq-btn-row">
                <button class="btn btn-paper btn-sm" onclick="Squads.leave()">Leave squad</button>
                ${admin ? `<button class="btn btn-paper btn-sm" onclick="Squads.archive(${b.status === 'archived'})">${b.status === 'archived' ? 'Restore' : 'Archive (read-only)'}</button>` : ''}
                ${b.role === 'owner' ? '<button class="btn btn-paper btn-sm btn-danger" onclick="Squads.deleteSquad()">Delete squad</button>' : ''}
                <span class="ms-auto"></span>
                <a class="sq-textbtn" href="/squads/api/export/?format=csv">Export my history</a>
                <button class="sq-textbtn" onclick="Squads.report('squad', ${b.id})">Report</button></div>`, '', { cls: 'sq-sec-danger' });

        this.body().innerHTML = `<div class="sq-today">${invite}${membersSec}${mine}${squad}${more}</div>`;
    },

    async invite(body) {
        const res = body ? await this.send('POST', `boards/${this.current.id}/invite/`, body) : await this.get(`boards/${this.current.id}/invite/`);
        if (!this.ok(res)) { this.fail(res); return null; }
        return res.data;
    },

    /** One tap: the share sheet (WhatsApp first on phones), else WhatsApp web. */
    async share() {
        const inv = await this.invite({ channel: navigator.share ? 'share_sheet' : 'whatsapp' });
        if (!inv) return;
        if (navigator.share) {
            try { await navigator.share({ title: this.current.name, text: inv.text, url: inv.url }); return; } catch (e) { if (e.name === 'AbortError') return; }
        }
        window.open(inv.whatsapp, '_blank', 'noopener');
    },

    async copyInvite() {
        const inv = await this.invite({ channel: 'copy' });
        if (!inv) return;
        try { await navigator.clipboard.writeText(inv.url); showSuccess('Invite link copied', 'Copied'); } catch (e) { prompt('Invite link', inv.url); }
    },

    async regenerate() {
        const inv = await this.invite({ regenerate: true });
        if (inv) showSuccess('Old links stop working. New link: ' + inv.url, 'New invite link');
    },

    async revoke() {
        const res = await this.send('DELETE', `boards/${this.current.id}/invite/`);
        if (!this.ok(res)) return this.fail(res);
        showSuccess('All invite links for this squad are revoked.', 'Revoked');
    },

    async addFriend() {
        const res = await this.send('POST', `boards/${this.current.id}/members/`, { user_id: parseInt(document.getElementById('sq-add-friend').value, 10) });
        if (!this.ok(res)) return this.fail(res);
        showSuccess(res.data.added ? 'Added. They can stay or leave.' : 'Suggested to the admins.', 'Done');
        this.open(this.current.id, 'settings');
    },

    async decide(id, approve) {
        const res = await this.send('POST', `boards/${this.current.id}/suggestions/${id}/`, { approve });
        if (!this.ok(res)) return this.fail(res);
        this.open(this.current.id, 'settings');
    },

    async setRole(uid, role) {
        const res = await this.send('PATCH', `boards/${this.current.id}/members/${uid}/`, { role });
        if (!this.ok(res)) return this.fail(res);
        this.open(this.current.id, 'settings');
    },

    async remove(uid) {
        if (!confirm('Remove this member? Their contributions stay as "former member".')) return;
        const res = await this.send('DELETE', `boards/${this.current.id}/members/${uid}/`);
        if (!this.ok(res)) return this.fail(res);
        this.open(this.current.id, 'settings');
    },

    async transfer(uid) {
        if (!confirm('Make them the owner? You become an admin.')) return;
        const res = await this.send('POST', `boards/${this.current.id}/transfer/`, { user_id: uid });
        if (!this.ok(res)) return this.fail(res);
        this.open(this.current.id, 'settings');
    },

    async setAway(back) {
        const until = back ? null : document.getElementById('sq-away').value || null;
        const res = await this.send('POST', `boards/${this.current.id}/away/`, { until });
        if (!this.ok(res)) return this.fail(res);
        this.open(this.current.id, 'settings');
    },

    async mute(muted) {
        const res = await this.send('POST', `boards/${this.current.id}/mute/`, { muted });
        if (!this.ok(res)) this.fail(res);
    },

    async saveSettings() {
        const g = id => document.getElementById(id).value;
        const res = await this.send('PATCH', `boards/${this.current.id}/`, {
            name: g('sq-set-name'), emoji: g('sq-set-emoji'), timezone: g('sq-set-tz'),
            late_log_cutoff_hour: parseInt(g('sq-set-cutoff'), 10), streak_threshold_pct: g('sq-set-threshold') || null });
        if (!this.ok(res)) return this.fail(res);
        await this.refresh();
        this.open(this.current.id, 'settings');
    },

    async leave() {
        if (!confirm('Leave this squad? Your personal habits and history stay.')) return;
        const res = await this.send('POST', `boards/${this.current.id}/leave/`);
        if (!this.ok(res)) return this.fail(res);
        this.current = null;
        await this.refresh();
        switchPane('squads');
    },

    async archive(restore) {
        const res = await this.send('POST', `boards/${this.current.id}/archive/`, { restore });
        if (!this.ok(res)) return this.fail(res);
        await this.refresh();
        this.open(this.current.id, 'settings');
    },

    async deleteSquad() {
        const name = prompt(`Type the squad's name to delete it for everyone: ${this.current.name}`);
        if (name == null) return;
        const res = await this.send('DELETE', `boards/${this.current.id}/`, { confirm_name: name });
        if (!this.ok(res)) return this.fail(res);
        this.current = null;
        await this.refresh();
        switchPane('squads');
    },

    async blockUser(uid) {
        if (!confirm('Block this person? It ends your friendship and stops adds, invites and nudges between you.')) return;
        const res = await this.send('POST', 'block/', { user_id: uid });
        if (!this.ok(res)) return this.fail(res);
        showSuccess('Blocked.', 'Done');
    },

    async report(targetType, targetId) {
        const reason = prompt('What happened? This goes to the makeyourreps team.');
        if (!reason) return;
        const res = await this.send('POST', 'report/', { target_type: targetType, target_id: targetId, reason });
        if (!this.ok(res)) return this.fail(res);
        showSuccess('Thanks. We\'ll take a look.', 'Reported');
    },

    // ── notifications: web push + prefs ──
    async loadPrefs() {
        const [prefs, push] = await Promise.all([this.get('notification_prefs/'), this.get('push/')]);
        if (this.ok(prefs)) {
            const p = prefs.data;
            const set = (id, v) => { const el = document.getElementById(id); if (el) el.value = v || ''; };
            set('sq-quiet-start', p.quiet_start && p.quiet_start.slice(0, 5));
            set('sq-quiet-end', p.quiet_end && p.quiet_end.slice(0, 5));
            set('sq-daily-cap', p.daily_cap);
            if (this.tz() && p.timezone !== this.tz()) this.send('PUT', 'notification_prefs/', { timezone: this.tz() });
        }
        if (this.ok(push)) {
            this._vapid = push.data.vapid_public_key;
            this.syncPushUI();
        }
    },

    async savePrefs() {
        const g = id => document.getElementById(id).value;
        const res = await this.send('PUT', 'notification_prefs/', { quiet_start: g('sq-quiet-start') || null,
            quiet_end: g('sq-quiet-end') || null, daily_cap: parseInt(g('sq-daily-cap'), 10) || 6, timezone: this.tz() });
        if (!this.ok(res)) return this.fail(res);
        showSuccess('Saved', 'Notifications');
    },

    async pushSub() {
        if (!('serviceWorker' in navigator) || !('PushManager' in window)) return null;
        const reg = await navigator.serviceWorker.getRegistration('/board/');
        return reg ? reg.pushManager.getSubscription() : null;
    },

    async syncPushUI() {
        const btn = document.getElementById('sq-push-btn'), state = document.getElementById('sq-push-state');
        if (!btn) return;
        if (!this._vapid || !('PushManager' in window)) { btn.disabled = true; state.textContent = 'Push isn\'t available here; you get emails instead.'; return; }
        const sub = await this.pushSub();
        btn.textContent = sub ? 'Turn off push on this device' : 'Turn on push on this device';
        state.textContent = sub ? 'On' : 'Off: time-sensitive alerts come by email';
    },

    b64ToUint8(b64) {
        const pad = '='.repeat((4 - b64.length % 4) % 4);
        const raw = atob((b64 + pad).replace(/-/g, '+').replace(/_/g, '/'));
        return Uint8Array.from([...raw].map(c => c.charCodeAt(0)));
    },

    async togglePush() {
        const existing = await this.pushSub();
        if (existing) {
            await this.send('DELETE', 'push/', { endpoint: existing.endpoint });
            await existing.unsubscribe();
            return this.syncPushUI();
        }
        if ((await Notification.requestPermission()) !== 'granted') return showError('Notifications are blocked for this site in your browser settings.');
        const reg = await navigator.serviceWorker.getRegistration('/board/') || await navigator.serviceWorker.register('/sw.js', { scope: '/board/' });
        const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: this.b64ToUint8(this._vapid) });
        const json = sub.toJSON();
        const res = await this.send('POST', 'push/', { endpoint: json.endpoint, keys: json.keys });
        if (!this.ok(res)) this.fail(res);
        this.syncPushUI();
    },
};
