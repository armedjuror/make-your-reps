/**
 * pages.js — Habits, Routine, Interview prep and Progress. Each page fetches, keeps its
 * rows, and draws itself into its root. Dialogs stay with the modules that own them.
 * Identical in the web app and the extension.
 */

// ── Habits: who you are becoming ─────────────────────────────
const HabitsPage = {
    habits: [],
    heat: {},            // habit id → { done:Set, late:Set } for the 21 days on screen and the last week
    shift: 0,            // how many windows back
    sel: null,
    DAYS: 21,
    KINDS: ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'],

    today() { return Resilient.logicalToday(); },
    range() { const end = UI.addDays(this.today(), -this.shift * this.DAYS); return [UI.addDays(end, 1 - this.DAYS), end]; },
    find(id) { return this.habits.find(h => String(h.id) === String(id)); },
    wd(iso) { return (new Date(iso + 'T12:00:00').getDay() + 6) % 7; },
    due(h, iso) { return !(h.frequency || []).length || h.frequency.includes(this.wd(iso)); },
    dueToday() { return this.habits.filter(h => this.due(h, this.today())); },
    doneOn(h, iso) {
        const r = h.stats && h.stats.recent_logs && h.stats.recent_logs[iso];
        return !!(r && r.is_done) || !!(this.heat[h.id] && this.heat[h.id].done.has(iso));
    },

    async fetch() {
        const res = await apiClient.get('board/api/habits/', { silent: true });
        if (res.status === 'success') {
            this.habits = res.data; this.heat = {};
            if (typeof Greeting !== 'undefined') Greeting.schedule();   // its nudges name a habit
        }
        return res;
    },

    async load() {
        const [start, end] = this.range();
        const [res, heat] = await Promise.all([this.fetch(),
            apiClient.get(`board/api/habits/heatmap/?start=${start}&end=${end}`, { silent: true })]);
        if (res.status !== 'success') return showError(res.error);
        if (heat.status === 'success') {
            for (const [id, v] of Object.entries(heat.data)) this.heat[id] = { done: new Set(v.done), late: new Set(v.late), notes: v.notes || {}, part: new Set(v.partial || []) };
        }
        this.render();
        if (typeof Today !== 'undefined') Today.render();
    },

    render() {
        const root = document.getElementById('habits-root');
        if (!root) return;
        const today = this.today(), list = this.habits;
        const left = this.dueToday().filter(h => !this.doneOn(h, today));
        const lead = left[0] || list[0];
        if (!this.find(this.sel)) { this.sel = null; this.sheetOpen = false; }   // nothing is picked until the user taps a habit
        const [start, end] = this.range();
        const month = (d) => UI.date(d, { month: 'long' });
        const label = this.shift ? `${UI.date(start, { day: 'numeric', month: 'short' })} to ${UI.date(end, { day: 'numeric', month: 'short' })}` : `${month(start)} to today`;
        const tools = `${UI.btnIcon('habit-back', 'left', 'Earlier')}<b>${label}</b>${this.shift ? UI.btnIcon('habit-fwd', 'right', 'Later') : ''}<button type="button" class="btn-s" data-ui="new-habit" id="new-habit-btn">New habit</button>`;
        if (!list.length) {
            root.innerHTML = UI.head({ be: 'Who do you want', act: 'To become?', lede: 'Pick one small thing that person does. Two minutes is plenty' })
                + `<div><button type="button" class="btn-p" data-ui="new-habit">Add your first habit</button></div>`;
            return;
        }
        const s = lead.stats || {};
        const lede = left.length ? `${s.streak > 1 ? `${s.streak} days in a row say you already are. ` : ''}${left.length} left today` : 'Every rep done today';
        // The head sits inside the wide column, so the details card starts at the top of the page beside it
        const head = UI.head({ be: left.length ? `Be ${UI.esc(UI.who(lead.identity))}` : 'That is who', act: left.length ? UI.esc(lead.habit) : 'You are now', lede, tools });
        root.innerHTML = `<div class="cols habit-cols"><div class="wide">${head}<div id="habitTracker"><table class="ht"><thead><tr><th scope="col">I am becoming</th><th scope="col"><span class="wd">Last 21 days</span><span class="ph">Last 7</span></th><th scope="col">Streak</th></tr></thead>
                <tbody>${list.map(h => this.rowHtml(h, start, today)).join('')}</tbody></table></div></div>
            <section class="side card-u det ${this.sheetOpen ? 'open' : ''}" aria-label="Habit details" id="habit-detail"></section></div>`;
        this.renderDetail();
        this.syncLegacyHeat();
    },

    rowHtml(h, start, today) {
        const done = this.doneOn(h, today), due = this.due(h, today), prep = h.kind === 'prep';
        const created = HabitHeat.iso(new Date(h.created_at));
        const cells = Array.from({ length: this.DAYS }, (_, i) => {
            const d = UI.addDays(start, i), on = this.doneOn(h, d), late = this.heat[h.id] && this.heat[h.id].late.has(d);
            const part = !on && this.heat[h.id] && this.heat[h.id].part && this.heat[h.id].part.has(d);
            const cls = [on ? 'on' : part ? 'part' : !this.due(h, d) ? 'off' : '', late ? 'late' : '', d < created || d > today ? 'out' : '', d === today ? 'now' : ''].join(' ');
            return `<button type="button" class="${cls}" ${prep ? 'disabled' : `data-ui="habit-day" data-id="${h.id}" data-date="${d}"`} title="${UI.date(d, { weekday: 'short', day: 'numeric', month: 'short' })}${on ? ', done' : ''}" aria-label="${UI.date(d)}${on ? ', done' : ', not done'}"></button>`;
        }).join('');
        const when = [h.detail, h.frequency && h.frequency.length && h.frequency.length < 7 ? h.frequency.slice().sort().map(d => this.KINDS[d]).join(', ') : ''].filter(Boolean).join(', ');
        return `<tr><th scope="row"><div class="who"><button type="button" class="tick" data-ui="habit-tick" data-id="${h.id}" aria-pressed="${done}" ${prep ? 'disabled' : ''} aria-label="${UI.attr(`${done ? 'Change' : 'Mark done'}: ${h.habit}`)}"><span class="ring ${done ? 'on' : this.heat[h.id] && this.heat[h.id].part && this.heat[h.id].part.has(today) ? 'part' : ''}" ${due ? '' : 'style="opacity:.5"'}></span></button>
                <button type="button" class="name" data-ui="habit-open" data-id="${h.id}" aria-pressed="${String(h.id) === String(this.sel)}"><b>${UI.esc(UI.cap(UI.who(h.identity)) || h.habit)}</b><small>${UI.esc(h.habit)}<i style="font-style:normal">${when ? `, ${UI.esc(when)}` : ''}</i></small></button></div></th>
            <td><div class="cells">${cells}</div></td><td>${(h.stats && h.stats.streak) || 0}</td></tr>`;
    },

    renderDetail() {
        const box = document.getElementById('habit-detail'), h = this.find(this.sel);
        if (!box) return;
        box.hidden = !h;
        if (!h) return;
        const s = h.stats || {}, prep = h.kind === 'prep';
        const days = !(h.frequency || []).length || h.frequency.length === 7 ? 'Every day' : h.frequency.slice().sort().map(d => this.KINDS[d]).join(', ');
        box.innerHTML = `<button type="button" class="btn-i bare shut" data-ui="habit-shut" title="Close" aria-label="Close"><svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg></button>
            <div><h2>${UI.esc(UI.cap(UI.who(h.identity)) || h.habit)}</h2><p>I will ${UI.esc(h.habit.charAt(0).toLowerCase() + h.habit.slice(1))} ${UI.esc(h.detail || '')}, so I can become ${UI.esc(UI.who(h.identity))}</p></div>
            <dl class="facts"><dt>Days</dt><dd>${days}</dd><dt>Reminder</dt><dd>${h.notify_at ? UI.clock(h.notify_at) : 'None'}</dd>
                <dt>Light day</dt><dd>${UI.cap(h.on_light || 'required')}</dd><dt>Disrupted</dt><dd>${UI.cap(h.on_disrupted || 'excused')}</dd>
                <dt>Partner</dt><dd id="habit-partner-name">None yet</dd><dt>Best streak</dt><dd>${s.max_streak || 0} day${s.max_streak === 1 ? '' : 's'}</dd><dt>Reps so far</dt><dd>${UI.n(s.total_reps)}</dd>
                ${h.squad ? `<dt>Squad</dt><dd>${UI.esc(`${h.squad.emoji || ''} ${h.squad.name}`.trim())}</dd>` : ''}</dl>
            ${prep ? '<p class="mut">Logged by Software Prep Companion and your AI</p>' : ''}
            <div class="habit-month-bar"><div class="calendar-nav" style="display:flex"><button type="button" class="btn-i bare" id="habit-prev-month" aria-label="Previous month">${UI.icon('left')}</button></div><div class="dropdown"><button type="button" class="journal-month-btn" id="habit-month-btn" style="font-size:17px" data-bs-toggle="dropdown" data-bs-auto-close="outside" aria-expanded="false" aria-label="Choose a month"><span id="habit-month-title"></span>${UI.icon('down')}</button>
                    <div class="dropdown-menu month-picker" aria-labelledby="habit-month-btn"><div class="mp-head"><button type="button" class="mp-step" data-mp-year="-1" aria-label="Previous year">${UI.icon('left')}</button><span class="mp-year" id="habit-mp-year" aria-live="polite"></span>
                        <button type="button" class="mp-step" data-mp-year="1" aria-label="Next year">${UI.icon('right')}</button></div><div class="mp-grid" id="habit-mp-grid"></div></div></div>
                <div class="calendar-nav" style="display:flex"><button type="button" class="btn-i bare" id="habit-next-month" aria-label="Next month">${UI.icon('right')}</button></div><div class="calendar-nav" style="display:flex"><button type="button" class="btn-t" id="habit-this-month" hidden>This month</button></div></div>
            <div class="habit-heat" data-habit="${h.id}" data-name="${UI.attr(h.habit)}" data-created="${UI.attr(h.created_at)}" data-kind="${UI.attr(h.kind || '')}"></div>
            <div class="row-gap">${UI.btnIcon('habit-edit', 'edit', 'Edit, steps and reminders')}${UI.btnIcon('habit-partner', 'partner', 'Add a partner')}</div>
            <div class="row-gap" style="justify-content:space-between"><button type="button" class="btn-t" data-ui="habit-hallmark">Hallmark as formed</button>
                <button type="button" class="btn-i bare" style="color:var(--u-warn)" data-ui="habit-delete" title="Delete" aria-label="Delete this habit">${UI.icon('trash')}</button></div>`;
        const id = h.id;
        apiClient.get(`board/api/accountability_partners/?habit_id=${id}`, { silent: true }).then(res => {
            const el = document.getElementById('habit-partner-name');
            const on = res.status === 'success' ? res.data.filter(p => p.status !== 'inactive') : [];
            if (el && on.length && String(this.sel) === String(id)) el.textContent = on.map(p => p.partner_name + (p.status === 'request-sent' ? ' (asked)' : '')).join(', ');
        });
        HabitMonth.bind();
        HabitMonth.renderHead();
        HabitHeat.loadAll();
    },

    /** HabitHeat's log dialog asks which days are done; give it what this page knows. */
    syncLegacyHeat() {
        for (const [id, v] of Object.entries(this.heat)) HabitHeat.state[id] = { done: new Set(v.done), late: new Set(v.late), notes: v.notes || {}, part: new Set(v.part || []) };
        this.habits.forEach(h => {
            const st = HabitHeat.state[h.id] || (HabitHeat.state[h.id] = { done: new Set(), late: new Set(), notes: {} });
            for (const [d, r] of Object.entries((h.stats && h.stats.recent_logs) || {})) if (r.is_done) st.done.add(d);
        });
    },
    /** What the habit dialogs in habits.js work on. */
    use(h) { currentHabitData = { id: h.id, habit: h.habit, whenWhere: h.detail, identity: h.identity, notifyAt: h.notify_at ? String(h.notify_at).slice(0, 5) : '' }; },
    modal(id) { new bootstrap.Modal(document.getElementById(id)).show(); },
    edit() { const h = this.find(this.sel); showHabitSettings(String(h.id), h.habit, h.detail, h.identity, h.notify_at || null); },
};

UI.on({
    'habit-tick': (el) => StepsPop.has(el.dataset.id) ? StepsPop.open(el, el.dataset.id, HabitsPage.today()) : HabitHeat.logToday(el.dataset.id),
    'habit-day': (el) => StepsPop.has(el.dataset.id) ? StepsPop.open(el, el.dataset.id, el.dataset.date) : HabitHeat.openLog(el.dataset.id, el.dataset.date),
    'habit-open': (el) => {   // tapping the picked habit again puts the card away
        const again = String(HabitsPage.sel) === el.dataset.id && HabitsPage.sheetOpen;
        HabitsPage.sel = again ? null : el.dataset.id; HabitsPage.sheetOpen = !again; HabitsPage.render();
    },
    'habit-shut': () => { HabitsPage.sel = null; HabitsPage.sheetOpen = false; HabitsPage.render(); },
    'habit-back': () => { HabitsPage.shift++; HabitsPage.load(); },
    'habit-fwd': () => { HabitsPage.shift = Math.max(0, HabitsPage.shift - 1); HabitsPage.load(); },
    'habit-edit': () => HabitsPage.edit(),
    'habit-partner': () => { HabitsPage.edit(); togglePartnerSection(); },
    'habit-hallmark': () => { HabitsPage.use(HabitsPage.find(HabitsPage.sel)); HabitsPage.modal('hallmarkConfirmModal'); },
    'habit-delete': () => { HabitsPage.use(HabitsPage.find(HabitsPage.sel)); HabitsPage.modal('deleteConfirmModal'); },
});

// A habit with sub-tasks is logged by ticking them, in a small window over the button that was tapped
const StepsPop = {
    box: null,
    has(id) { const h = HabitsPage.find(id); return !!(h && h.step_count && h.kind !== 'prep'); },
    async open(anchor, id, date) {
        const h = HabitsPage.find(id);
        if (date > HabitsPage.today() || date < HabitHeat.iso(new Date(h.created_at))) return;
        this.close();
        const at = anchor.getBoundingClientRect();
        const box = this.box = document.createElement('div');
        box.className = 'steps-pop';
        box.setAttribute('role', 'dialog');
        box.setAttribute('aria-label', `Sub-tasks: ${h.habit}`);
        box.innerHTML = '<p class="mut">Loading&hellip;</p>';
        document.body.appendChild(box);
        this.place(at);
        const res = await apiClient.get(`board/api/habits/${id}/steps/?date=${date}`, { silent: true });
        if (this.box !== box) return;
        if (res.status !== 'success') { box.innerHTML = '<p class="mut">Couldn&rsquo;t load the sub-tasks</p>'; return; }
        const steps = res.data.steps.filter(s => s.visible && s.id);
        // logged as done without ticking anything: show it as all done, so that one untick doesn't lose the rest
        const whole = !!(HabitsPage.doneOn(h, date) && !steps.some(s => s.done));
        this.now = { id, date, unsaved: whole };
        box.innerHTML = `<div class="sp-head"><b>${UI.esc(h.habit)}</b><small>${UI.date(date, { weekday: 'short', day: 'numeric', month: 'short' })}</small></div>
            ${steps.map(s => `<label><input type="checkbox" data-step="${s.id}" ${s.done || whole ? 'checked' : ''}><span>${UI.esc(s.name)}${s.target ? ` <small>${UI.esc(s.target)}</small>` : ''}</span></label>`).join('') || '<p class="mut">No sub-tasks yet</p>'}
            ${steps.length ? '<button type="button" class="btn-s" data-save>Save</button>' : ''}`;
        this.place(at);
        box.addEventListener('change', (e) => this.save([e.target]));
        box.querySelector('[data-save]')?.addEventListener('click', () => this.close());   // already stored: this just puts the window away
    },
    // every tick is stored as it is made
    save(changed) {
        const box = this.box, { date, unsaved } = this.now;
        const boxes = unsaved ? [...box.querySelectorAll('input')] : changed;
        this.now.unsaved = false;
        this.dirty = true;
        const send = async () => {
            for (const cb of boxes) {
                const r = await apiClient.put(`board/api/habit_steps/${cb.dataset.step}/log/`, { done: cb.checked, date });
                if (r.status !== 'success') { cb.checked = !cb.checked; if (typeof showError === 'function') showError(r.error || 'Could not save.'); }
            }
        };
        this.pending = (this.pending || Promise.resolve()).then(send);
    },
    place(at) {
        const b = this.box, w = b.offsetWidth, h = b.offsetHeight;
        b.style.left = `${Math.max(8, Math.min(at.left, innerWidth - w - 8))}px`;
        b.style.top = `${at.bottom + h + 8 > innerHeight ? Math.max(8, at.top - h - 6) : at.bottom + 6}px`;
    },
    close() {
        if (!this.box) return;
        this.box.remove();
        this.box = null;
        if (!this.dirty) return;
        this.dirty = false;
        // read back only once every tick has reached the server
        (this.pending || Promise.resolve()).then(() => {
            if (typeof General !== 'undefined') General.loadProductivityScore();
            HabitsPage.load();
            if (typeof Resilient !== 'undefined') Resilient.refreshSoon();
        });
    },
};
document.addEventListener('pointerdown', (e) => { if (StepsPop.box && !StepsPop.box.contains(e.target)) StepsPop.close(); });
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') StepsPop.close(); });

// ── Routine: the shape of a day ──────────────────────────────
const RoutinePage = {
    type: null,
    mode: 'normal',
    entries: [],
    SHOWS: { normal: ['essential', 'anchor', 'flexible'], light: ['essential', 'anchor'], disrupted: ['essential'] },

    async load() {
        if (!this.type) this.type = (Resilient.day && Resilient.day.template) || 'workday';
        currentRoutineType = this.type;
        const res = await apiClient.get(`board/api/routine_entries/?type=${this.type}`, { silent: true });
        if (res.status === 'success') this.entries = res.data;
        this.render();
    },
    min(t) { const [h, m] = String(t).split(':').map(Number); return h * 60 + m; },
    /** Set length, or up to the next block when none is set (at most 3 hours). */
    length(e, i) {
        if (e.duration_min) return e.duration_min;
        const next = this.entries[i + 1];
        return next ? Math.min(180, this.min(next.time) - this.min(e.time)) : 30;
    },

    render() {
        const root = document.getElementById('routine-root');
        if (!root) return;
        const list = this.entries, show = this.SHOWS[this.mode];
        const on = list.filter(e => show.includes(e.tier));
        const hours = on.reduce((a, e) => a + this.length(e, list.indexOf(e)), 0) / 60;
        const tools = UI.seg('routine-type', 'Which routine', [['workday', 'Workday'], ['holiday', 'Holiday']], this.type)
            + UI.seg('routine-mode', 'Preview a day', [['normal', 'Normal'], ['light', 'Light'], ['disrupted', 'Disrupted']], this.mode);
        const head = UI.head({ act: `Your<br>${this.type}`, lede: list.length ? `On a ${UI.cap(this.mode)} day: ${on.length} block${on.length === 1 ? '' : 's'}, ${UI.n(Math.round(hours * 10) / 10)} hours` : 'Give the day a shape: when you wake, work, rest', tools });
        const first = Math.min(5 * 60, ...list.map(e => this.min(e.time))), from = Math.floor(first / 60) * 60;
        const to = Math.max(23 * 60, ...list.map((e, i) => Math.min(24 * 60, this.min(e.time) + this.length(e, i)))), span = to - from;
        const strip = list.length ? `<div aria-hidden="true"><div class="strip">${on.map(e => `<i class="${e.tier}" style="left:${(this.min(e.time) - from) / span * 100}%;width:${Math.min(this.length(e, list.indexOf(e)), to - this.min(e.time)) / span * 100}%"></i>`).join('')}</div>
            <div class="hours">${Array.from({ length: 7 }, (_, i) => `<span>${UI.clock(`${Math.floor((from + span * i / 6) / 60) % 24}:00`).replace(':00', '')}</span>`).join('')}</div></div>` : '';
        const tiers = [['essential', 'Essential'], ['anchor', 'Anchor'], ['flexible', 'Flexible']];
        const linked = list.filter(e => e.habit_name);
        root.innerHTML = head + strip + `<div class="cols"><div class="wide">${list.map((e, i) => `<div class="block ${show.includes(e.tier) ? '' : 'off'}"><time>${UI.clock(e.time)}</time>
                <span class="nm">${UI.esc(e.title)}${e.habit_name || e.fixed_time ? `<small>${[e.habit_name && `Ticks ${UI.esc(e.habit_name)}`, e.fixed_time && 'Fixed time'].filter(Boolean).join(' · ')}</small>` : ''}</span><span class="mn">${e.duration_min ? `${e.duration_min} min` : ''}</span>
                <button type="button" class="btn-t ph mut" data-ui="tier-next" data-id="${e.id}" aria-label="${UI.attr(`${e.title} is ${e.tier}. Change it`)}">${UI.cap(e.tier)}</button>
                ${UI.seg(`tier`, `How firm is ${e.title}`, tiers, e.tier, 'bare').replace(/data-ui="tier"/g, `data-ui="tier" data-id="${e.id}"`)}</div>`).join('')}
                <div class="row-gap" style="margin-top:12px"><button type="button" class="btn-s" data-ui="routine-add">Add a block</button>${list.length ? `<button type="button" class="btn-s" data-ui="routine-edit">Edit times and names</button>` : ''}</div></div>
            <section class="slim" style="display:flex;flex-direction:column;gap:14px"><h2 class="t" style="margin:0">What each one means</h2>
                <div><b style="color:var(--u-head)">Essential</b><br>Runs every day, even a Disrupted one. Never moves</div><div><b>Anchor</b><br>Runs on Normal and Light days. Moves when you run late</div>
                <div><b class="mut">Flexible</b><br>Normal days only. First to go</div>
                <div class="mut">A block can also tick a habit for you${linked.length ? `: ${linked.slice(0, 3).map(e => UI.esc(e.title)).join(', ')} ${linked.length === 1 ? 'is' : 'are'} linked` : '. Link one from the habit&rsquo;s settings'}</div></section></div>`;
    },

    async setTier(id, tier) {
        const e = this.entries.find(x => String(x.id) === String(id));
        if (!e || e.tier === tier) return;
        const was = e.tier;
        e.tier = tier;
        this.render();
        const res = await apiClient.put(`board/api/routine_entries/${id}/`, { tier }, { silent: true });
        if (res.status !== 'success') { e.tier = was; this.render(); return showError(res.error); }
        Resilient.refreshSoon();
    },
    async add() {
        if (!this.type) await this.load();
        await editRoutine();
        setTimeout(() => {
            const rows = document.querySelectorAll('#routineEntries .routine-entry-row');
            if (this.entries.length) RoutineEditor.addRow();
            const last = document.querySelector('#routineEntries .routine-entry-row:last-child');
            last?.scrollIntoView({ block: 'center' });
            last?.querySelector('.routine-time')?.focus();
        }, 350);
    },
};

UI.on({
    'routine-type': (el) => { RoutinePage.type = el.dataset.val; RoutinePage.load(); },
    'routine-mode': (el) => { RoutinePage.mode = el.dataset.val; RoutinePage.render(); },
    tier: (el) => RoutinePage.setTier(el.dataset.id, el.dataset.val),
    'tier-next': (el) => {
        const t = ['essential', 'anchor', 'flexible'], e = RoutinePage.entries.find(x => String(x.id) === el.dataset.id);
        RoutinePage.setTier(el.dataset.id, t[(t.indexOf(e.tier) + 1) % 3]);
    },
    'routine-add': () => RoutinePage.add(),
    'routine-edit': () => editRoutine(),
});

// ── Interview prep: read-only view of Software Prep Companion ─
const PrepPage = {
    async load() {
        const root = document.getElementById('prep-root');
        const [st, heat, today] = await Promise.all([apiClient.get('board/api/prep/', { silent: true }),
            apiClient.get('board/api/prep/heatmap/', { silent: true }), apiClient.get('board/api/prep/today/', { silent: true })]);
        if (st.status !== 'success') { root.innerHTML = UI.head({ act: 'Interview prep', lede: 'Could not load. Try again in a moment' }); return; }
        const s = st.data, live = (s.connections || []).filter(c => c.state === 'active');
        const t = today.status === 'success' ? today.data : {}, slots = t.slots || [], left = slots.filter(x => !x.done);
        // In the extension this opens the installed Prep Companion, like its bookmark does; otherwise the web page
        const app = ReadingList.items.find(i => i.virtual && i.extension_ids && i.extension_ids.length);
        const open = `<a class="btn-s" href="${Prep.base()}prep/app/" target="_blank" rel="noopener"${app ? ` data-ext-bookmark="${app.id}"` : ''}>Open Prep Companion</a>`;
        if (!live.length && !s.habit) {
            root.innerHTML = UI.head({ be: 'Be an engineer', act: 'Practise daily', lede: 'The free Software Prep Companion extension turns an interview plan into a daily habit here', tools: `<button type="button" class="btn-s" data-ui="prep-connect">How to connect it</button>` });
            return;
        }
        const who = s.habit && HabitsPage.find(s.habit.id);
        const days = heat.status === 'success' ? heat.data : null;
        const weak = t.weak_topics || [], sync = live[0] && live[0].last_sync_at;
        root.innerHTML = UI.head({ be: `Be ${UI.esc((who && UI.who(who.identity)) || 'an engineer')}`, act: slots.length ? (left.length ? `${left.length} to solve` : 'All solved') : 'Keep going',
            lede: slots.length ? (left.length ? 'Finish them and today counts' : 'Nothing left in today&rsquo;s plan') : UI.esc(t.note || 'No plan for today'), tools: open })
            + (days ? this.heatHtml(days) : '')
            + `<div class="cols"><section class="wide"><h2 class="t">Today&rsquo;s plan</h2>${slots.map(x => `<div class="item ${x.done ? 'done' : ''}"><span class="hit"><span class="ring ${x.done ? 'on' : ''}"></span><span>${x.url ? `<a href="${UI.attr(x.url)}" target="_blank" rel="noopener">${UI.esc(x.title || x.item_id)}</a>` : UI.esc(x.title || x.item_id)}</span></span>
                <span class="when">${UI.esc(UI.cap(String(x.kind || x.module || '').replace(/_/g, ' ')))}</span></div>`).join('') || '<div class="mut">Rest day, or the plan has not synced yet</div>'}</section>
            ${weak.length ? `<section class="slim"><h2 class="t">Weakest topics</h2>${weak.slice(0, 5).map(w => `<div class="tgt"><div><b>${UI.esc(w.topic)}</b><span>${w.struggles} of ${w.attempts} hard</span></div><span class="bar"><i style="width:${Math.round(100 * (1 - w.score))}%"></i></span></div>`).join('')}</section>` : ''}
            <section class="slim"><h2 class="t">Resume profile</h2><p class="lede" style="margin:0 0 10px;font-size:16px">${s.profile ? `Version ${s.profile.version}, used by your AI for resume rounds. The file itself is never stored` : 'None yet. Share a resume with your AI in chat and it is parsed here. The file is never stored'}</p>
                ${s.profile ? `<div class="row-gap">${UI.btnIcon('prep-connect', 'edit', 'Edit profile')}<a class="btn-i" href="${Prep.base()}board/api/prep/profile/?download=1" title="Export profile" aria-label="Export profile">${UI.icon('download')}</a></div>` : ''}
                <p class="mut" style="margin-top:14px">${live.length ? `Extension connected${sync ? `, synced ${Squads.ago(sync)}` : ''}` : 'Extension not connected'}</p></section></div>`;
    },
    heatHtml(data) {
        const total = {};
        for (const [d, v] of Object.entries(data.days || {})) total[d] = Object.values(v).reduce((a, b) => a + b, 0);
        const max = Math.max(1, ...Object.values(total)), sum = Object.values(total).reduce((a, b) => a + b, 0);
        let d = UI.addDays(data.from, -HabitsPage.wd(data.from)), html = '';
        for (; d <= data.to; d = UI.addDays(d, 1)) {
            const n = total[d] || 0;
            html += `<i class="${d < data.from ? 'out' : n ? `l${Math.max(1, Math.ceil(4 * n / max))}` : ''}" title="${UI.date(d, { day: 'numeric', month: 'short' })}${n ? `: ${UI.n(n)}` : ''}"></i>`;
        }
        return `<div><div class="heat26" role="img" aria-label="${UI.n(sum)} done in 26 weeks">${html}</div><div class="hours"><span>${UI.date(data.from, { month: 'long' })}</span><span style="visibility:visible">${UI.n(sum)} done in 26 weeks</span><span>Today</span></div></div>`;
    },
};
UI.on({ 'prep-connect': () => {
    switchPane('settings');
    Settings.openTab('sp-integrations');
    const body = document.getElementById('prep-body'), fold = body && body.closest('details');
    if (fold) { fold.open = true; setTimeout(() => fold.scrollIntoView({ block: 'center' }), 200); }
} });

// ── Progress ─────────────────────────────────────────────────
const ProgressPage = {
    days: 30,
    history: [],
    hallmarks: [],

    async load() {
        await Promise.all([Gamification.load(), this.loadHistory(), this.loadHallmarks()]);
        this.render();
        General.loadProductivityScore();
    },
    async loadHistory() {
        const res = await apiClient.get(`board/api/productivity_score_history/?days=${this.days}`, { silent: true });
        if (res.status === 'success') this.history = Gamification._history = res.data;
    },
    async loadHallmarks() {
        const res = await apiClient.get('board/api/habits/?status=completed', { silent: true });
        if (res.status === 'success') this.hallmarks = Gamification._hallmarks = res.data;
    },

    render() {
        const root = document.getElementById('progress-root'), d = Gamification.data;
        if (!root || !d) return;
        const togo = Math.max(0, d.xp_needed - d.xp_in_level), top = !d.xp_needed || togo === 0;
        const trophies = d.trophies || [], earned = trophies.reduce((a, t) => a + t.level, 0), all = trophies.reduce((a, t) => a + t.levels, 0);
        const next = Gamification.nextTrophy(d);
        root.innerHTML = UI.head({ flip: true, act: `Level ${d.level}`, be: top ? UI.esc(d.level_name) : `${UI.n(togo)} points to ${d.level + 1}`, back: 'you',
                lede: `${UI.esc(d.level_name)}. ${d.current_streak} day streak, best ${d.longest_streak}, and <button type="button" class="linkish" data-freeze>${d.freezes || 0} streak freeze${d.freezes === 1 ? '' : 's'}</button> saved for bad days${next ? `<br>Next trophy: ${UI.esc(next.next.title)}, ${next.next.have} of ${next.next.target}` : ''}`,
                tools: UI.seg('progress-days', 'How far back', [[30, '30 days'], [90, '90 days'], [365, 'A year']], this.days) })
            + this.lineHtml()
            + `<div class="cols"><section class="wide"><h2 class="t">Trophies: ${earned} of ${all} levels earned</h2><div class="badges">
                ${[...trophies].sort((x, y) => (y.level > 0) - (x.level > 0)).map(t => this.trophyHtml(t)).join('')}</div></section>
            <section class="side" style="display:flex;flex-direction:column;gap:24px"><div><h2 class="t">Today&rsquo;s score ${General.score ? `${General.score.total} of 10` : ''}</h2><div class="score-breakdown">${General.score ? General.scoreBreakdownHtml(General.score) : ''}</div></div>
                <div id="hallmarked-habits-list"><h2 class="t">Habits you&rsquo;ve formed</h2>${this.hallmarks.map(h => `<div style="margin-bottom:14px"><b>${UI.esc(UI.cap(h.habit))}</b><div class="mut">Becoming ${UI.esc(UI.who(h.identity))}. ${UI.n(h.stats.total_reps)} reps, best streak ${h.stats.max_streak}</div>
                    <div class="row-gap" style="justify-content:space-between"><button type="button" class="btn-t" data-share="hallmark" data-habit-id="${h.id}">Share</button>
                    <button type="button" class="btn-i bare" style="color:var(--u-warn)" data-ui="hallmark-delete" data-id="${h.id}" title="Delete" aria-label="${UI.attr(`Delete ${h.habit}`)}">${UI.icon('trash')}</button></div></div>`).join('') || '<div class="mut">When a habit runs on its own, hallmark it and it lands here</div>'}</div>
                <div class="row-gap"><button type="button" class="btn-s" data-share="streak">Share my streak</button><button type="button" class="btn-s" data-share="level">Share my level</button></div></section></div>`;
    },

    trophyHtml(t) {
        const n = t.next, won = t.level > 0;
        const level = t.levels > 1 ? `<em>Level ${t.level} of ${t.levels}</em>` : '';
        const when = t.unlocked_at ? `Earned ${new Date(t.unlocked_at).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })}` : '';
        const toward = n ? `<small>${won ? `Next, ${UI.esc(n.title)}: ` : ''}${UI.esc(n.description)}</small>${n.target > 1 ? `<span class="tbar"><i style="width:${Math.round(100 * n.have / n.target)}%"></i></span><small>${UI.n(n.have)} of ${UI.n(n.target)}</small>` : ''}` : '';
        return `<div class="badge-u ${won ? 'won' : ''}"><i class="${UI.attr(t.icon)}" aria-hidden="true"></i><div><b>${UI.esc(won ? t.title : n.title)}</b>${level}${when ? `<small>${when}</small>` : ''}${toward}</div>
            ${won ? `<button type="button" class="shr" data-share="achievement" data-key="${UI.attr(t.key)}" title="Share" aria-label="${UI.attr(`Share ${t.title}`)}">${UI.icon('share')}</button>` : ''}</div>`;
    },

    /** Daily score out of 10, as the line; the dotted one is the trend. Tap a day of 7 or more to share it. */
    lineHtml() {
        const h = this.history;
        if (h.length < 2) return '<div class="mut">Your daily score draws a line here once you have two days</div>';
        // A year of days is noise at this width: average by week
        const every = h.length > 120 ? 7 : 1;
        const pts = [];
        for (let i = h.length; i > 0; i -= every) { const part = h.slice(Math.max(0, i - every), i); pts.unshift({ date: part[part.length - 1].date, score: part.reduce((a, x) => a + x.score, 0) / part.length }); }
        const n = pts.length, mx = (n - 1) / 2, my = pts.reduce((a, p) => a + p.score, 0) / n;
        const k = pts.reduce((a, p, i) => a + (i - mx) * (p.score - my), 0) / pts.reduce((a, _, i) => a + (i - mx) ** 2, 0), clamp = (v) => Math.max(0, Math.min(10, v));
        const last = pts[n - 1];
        const draw = (W, B, rise, r, size, cls) => {
            const X = (i) => i / (n - 1) * (W - r - 4), Y = (v) => B - 14 - v / 10 * rise;
            return `<svg class="line ${cls}" viewBox="0 0 ${W} ${B + 30}" role="img" aria-label="Daily score, ${UI.attr(UI.date(pts[0].date))} to today. Average ${my.toFixed(1)} of 10">
                <line class="base" x1="0" y1="${B}" x2="${W}" y2="${B}"/><path class="avg" d="M0 ${Y(clamp(my - k * mx)).toFixed(1)} L${X(n - 1)} ${Y(clamp(my + k * mx)).toFixed(1)}"/>
                <path class="me" d="M${pts.map((p, i) => `${X(i).toFixed(1)} ${Y(p.score).toFixed(1)}`).join(' L')}"/>
                ${every === 1 ? pts.map((p, i) => p.score >= 7 ? `<rect class="hit" x="${(X(i) - W / n / 2).toFixed(1)}" y="20" width="${(W / n).toFixed(1)}" height="${B - 20}" data-ui="share-day" data-i="${i}"><title>${UI.date(p.date)}: ${p.score} of 10. Tap to share</title></rect>` : '').join('') : ''}
                <circle class="dot" cx="${X(n - 1)}" cy="${Y(last.score).toFixed(1)}" r="${r}"/><text class="n" x="${X(n - 1)}" y="${(Y(last.score) + r * .3).toFixed(1)}" text-anchor="middle" font-size="${r * .85}">${Math.round(last.score * 10) / 10}</text>
                <text x="0" y="${B + 24}" font-size="${size}">${UI.date(pts[0].date, { day: 'numeric', month: 'long' })}</text><text x="${W}" y="${B + 24}" font-size="${size}" text-anchor="end">Today</text></svg>`;
        };
        return draw(1100, 196, 160, 20, 15, '') + draw(350, 140, 104, 15, 14, 's');
    },
};
UI.on({
    'progress-days': async (el) => {
        ProgressPage.days = Number(el.dataset.val);
        ProgressPage.render();                     // the choice shows at once, the line dims until its data is in
        document.querySelectorAll('#progress-root svg.line').forEach(x => x.classList.add('loading'));
        await ProgressPage.loadHistory();
        ProgressPage.render();
    },
    'hallmark-delete': (el) => { currentHabitData = { id: el.dataset.id }; HabitsPage.modal('deleteConfirmModal'); },
    'share-day': (el) => Gamification.shareDay(ProgressPage.history[Number(el.dataset.i)]),
});
