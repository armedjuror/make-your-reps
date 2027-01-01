/**
 * habit_heat.js — the heatmap in a habit's details and the "log a day" dialog.
 *
 * Every habit tile shows the same fixed-size heatmap for the chosen range (week / month / year).
 * Logging goes through one dialog: pick a date, confirm, and say why if it is not today, so the
 * board stays honest and nudges a rep every day. Prep habits are logged by Software Prep
 * Companion, so their tile has no log button and shades squares by quantity instead.
 */
const HabitHeat = {
    ranges: { week: 'Week', month: 'Month', year: 'Last 12 months' },
    state: {},          // habit id → {done:Set, late:Set, notes:{}}
    quantities: null,   // prep habit: date → total reps (from Prep)
    names: {},          // habit id → name
    weekBack: 0,        // how many weeks / years before the current one the grid shows
    yearBack: 0,

    get range() {
        try { return localStorage.getItem('habit-range') || 'month'; } catch (e) { return 'month'; }
    },
    set range(v) {
        try { localStorage.setItem('habit-range', v); } catch (e) { /* private mode */ }
    },

    iso(d) {
        return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    },
    day(s) { return new Date(s + 'T12:00:00'); },
    addDays(d, n) { const x = new Date(d); x.setDate(x.getDate() + n); return x; },
    monday(d) { return this.addDays(d, -((d.getDay() + 6) % 7)); },

    /** [start, end] of the dates the grid shows. */
    span() {
        const today = new Date(); today.setHours(12, 0, 0, 0);
        if (this.range === 'week') {
            const mon = this.addDays(this.monday(today), -7 * this.weekBack);
            return [mon, this.addDays(mon, 6)];
        }
        if (this.range === 'year') {
            if (!this.yearBack) return [this.monday(this.addDays(today, -52 * 7)), this.addDays(this.monday(today), 6)];
            const y = today.getFullYear() - this.yearBack;
            return [this.monday(new Date(y, 0, 1, 12)), new Date(y, 11, 31, 12)];
        }
        const [y, m] = typeof HabitMonth !== 'undefined' ? HabitMonth.current() : [today.getFullYear(), today.getMonth()];
        return [new Date(y, m, 1, 12), new Date(y, m + 1, 0, 12)];
    },

    css() {
        if (document.getElementById('hh-css')) return;
        const st = document.createElement('style');
        st.id = 'hh-css';
        st.textContent = `
.habit-heat{height:132px;display:flex;align-items:center;min-width:0;overflow:hidden}
.hh-grid{display:grid;gap:4px;margin:0 auto 0 0;width:100%;min-width:0}
.hh-grid.week{grid-template-columns:repeat(7,minmax(0,1fr));gap:8px;max-width:420px}
.hh-grid.month{grid-template-columns:repeat(7,minmax(0,1fr));max-width:260px}
.hh-grid.year{grid-auto-flow:column;grid-template-rows:repeat(7,var(--hh,12px));grid-auto-columns:var(--hh,12px);gap:3px;width:auto}
.hh-cell{display:flex;align-items:center;justify-content:center;border-radius:4px;font-size:10px;line-height:1;
  color:var(--ink-gray);background:var(--grid-dots);cursor:pointer;font-style:normal;position:relative;
  transition:transform .15s,background .2s}
.hh-grid.week .hh-cell{height:44px;font-size:12px;flex-direction:column;gap:3px;border-radius:8px}
.hh-grid.month .hh-cell{height:18px}
.hh-grid.year .hh-cell{width:var(--hh,12px);height:var(--hh,12px);border-radius:2px}
.hh-cell small{font-size:9px;opacity:.7}
.hh-cell:hover{transform:scale(1.12)}
.hh-cell.pre,.hh-cell.future{opacity:.35;cursor:default}
.hh-cell.pre:hover,.hh-cell.future:hover{transform:none}
.hh-cell.today{outline:2px solid var(--ink-brown);outline-offset:1px}
.hh-cell.done{background:var(--ink-brown);color:var(--paper-bg)}
.hh-cell.done.late{box-shadow:inset 0 0 0 2px rgba(255,255,255,.45)}
.hh-cell.l1{background:rgba(var(--accent-rgb,186,130,56),.35)}.hh-cell.l2{background:rgba(var(--accent-rgb,186,130,56),.6)}
.hh-cell.l3{background:rgba(var(--accent-rgb,186,130,56),.85)}.hh-cell.l4{background:var(--gold,#d4af37)}
.habit-actions .hh-log{font-weight:600}
.habit-range{display:inline-flex;gap:4px;margin-left:10px}
.habit-range .btn.active{background:var(--ink-brown);color:var(--paper-bg)}
.habit-month-bar.range-other .dropdown,.habit-month-bar.range-other .calendar-nav{display:none}
.habit-range-title{font-weight:600;color:var(--ink-brown)}
@media (max-width:768px){.habit-heat{height:auto;min-height:120px}}`;
        document.head.appendChild(st);
    },

    // ── Header: range switch ─────────────────────────────
    bindHeader() {
        const bar = document.querySelector('.habit-month-bar');
        if (!bar) return;
        this.css();
        if (!bar.querySelector('.habit-range')) {
            const box = document.createElement('div');
            box.className = 'habit-range';
            box.setAttribute('role', 'group');
            box.setAttribute('aria-label', 'Heatmap range');
            for (const [k, label] of Object.entries({ week: 'Week', month: 'Month', year: 'Year' })) {
                const b = document.createElement('button');
                b.type = 'button';
                b.className = 'btn btn-paper btn-sm';
                b.dataset.range = k;
                b.textContent = label;
                b.addEventListener('click', () => { this.range = k; this.weekBack = this.yearBack = 0; this.syncHeader(); this.loadAll(); });
                box.appendChild(b);
            }
            // week and year have their own ‹ › ; the month uses the month picker beside it
            const nav = document.createElement('div');
            nav.className = 'hh-nav';
            nav.innerHTML = `<button type="button" class="btn-i bare" data-step="1" aria-label="Earlier">${UI.icon('left')}</button><b class="habit-range-title" aria-live="polite"></b><button type="button" class="btn-i bare" data-step="-1" aria-label="Later">${UI.icon('right')}</button>`;
            nav.addEventListener('click', (e) => {
                const b = e.target.closest('[data-step]');
                if (!b) return;
                const k = this.range === 'week' ? 'weekBack' : 'yearBack';
                this[k] = Math.max(0, this[k] + Number(b.dataset.step));
                this.syncHeader();
                this.loadAll();
            });
            bar.prepend(box);
            bar.appendChild(nav);
        }
        this.syncHeader();
    },
    syncHeader() {
        const bar = document.querySelector('.habit-month-bar');
        if (!bar) return;
        bar.classList.toggle('range-other', this.range !== 'month');
        bar.querySelectorAll('.habit-range .btn').forEach((b) => {
            const on = b.dataset.range === this.range;
            b.classList.toggle('active', on);
            b.setAttribute('aria-pressed', on);
        });
        const nav = bar.querySelector('.hh-nav');
        nav.hidden = this.range === 'month';
        if (nav.hidden) return;
        const back = this.range === 'week' ? this.weekBack : this.yearBack;
        const [from, to] = this.span();
        const short = (d) => d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
        nav.querySelector('b').textContent = this.range === 'week' ? `${short(from)} – ${short(to)}`
            : back ? String(to.getFullYear()) : this.ranges.year;
        nav.querySelector('[data-step="-1"]').disabled = !back;
    },

    // ── Grid ─────────────────────────────────────────────
    async loadAll() {
        this.bindHeader();
        const boxes = [...document.querySelectorAll('.habit-heat[data-habit]')];
        if (!boxes.length) return;
        const [start, end] = this.span();
        const res = await apiClient.get(`board/api/habits/heatmap/?start=${this.iso(start)}&end=${this.iso(end)}`, { silent: true });
        const data = res.status === 'success' ? res.data : {};
        for (const [id, v] of Object.entries(data)) {
            // Keep the days outside this range: the habit table marks those
            const old = this.state[id] || { done: new Set(), late: new Set(), notes: {} };
            const outside = (set) => [...set].filter(d => d < this.iso(start) || d > this.iso(end));
            this.state[id] = { done: new Set([...outside(old.done), ...v.done]), late: new Set([...outside(old.late), ...v.late]), part: new Set([...outside(old.part || new Set()), ...(v.partial || [])]), notes: { ...old.notes, ...(v.notes || {}) } };
        }
        if (boxes.some((b) => b.dataset.kind === 'prep') && this.quantities === null) {
            const q = await apiClient.get('board/api/prep/heatmap/', { silent: true });
            this.quantities = {};
            if (q.status === 'success') {
                for (const [d, v] of Object.entries(q.data.days || {})) this.quantities[d] = Object.values(v).reduce((a, b) => a + b, 0);
            }
        }
        for (const box of boxes) this.draw(box, start, end);
    },

    draw(box, start, end) {
        const id = box.dataset.habit;
        const st = this.state[id] || { done: new Set(), late: new Set(), notes: {} };
        const created = box.dataset.created ? this.iso(new Date(box.dataset.created)) : '';
        const today = Resilient.logicalToday();
        const prep = box.dataset.kind === 'prep';
        const max = prep ? Math.max(1, ...Object.values(this.quantities || {})) : 0;
        const range = this.range;
        const grid = document.createElement('div');
        grid.className = `hh-grid ${range}`;
        let from = start;
        if (range === 'month') from = this.addDays(start, -((start.getDay() + 6) % 7));   // pad to Monday
        for (let d = new Date(from); d <= end; d = this.addDays(d, 1)) {
            const key = this.iso(d);
            const c = document.createElement('i');
            c.className = 'hh-cell';
            c.dataset.date = key;
            const out = key < this.iso(start) && range === 'month';
            if (out) { c.style.visibility = 'hidden'; grid.appendChild(c); continue; }
            const done = st.done.has(key);
            if (done) c.classList.add('done');
            else if (st.part && st.part.has(key)) c.classList.add('part');
            if (done && st.late.has(key)) c.classList.add('late');
            if (key === today) c.classList.add('today');
            if (key > today) c.classList.add('future');
            else if (created && key < created) c.classList.add('pre');
            if (prep && this.quantities && this.quantities[key]) {
                const n = this.quantities[key];
                c.classList.add(n >= max * 0.75 ? 'l4' : n >= max * 0.5 ? 'l3' : n >= max * 0.25 ? 'l2' : 'l1');
            }
            if (range === 'week') c.innerHTML = `<small>${d.toLocaleDateString('en-US', { weekday: 'short' })}</small>${d.getDate()}`;
            else if (range === 'month') c.textContent = d.getDate();
            const note = st.notes[key] ? ` — ${st.notes[key]}` : '';
            const qty = prep && this.quantities && this.quantities[key] ? `, ${this.quantities[key]} reps` : '';
            c.title = `${d.toLocaleDateString('en-US', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })}${done ? ' · done' : c.classList.contains('part') ? ' · partly done' : ''}${qty}${note}`;
            if (!prep && !c.classList.contains('future') && !c.classList.contains('pre')) {
                c.addEventListener('click', () => this.openLog(id, key));
            }
            grid.appendChild(c);
        }
        box.replaceChildren(grid);
        if (range === 'year') {
            // Shrink the squares so the whole year fits the tile: never a scrollbar
            const cols = Math.ceil(grid.children.length / 7);
            const size = Math.max(4, Math.min(12, Math.floor((box.clientWidth + 3) / cols) - 3));
            grid.style.setProperty('--hh', size + 'px');
        }
    },

    // ── Log dialog ───────────────────────────────────────
    ensureModal() {
        let el = document.getElementById('habitLogModal');
        if (el) return el;
        el = document.createElement('div');
        el.className = 'modal fade';
        el.id = 'habitLogModal';
        el.tabIndex = -1;
        el.setAttribute('aria-labelledby', 'habitLogTitle');
        el.innerHTML = `
<div class="modal-dialog modal-dialog-centered"><div class="modal-content">
  <div class="modal-header"><h5 class="modal-title" id="habitLogTitle">Log a day</h5>
    <button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button></div>
  <div class="modal-body">
    <p class="mb-2" id="habitLogHabit"></p>
    <label class="form-label" for="habitLogDate">Which day?</label>
    <input type="date" class="form-control mb-2" id="habitLogDate">
    <p class="small mb-2" id="habitLogState"></p>
    <div id="habitLogWhyBox" hidden>
      <label class="form-label" for="habitLogWhy">Why are you changing a day other than today?</label>
      <textarea class="form-control" id="habitLogWhy" rows="2" maxlength="500" placeholder="e.g. Did it on the train and forgot to log"></textarea>
    </div>
    <p class="small text-muted mt-2 mb-0" id="habitLogNudge"></p>
    <div class="text-danger small mt-2" id="habitLogError" role="alert"></div>
  </div>
  <div class="modal-footer"><button type="button" class="btn btn-paper btn-sm" data-bs-dismiss="modal">Cancel</button>
    <button type="button" class="btn btn-paper btn-primary btn-sm" id="habitLogConfirm">Confirm</button></div>
</div></div>`;
        document.body.appendChild(el);
        el.querySelector('#habitLogDate').addEventListener('input', () => this.refreshLog());
        el.querySelector('#habitLogConfirm').addEventListener('click', () => this.confirmLog());
        return el;
    },

    /** One tap logs today. If today is already logged, open the dialog instead (it offers Remove). */
    async logToday(habitId) {
        const today = Resilient.logicalToday();
        const st = this.state[habitId];
        if (st && st.done.has(today)) return this.openLog(habitId, today);
        this.current = { id: habitId, done: false };
        const res = await apiClient.put(`board/api/habits/${habitId}/toggle/`, { date: today, done: true }, { silent: true });
        if (res.status !== 'success') { if (typeof showError === 'function') showError(res.error || 'Could not save.'); return; }
        if (res.message) {
            if (res.data.is_done && typeof showSuccess === 'function') showSuccess(res.message);
        }
        if (res.gamification) document.dispatchEvent(new CustomEvent('gamification', { detail: res.gamification }));
        if (typeof General !== 'undefined') General.loadProductivityScore();
        loadHabits();
        if (typeof Resilient !== 'undefined') Resilient.refreshSoon();
    },

    openLog(habitId, date) {
        const el = this.ensureModal();
        const habit = HabitsPage.find(habitId);
        const today = Resilient.logicalToday();
        this.current = { id: habitId };
        el.querySelector('#habitLogHabit').textContent = habit ? habit.habit : '';
        const input = el.querySelector('#habitLogDate');
        input.max = today;
        input.min = habit && habit.created_at ? this.iso(new Date(habit.created_at)) : '';
        input.value = date || today;
        el.querySelector('#habitLogWhy').value = '';
        this.refreshLog();
        bootstrap.Modal.getOrCreateInstance(el).show();
    },

    refreshLog() {
        const el = document.getElementById('habitLogModal');
        const d = el.querySelector('#habitLogDate').value;
        const today = Resilient.logicalToday();
        const done = !!(this.state[this.current.id] && this.state[this.current.id].done.has(d));
        const other = !!d && d !== today;
        el.querySelector('#habitLogWhyBox').hidden = !other;
        el.querySelector('#habitLogState').textContent = !d ? '' : done ? 'This day is already logged.' : 'Not logged yet.';
        el.querySelector('#habitLogConfirm').textContent = done ? 'Remove this log' : (other ? 'Log this day' : 'Log today');
        el.querySelector('#habitLogNudge').textContent = other
            ? 'Logging on the day keeps your streak honest. Back-filling is fine, but say why.'
            : 'Log it the moment you finish: a rep every day is what builds the habit.';
        el.querySelector('#habitLogError').textContent = '';
        this.current.done = done;
    },

    async confirmLog() {
        const el = document.getElementById('habitLogModal');
        const date = el.querySelector('#habitLogDate').value;
        const reason = el.querySelector('#habitLogWhy').value.trim();
        const err = el.querySelector('#habitLogError');
        if (!date) { err.textContent = 'Pick a day.'; return; }
        if (date !== Resilient.logicalToday() && !reason) { err.textContent = 'Tell us why this day is not today.'; return; }
        const btn = el.querySelector('#habitLogConfirm');
        btn.disabled = true;
        const res = await apiClient.put(`board/api/habits/${this.current.id}/toggle/`,
            { date, done: !this.current.done, reason }, { silent: true });
        btn.disabled = false;
        if (res.status !== 'success') { err.textContent = res.error || 'Could not save.'; return; }
        bootstrap.Modal.getOrCreateInstance(el).hide();
        if (res.message) {
            if (res.data.is_done && typeof showSuccess === 'function') showSuccess(res.message);
        }
        if (res.gamification) document.dispatchEvent(new CustomEvent('gamification', { detail: res.gamification }));
        if (typeof General !== 'undefined') General.loadProductivityScore();
        loadHabits();
        if (typeof Resilient !== 'undefined') Resilient.refreshSoon();
    },
};
