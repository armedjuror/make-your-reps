/**
 * ui.js — the app's frame: sidebar, bottom bar, top row, the Add and Change today
 * sheets, the Plan and You pages (phone and tablet), and the small HTML helpers every
 * page uses. Identical in the web app and the extension: no inline handlers (MV3 CSP),
 * one delegated listener on data-ui.
 */
const UI = {
    // ── Icons (24px strokes) ─────────────────────────────────
    ICONS: {
        today: 'M4 11l8-7 8 7v9h-5v-6H9v6H4z', habits: 'M20 12a8 8 0 1 1-2.6-5.9M20 4v4h-4', todos: 'M4 12l5 5L20 6',
        routine: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 7v5l3 2', trackers: 'M5 20v-8M12 20V5M19 20v-5', journal: 'M6 4h12v16H6zM10 4v16',
        fitness: 'M3 12h18M6 7v10M18 7v10', prep: 'M9 7l-5 5 5 5M15 7l5 5-5 5',
        squads: 'M9 11a3.2 3.2 0 1 0 0-6.4A3.2 3.2 0 0 0 9 11zM3 20c0-3.5 2.6-6 6-6s6 2.5 6 6M16 11a2.7 2.7 0 1 0 0-5.4M17.5 14.4c2 .7 3.5 2.6 3.5 5.6',
        progress: 'M8 4h8v6a4 4 0 0 1-8 0zM12 14v4M8 20h8', bookmark: 'M7 4h10v16l-5-4-5 4z',
        settings: 'M12 15.2a3.2 3.2 0 1 0 0-6.4 3.2 3.2 0 0 0 0 6.4zM12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.2 2.2M16.2 16.2l2.2 2.2M18.4 5.6l-2.2 2.2M7.8 16.2l-2.2 2.2',
        plan: 'M5 6h14M5 12h14M5 18h9', you: 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4.5 21c0-4 3.2-7 7.5-7s7.5 3 7.5 7',
        plus: 'M12 5v14M5 12h14', water: 'M12 3s6 6.5 6 11a6 6 0 0 1-12 0c0-4.500 6-11 6-11z', meal: 'M7 3v6a2 2 0 0 0 4 0V3M9 11v10M17 21V3c-2.500 1.500-3.500 5-3.500 9H17',
        sleep: 'M20 14.500A8 8 0 1 1 9.500 4a6.500 6.500 0 0 0 10.500 10.500z', change: 'M4 7h9M17 7h3M4 17h3M11 17h9M15 9.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5zM9 19.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5z',
        fire: 'M12 3c1 4 6 6 6 11a6 6 0 0 1-12 0c0-3 2-4 2-7 2 1 3 2 3 4 1-2 2-4 1-8z', ice: 'M12 3v18M4.5 7.5l15 9M19.5 7.5l-15 9',
        star: 'M12 4l2.5 5.2 5.5.8-4 4 1 5.6-5-2.7-5 2.7 1-5.6-4-4 5.5-.8z', left: 'M15 6l-6 6 6 6', right: 'M9 6l6 6-6 6', down: 'M6 9l6 6 6-6',
        timer: 'M12 21a8 8 0 1 0 0-16 8 8 0 0 0 0 16zM12 9v4l3 2M10 2h4', skip: 'M5 5l9 7-9 7zM19 5v14', calendar: 'M5 6h14v14H5zM5 10h14M9 3v4M15 3v4',
        grid: 'M5 5h5v5H5zM14 5h5v5h-5zM5 14h5v5H5zM14 14h5v5h-5z', edit: 'M4 20l1-4L16 5l3 3L8 19zM14 7l3 3', trash: 'M5 7h14M9 7V4h6v3M7 7l1 13h8l1-13',
        partner: 'M10 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM3 20c0-3.6 3-6 7-6 1.5 0 2.9.3 4 1M18 14v6M15 17h6', list: 'M9 6h11M9 12h11M9 18h11M4 6h.01M4 12h.01M4 18h.01',
        pin: 'M9 4h6l-1 6 3 3H7l3-3zM12 13v7', download: 'M12 4v11M7 11l5 5 5-5M5 20h14', share: 'M12 15V4M8 8l4-4 4 4M5 13v7h14v-7', close: 'M6 6l12 12M18 6L6 18',
        rail: 'M4 5h16v14H4zM10 5v14M16 9l-3 3 3 3', lock: 'M6 11h12v9H6zM8.5 11V8a3.5 3.5 0 0 1 7 0v3',
    },
    icon(name) { return `<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="${this.ICONS[name] || ''}"/></svg>`; },

    // ── Pages ────────────────────────────────────────────────
    NAV: [
        [['home', 'Today', 'today'], ['habits', 'Habits', 'habits'], ['todos', 'Todos', 'todos'], ['routine', 'Routine', 'routine'],
         ['trackers', 'Trackers', 'trackers'], ['journals', 'Journal', 'journal']],
        [['fitness', 'Fitness', 'fitness'], ['prep', 'Interview prep', 'prep'], ['squads', 'Squads', 'squads']],
        [['achievements', 'Progress', 'progress'], ['reading-list', 'Bookmarks', 'bookmark'], ['settings', 'Settings', 'settings']],
    ],
    /** Which bottom tab a page sits under. */
    TAB_OF: { home: 'home', squads: 'squads', squad: 'squads', you: 'you', achievements: 'you', 'reading-list': 'you', settings: 'you' },
    counts: {},

    init() {
        this.renderRail();
        document.addEventListener('click', (e) => this.onClick(e));
        document.addEventListener('keydown', (e) => { if (e.key === 'Escape') this.closeSheet(); });
        document.addEventListener('gamification', () => setTimeout(() => this.refreshCounts(), 400));
        this.syncNav('home');
    },

    /** The mark: an M whose middle is a tick. Its colours come from the theme (ui.css). */
    LOGO: { legs: 'M18 85V67M82 85V60', tick: 'M18 38L44 65L83 17' },
    logo() {
        return `<svg class="logo" viewBox="0 0 100 100" aria-hidden="true"><path class="legs" d="${this.LOGO.legs}"/><path class="tick" d="${this.LOGO.tick}"/></svg>`;
    },

    renderRail() {
        const rail = document.getElementById('rail');
        if (!rail) return;
        const link = ([pane, label, icon]) => `<a class="nav" href="${pane === 'home' ? '#home' : '#' + pane}" data-go="${pane}" title="${label}"${pane === 'squads' ? ' data-squads-entry' : ''}>
            ${this.icon(icon)}<span class="lb">${label}</span><span class="ct" data-count="${pane}"></span></a>`;
        rail.innerHTML = `<div class="rail-head"><a class="rail-brand" href="#home" data-go="home" aria-label="Make Your Reps, Today">${this.logo()}<span class="rail-name">Make Your <b>Reps</b></span></a>
                <button type="button" class="rail-toggle" data-ui="rail"></button></div>
            ${this.NAV.map(g => `<div class="rail-group">${g.map(link).join('')}</div>`).join('')}`;
        this.syncRail();
    },

    // Expanded unless the user chose the slim one; the choice stays until they change it.
    RAIL_KEY: 'mr_rail',
    isSlim() { return document.documentElement.getAttribute('data-rail') === 'slim'; },
    toggleRail() {
        const slim = !this.isSlim();
        document.documentElement.setAttribute('data-rail', slim ? 'slim' : 'open');
        try { localStorage.setItem(this.RAIL_KEY, slim ? 'slim' : 'open'); } catch (e) { /* storage unavailable */ }
        this.syncRail();
        setTimeout(() => window.dispatchEvent(new Event('resize')), 200);   // charts refit
    },
    syncRail() {
        const b = document.querySelector('[data-ui="rail"]');
        if (!b) return;
        const label = this.isSlim() ? 'Expand the sidebar' : 'Collapse the sidebar';
        b.innerHTML = this.icon('rail');
        b.title = label;
        b.setAttribute('aria-label', label);
        b.setAttribute('aria-expanded', String(!this.isSlim()));
    },

    /** Called by switchPane: marks the page in the sidebar and the bottom bar. */
    syncNav(pane) {
        document.body.setAttribute('data-pane', pane);
        const at = pane === 'squad' ? 'squads' : pane;
        document.querySelectorAll('.rail .nav').forEach(a => this._current(a, a.dataset.go === at));
        const tab = this.TAB_OF[pane] || 'plan';
        document.querySelectorAll('.tabs a').forEach(a => this._current(a, a.dataset.go === tab));
    },
    _current(a, on) { if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current'); },

    count(pane, text, hot = false) {
        this.counts[pane] = text;
        document.querySelectorAll(`[data-count="${pane}"]`).forEach(el => { el.textContent = text || ''; el.classList.toggle('hot', hot); });
    },

    /** Numbers in the sidebar and on Plan. Habits and todos are also what Today needs for "who you are". */
    async refreshCounts() {
        await Promise.all([HabitsPage.fetch(), TodosPane.fetch()]);
        const h = HabitsPage.dueToday();
        this.count('habits', h.length ? `${h.filter(x => HabitsPage.doneOn(x, HabitsPage.today())).length} of ${h.length}` : '');
        const open = TodosPane.todos.filter(t => !t.is_done && !TodosPane.isStale(t));
        this.count('todos', open.length ? String(open.length) : '', open.some(t => TodosPane.isLate(t)));
        if (document.body.dataset.pane === 'plan') this.renderPlan();
        if (document.body.dataset.pane === 'you') this.renderYou();
        if (typeof Today !== 'undefined') Today.render();
    },

    // ── HTML helpers ─────────────────────────────────────────
    esc(s) { const d = document.createElement('div'); d.textContent = s == null ? '' : String(s); return d.innerHTML; },
    /** esc() for attribute values: quotes too. */
    attr(s) { return this.esc(s).replace(/"/g, '&quot;'); },
    cap(s) { s = String(s || ''); return s.charAt(0).toUpperCase() + s.slice(1); },
    n(x) { return Number(x || 0).toLocaleString(undefined, { maximumFractionDigits: 2 }); },

    /** "so that I can become a reader" → "a reader"; people type it many ways. */
    who(identity) {
        return String(identity || '').trim().replace(/^(so (that )?)?(i (can|will|want to) )?(be|become|becoming)\s+/i, '').replace(/[.!]+$/, '').trim();
    },

    /** Page title: an accent line, a plain line, one sentence, and the page's controls on the right. */
    head({ be = '', act = '', lede = '', tools = '', flip = false, back = 'plan' }) {
        const a = be ? `<span class="be">${be}</span>` : '', b = act || '';
        const lines = (flip ? [b, a] : [a, b]).filter(Boolean).join('<br>');
        const backTo = { plan: 'Plan', you: 'You' }[back];
        return `${backTo ? `<a class="back" href="#${back}" data-go="${back}">&lsaquo;&nbsp; ${backTo}</a>` : ''}
            <div class="hd"><div><h1 class="h">${lines}</h1>${lede ? `<div class="lede">${lede}</div>` : ''}</div>${tools ? `<div class="row-gap">${tools}</div>` : ''}</div>`;
    },

    /** A switch. opts: [[value, label], ...]; clicks arrive as data-ui=act data-val=value. */
    seg(act, label, opts, cur, extra = '') {
        return `<div class="seg ${extra}" role="group" aria-label="${this.attr(label)}">${opts.map(([v, l]) =>
            `<button type="button" data-ui="${act}" data-val="${this.attr(v)}" aria-pressed="${String(v) === String(cur)}">${l}</button>`).join('')}</div>`;
    },
    btnIcon(act, icon, label, extra = '') {
        return `<button type="button" class="btn-i" data-ui="${act}" title="${this.attr(label)}" aria-label="${this.attr(label)}" ${extra}>${this.icon(icon)}</button>`;
    },

    time(d) {
        const t = d instanceof Date ? d : new Date(d);
        return (document.body.getAttribute('data-clock') || '12h') === '24h'
            ? t.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
            : t.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', hour12: true }).toLowerCase();
    },
    /** "17:30[:00]" → the user's clock. */
    clock(hhmm) {
        if (!hhmm) return '';
        const [h, m] = String(hhmm).split(':').map(Number);
        return this.time(new Date(2000, 0, 1, h, m));
    },
    date(iso, opts = { weekday: 'long', day: 'numeric', month: 'long' }) { return new Date(iso + 'T12:00:00').toLocaleDateString('en-GB', opts).replace(',', ''); },
    addDays(iso, n) { const d = new Date(iso + 'T12:00:00'); d.setDate(d.getDate() + n); return getDate(d); },

    // ── Clicks ───────────────────────────────────────────────
    handlers: {},
    on(map) { Object.assign(this.handlers, map); },

    onClick(e) {
        const go = e.target.closest('[data-go]');
        if (go && !e.ctrlKey && !e.metaKey && !e.shiftKey) {
            e.preventDefault();
            this.closeSheet();
            if (go.dataset.go === 'squads' && Squads.enter()) return;
            return switchPane(go.dataset.go);
        }
        if (e.target.classList?.contains('sheet')) return this.closeSheet();
        const el = e.target.closest('[data-ui]');
        if (!el) return;
        const fn = this.handlers[el.dataset.ui];
        if (fn) fn(el, e);
    },

    // ── Sheets ───────────────────────────────────────────────
    sheet(title, html) {
        this.closeSheet();
        this._focusBack = document.activeElement;
        const el = document.createElement('div');
        el.className = 'sheet';
        el.innerHTML = `<div role="dialog" aria-modal="true" aria-label="${this.attr(title)}"><header><h2>${this.esc(title)}</h2>
            <button type="button" class="btn-t" data-ui="close-sheet">Close</button></header>${html}</div>`;
        document.body.appendChild(el);
        el.querySelector('.opt, button')?.focus();
    },
    closeSheet() {
        const el = document.querySelector('.sheet');
        if (!el) return;
        el.remove();
        this._focusBack?.focus?.();
    },
    opt(act, title, hint = '', attrs = '') {
        return `<button type="button" class="opt" data-ui="sheet-do" data-do="${act}" ${attrs}><b>${title}</b>${hint ? `<small>${hint}</small>` : ''}</button>`;
    },

    openAdd() {
        this.sheet('Add', `<div class="opts">
            ${this.opt('todo', 'Todo', 'Something to do once')}${this.opt('habit', 'Habit', 'Something you repeat')}
            ${this.opt('block', 'Routine block', 'A set time in your day')}${this.opt('tracker', 'Log a tracker', 'Water, sleep, coffee')}
            ${this.opt('journal', 'Journal entry', 'Write about today')}${this.opt('workout', 'Workout', 'Start or log one')}
            ${this.opt('focus', 'Focus session', 'A timer and nothing else')}${this.opt('bookmark', 'Bookmark', 'Save a link')}
            ${this.opt('slip', 'I slipped', 'Private, and it starts a reset')}</div>`);
    },
    openChange() {
        const d = Resilient.day;
        const other = d && d.template === 'holiday' ? 'workday' : 'holiday';
        const late = d && (d.shifts || []).reduce((a, s) => a + (s.minutes || 0), 0);
        this.sheet('Change today', `<b>I&rsquo;m running late</b><div class="opts three">${[15, 30, 60].map(m => this.opt('late', `${m} min`, '', `data-val="${m}"`)).join('')}</div>
            ${late ? this.opt('late-undo', `Undo running ${late} min late`) : ''}
            ${d ? this.opt('template', `Use my ${other} routine`, '', `data-val="${other}"`) : ''}
            ${this.opt('travel', 'Take days off', 'Travel, a night shift, feeling unwell. Your streak stays safe')}
            ${this.opt('slip', 'I slipped', 'Private, and it starts a reset')}`);
    },
    sheetDo(el) {
        const act = el.dataset.do, val = el.dataset.val;
        this.closeSheet();
        switch (act) {
            case 'todo': return Todo.showTodoModal();
            case 'habit': return Habits.showHabitModal();
            case 'block': return RoutinePage.add();
            case 'tracker': return this.pickTracker();
            case 'journal': switchPane('journals'); return setTimeout(() => document.getElementById('journal-editor')?.focus(), 200);
            case 'workout': return switchPane('fitness');
            case 'focus': return FocusPlayer.startFocus({});
            case 'bookmark': return ReadingList.showAddModal();
            case 'slip': return Resilient.slipDialog();
            case 'travel': return Resilient.travelDialog();
            case 'template': return Resilient.setDayPlan({ template: val });
            case 'late': case 'late-undo': return Resilient.late(act === 'late' ? Number(val) : null);
        }
    },
    pickTracker() {
        const list = Resilient.metrics.filter(m => m.system_key !== 'slip');
        if (!list.length) return Trackers.editor(null);
        this.sheet('Log a tracker', `<div class="opts">${list.map(m => `<button type="button" class="opt" data-rs="metric-open" data-metric="${m.id}" data-ui="close-sheet"><b>${this.esc(m.name)}</b>
            <small>${this.n(m.today)}${m.today_target != null ? ` of ${m.direction === 'at_most' ? 'max ' : ''}${this.n(m.today_target)}` : ''} ${this.esc(m.unit || '')}</small></button>`).join('')}</div>`);
    },

    // ── Top row stats ────────────────────────────────────────
    renderStats(g) {
        const el = document.getElementById('stats');
        if (!el || !g) return;
        el.innerHTML = `<a class="fire" href="#achievements" data-go="achievements" title="Day streak. Open Progress">${this.icon('fire')}<span class="sr">Day streak </span>${this.n(g.current_streak)}</a>
            <button type="button" class="ice wd" data-freeze title="Streak freezes. How to earn them">${this.icon('ice')}<span class="sr">Streak freezes </span>${this.n(g.freezes)}</button>
            <a class="star wd" href="#achievements" data-go="achievements" title="Points, ${this.attr(g.level_name || '')}">${this.icon('star')}<span class="sr">Points </span>${this.n(g.total_points)}</a>`;
    },

    // ── Plan and You (phone and tablet) ──────────────────────
    go(pane, title, hint, value, cls = '') {
        return `<a class="go" href="#${pane}" data-go="${pane}"><span><b>${title}</b>${hint ? `<small>${hint}</small>` : ''}</span><span class="${cls}">${value || ''}</span></a>`;
    },
    renderPlan() {
        const root = document.getElementById('plan-root');
        if (!root) return;
        const due = HabitsPage.dueToday(), today = HabitsPage.today();
        const left = due.filter(h => !HabitsPage.doneOn(h, today));
        const people = new Set(HabitsPage.habits.map(h => this.who(h.identity).toLowerCase())).size;
        const words = ['No one', 'One person', 'Two people', 'Three people', 'Four people', 'Five people', 'Six people', 'Seven people', 'Eight people', 'Nine people'];
        const waiting = left.slice(0, 2).map(h => this.who(h.identity)).filter(Boolean);
        const open = TodosPane.todos.filter(t => !t.is_done && !TodosPane.isStale(t)), late = open.filter(t => TodosPane.isLate(t));
        const m = Resilient.metrics.filter(x => x.system_key !== 'slip');
        root.innerHTML = `${this.head({ be: words[people] || `${people} people`, act: 'In progress', back: '' })}<div>
            ${this.go('habits', 'Habits', waiting.length ? this.esc(this.cap(waiting.join(' and '))) + (waiting.length > 1 ? ' are waiting' : ' is waiting') : due.length ? 'All done today' : 'None due today', due.length ? `${due.length - left.length} of ${due.length}` : '', 'good')}
            ${this.go('todos', 'Todos', late.length ? `${this.esc(late[0].task_name)}${late.length > 1 ? ` and ${late.length - 1} more` : ''} late` : open.length ? this.esc(open[0].task_name) : 'Nothing open', `${open.length} open`, late.length ? 'hot' : '')}
            ${this.go('routine', 'Routine', 'Workday and holiday', RoutinePage.entries.length ? `${RoutinePage.entries.length} blocks` : '')}
            ${this.go('trackers', 'Trackers', this.esc(m.slice(0, 4).map(x => x.name).join(', ')) || 'Water, sleep, coffee', m.length ? String(m.length) : '')}
            ${this.go('journals', 'Journal', 'Two lines is enough', '')}
            ${this.go('fitness', 'Fitness', 'Workouts and targets', this.counts.fitness)}
            ${this.go('prep', 'Interview prep', 'Your plan from Prep Companion', '')}</div>`;
    },
    renderYou() {
        const root = document.getElementById('you-root');
        if (!root) return;
        const g = Gamification.data || {};
        const s = g.current_streak || 0;
        root.innerHTML = `${this.head({ act: `${s} day${s === 1 ? '' : 's'}`, be: 'Of showing up', flip: true, back: '' })}
            <div>${this.selvesHtml()}</div><div>
            ${this.go('achievements', 'Progress', g.xp_needed ? `${this.n(Math.max(0, g.xp_needed - g.xp_in_level))} points to the next level` : '', g.level ? `Level ${g.level}` : '')}
            ${this.go('reading-list', 'Bookmarks', 'Pinned links and things to read', '')}
            ${this.go('settings', 'Settings', 'Themes, focus, alerts, privacy, help', '')}</div>`;
    },

    /** "This week you were": each identity and the days it got a rep, best week first. */
    selvesHtml(max = 5) {
        const today = HabitsPage.today();
        const days = Array.from({ length: 7 }, (_, i) => this.addDays(today, i - 6));
        const by = new Map();
        HabitsPage.habits.forEach(h => {
            const who = this.who(h.identity);
            if (!who) return;
            const k = who.toLowerCase();
            const row = by.get(k) || { who, on: new Set() };
            days.forEach(d => { if (HabitsPage.doneOn(h, d)) row.on.add(d); });
            by.set(k, row);
        });
        const rows = [...by.values()].sort((a, b) => b.on.size - a.on.size).slice(0, max);
        if (!rows.length) return `<h2 class="t">Who do you want to become?</h2><button type="button" class="btn-t" data-ui="new-habit">Add your first habit</button>`;
        return `<h2 class="t">This week you were</h2>${rows.map(r => `<div class="self"><span>${this.esc(this.cap(r.who))}</span>
            <span class="week7" aria-hidden="true">${days.map(d => `<i class="${r.on.has(d) ? 'on' : ''}"></i>`).join('')}</span><span>${r.on.size} of 7</span></div>`).join('')}`;
    },
};

UI.on({
    rail: () => UI.toggleRail(),
    add: () => UI.openAdd(),
    change: () => UI.openChange(),
    'close-sheet': () => UI.closeSheet(),
    'sheet-do': (el) => UI.sheetDo(el),
    'new-habit': () => Habits.showHabitModal(),
});
