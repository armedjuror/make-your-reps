/**
 * trackers.js — The Trackers page: one tracker large with its last 14 days, then a
 * row for each with quick logging. Editing covers reminders and attached habits. Also the habit checklist dialog and the extra options
 * on the New Habit modal.
 *
 * No inline handlers (works under the extension's MV3 CSP).
 */
const Trackers = {
    metrics: [],
    DAYS: 14,

    sel: null,
    daily: [],

    init() {
        this._bindHabitCreate();
        if (!this._docBound) {
            this._docBound = true;
            document.addEventListener('click', (e) => {
                const b = e.target.closest('[data-tr="habit-steps"]');
                if (b) this.stepsDialog(Number(b.dataset.habit), b.dataset.name || 'Checklist');
            });
        }
        Resilient.loadMetrics();
    },

    /** Called by Resilient whenever the metric list has been (re)loaded. */
    onMetrics(metrics) {
        this.metrics = metrics;
        if (!metrics.some(m => m.id === this.sel)) {
            // Sleep first when there is a night to show, else whatever has been logged today
            const sleep = metrics.find(m => m.system_key === 'sleep');
            this.sel = ((sleep && sleep.today ? sleep : metrics.find(m => m.today)) || sleep || metrics[0] || {}).id || null;
        }
        if (document.body.dataset.pane === 'trackers') this.loadChart();
    },

    _fmt(n) {
        if (Math.abs(n) >= 10000) return Number(n).toLocaleString(undefined, { maximumFractionDigits: 2 });
        return Number.isInteger(n) ? String(n) : String(Math.round(n * 100) / 100);
    },

    // ── Periods ──────────────────────────────────────────────
    PERIODS: {
        daily: { per: 'a day', now: 'today', one: 'day' },
        weekly: { per: 'a week', now: 'this week', one: 'week' },
        biweekly: { per: 'every two weeks', now: 'this fortnight', one: 'fortnight' },
        monthly: { per: 'a month', now: 'this month', one: 'month' },
        quarterly: { per: 'a quarter', now: 'this quarter', one: 'quarter' },
        yearly: { per: 'a year', now: 'this year', one: 'year' },
        ever: { per: 'in all', now: 'so far', one: 'month' },
    },
    isDaily(m) { return !m.period || m.period === 'daily'; },
    /** A non-daily 'one value' tracker is a balance: it carries over until changed. */
    isBalance(m) { return !this.isDaily(m) && m.kind === 'single'; },

    /** "5 of 24 books", or for a balance "4,50,000, aiming for 0". */
    figure(m) {
        const t = m.today_target, unit = m.unit ? ` ${m.unit}` : '';
        if (this.isBalance(m)) {
            if (!m.has_value) return 'Not logged yet';
            return `${this._fmt(m.today)}${unit}${t != null ? `, aiming for ${this._fmt(t)}` : ''}`;
        }
        return `${this._fmt(m.today)}${t != null ? ` of ${m.direction === 'at_most' ? 'max ' : ''}${this._fmt(t)}` : ''}${unit}`;
    },

    /** How far along, 0 to 100. A balance is measured from its first reading to the target. */
    _percent(m) {
        const t = m.today_target;
        if (this.isBalance(m)) {
            if (t == null || !m.has_value) return 0;
            if (this._met(m, m.today, t)) return 100;
            const span = t - m.start_value;
            return span ? Math.max(0, Math.min(100, (m.today - m.start_value) / span * 100)) : 0;
        }
        return t ? Math.min(100, m.today / t * 100) : m.today ? 100 : 0;
    },

    /** Balances get an arrow, green when it moved the way the target points. Totals show the last period. */
    changeHtml(m) {
        if (this.isDaily(m) || m.previous == null) return '';
        const one = this.PERIODS[m.period].one;
        if (!this.isBalance(m)) return `Last ${one}: ${this._fmt(m.previous)}`;
        const diff = Math.round((m.today - m.previous) * 100) / 100;
        const since = m.period === 'ever' ? 'since the entry before' : `since last ${one}`;
        if (!diff) return `No change ${since}`;
        const good = (diff > 0) === (m.direction === 'at_least');
        return `<span style="color:var(${good ? '--u-rival' : '--u-warn'})">${diff > 0 ? '&#9650;' : '&#9660;'} ${diff > 0 ? 'Up' : 'Down'} ${this._fmt(Math.abs(diff))}</span> ${since}`;
    },

    async loadChart() {
        const id = this.sel;
        this.render();
        if (!id) return;
        const res = await apiClient.get(`board/api/metrics/${id}/insights/?days=${this.DAYS}`, { silent: true });
        if (res.status !== 'success' || id !== this.sel) return;
        this.daily = res.data.daily;
        this.dailyOf = id;
        this.render();
    },

    /** Did a day meet its target? A limit counts only on days with something logged. */
    _met(m, value, target) {
        if (target == null) return value > 0;
        // A balance can rightly reach 0 (a debt paid off)
        if (this.isBalance(m) && m.direction === 'at_most') return m.has_value !== false && value <= target;
        return m.direction === 'at_most' ? value > 0 && value <= target : value >= target;
    },

    render() {
        const root = document.getElementById('trackers-root');
        if (!root) return;
        const list = this.metrics, m = list.find(x => x.id === this.sel), st = Resilient.privateState || {};
        const tools = `${m ? UI.btnIcon('tracker-edit', 'edit', `Edit ${m.name}`) + UI.btnIcon('tracker-entries', 'list', `${m.name} entries`) + UI.btnIcon('tracker-journal', 'journal', `${m.name} notes`) : ''}${UI.btnIcon('tracker-new', 'plus', 'New tracker', 'id="new-tracker-btn"')}`;
        if (!m) {
            root.innerHTML = UI.head({ be: 'Count it', act: 'See the pattern', lede: 'Water, coffee, pages, screen time. Pick something you lose track of', tools });
            return;
        }
        const t = m.today_target, days = this.dailyOf === m.id ? this.daily : [];
        const hits = days.filter(d => this._met(m, d.value, d.target)).length;
        const noun = m.system_key === 'sleep' ? 'hours slept' : `${m.unit ? `${m.unit} of ` : ''}${m.name}`.toLowerCase();
        const daily = this.isDaily(m), period = this.PERIODS[m.period || 'daily'];
        const aim = t != null ? `${m.direction === 'at_most' ? 'At most' : 'Aim for'} ${this._fmt(t)} ${UI.esc(m.unit || '')}${daily ? '' : ` ${period.per}`}. ` : '';
        const lede = aim + (daily
            ? (days.length && hits ? `You did it on ${hits} of the last ${days.length} days` : '')
            : this.changeHtml(m));
        const label = (iso) => daily ? UI.date(iso, { weekday: 'narrow' })
            : m.period === 'yearly' ? iso.slice(0, 4)
            : m.period === 'weekly' || m.period === 'biweekly' ? UI.date(iso, { day: 'numeric' })
            : UI.date(iso, { month: 'short' });
        const tip = (iso) => daily ? UI.date(iso, { weekday: 'short', day: 'numeric', month: 'short' })
            : m.period === 'weekly' || m.period === 'biweekly' ? `From ${UI.date(iso, { day: 'numeric', month: 'short' })}`
            : m.period === 'yearly' ? iso.slice(0, 4)
            : UI.date(iso, { month: 'short', year: 'numeric' });
        const span = `last ${days.length} ${daily ? 'days' : `${period.one}s`}`;
        const max = Math.max(1, t || 0, ...days.map(d => d.value)) * 1.06;
        root.innerHTML = UI.head({ be: this.isBalance(m) && !m.has_value ? 'Log' : this._fmt(m.today), act: UI.esc(daily ? noun : `${noun} ${period.now}`), lede, tools })
            + (days.length ? `<div role="img" aria-label="${UI.attr(m.name)}, ${span}"><div class="cbars">${t != null ? `<div class="target" style="bottom:${t / max * 100}%"></div>` : ''}
                ${days.map((d, i) => `<i class="${i === days.length - 1 ? 'now' : this._met(m, d.value, d.target) ? 'met' : ''}" style="height:${d.value / max * 100}%" title="${tip(d.date)}: ${this._fmt(d.value)}"></i>`).join('')}</div>
                <div class="clabels" aria-hidden="true">${days.map(d => `<span>${label(d.date)}</span>`).join('')}</div></div>` : '')
            + `<div id="trackerGrid">${list.map(x => this.rowHtml(x)).join('')}
                ${st.has_pin ? `<div class="trk"><span class="nm" style="cursor:default;color:var(--u-muted)">${st.unlocked ? 'Private trackers are showing' : 'Private trackers are hidden'}</span><button type="button" class="btn-s" data-rs="lock">${st.unlocked ? 'Lock again' : 'Unlock with PIN'}</button></div>` : ''}</div>`;
    },

    rowHtml(m) {
        const t = m.today_target, balance = this.isBalance(m);
        const over = !balance && m.direction === 'at_most' && t != null && m.today > t;
        const met = t != null && this._met(m, m.today, t) && (balance || m.direction !== 'at_most');
        const logged = this.isDaily(m) ? m.today : m.entries_in_period;
        const steps = m.kind === 'single' ? [] : (m.quick_steps && m.quick_steps.length ? m.quick_steps : [1]).slice(0, 3);
        return `<div class="trk" data-metric="${m.id}"><button type="button" class="nm" data-ui="tracker-pick" data-id="${m.id}" aria-pressed="${m.id === this.sel}">${UI.esc(m.name)}${this.isDaily(m) ? '' : ` <small style="font-weight:400;color:var(--u-muted)">${m.period}</small>`}${m.is_private ? ` <span title="Private">${UI.icon('lock')}</span>` : ''}</button>
            <span class="bar ${met ? 'full' : ''}"><i style="width:${this._percent(m)}%${over ? ';background:var(--u-warn)' : ''}"></i></span>
            <span class="val" ${over ? 'style="color:var(--u-warn)"' : ''}>${UI.esc(this.figure(m))}${balance && m.previous != null ? `<br><small>${this.changeHtml(m)}</small>` : ''}</span>
            <span class="row-gap">${steps.map(s => `<button type="button" class="btn-s" style="padding:0 14px" data-rs="metric-add" data-metric="${m.id}" data-val="${s}">+${this._fmt(s)}</button>`).join('')}
                <button type="button" class="btn-s" style="padding:0 14px" data-rs="metric-open" data-metric="${m.id}">Log</button>${logged ? `<button type="button" class="btn-t mut wd" data-rs="metric-undo" data-metric="${m.id}">Undo</button>` : ''}</span></div>`;
    },

    // ── Create / edit ────────────────────────────────────────
    _slug(label) {
        return label.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '').slice(0, 30) || 'field';
    },

    /**
     * "Each time I log, also ask me…" as plain questions instead of a syntax:
     * Ask me [where I was], answered [from a list ▾] like [home, office].
     */
    _questionHtml(f = {}) {
        const R = Resilient;
        const type = f.type || 'choice';
        return `<div class="rs-q"${f.key ? ` data-key="${esc(f.key)}"` : ''}>
            Ask me <input type="text" class="form-input" data-q="label" maxlength="40" value="${esc(f.label || '')}" placeholder="where I was">,
            answered ${R.pick('data-q="type"', type, [['choice', 'by picking from a list'], ['scale', 'with a rating out of 5'], ['text', 'in my own words']])}
            <span data-q-opts ${type === 'choice' ? '' : 'hidden'}>like <input type="text" class="form-input" data-q="options" value="${esc((f.options || []).join(', '))}" placeholder="home, office, outside"></span>
            <button type="button" class="tl-link ms-1" data-q-remove>remove</button>
        </div>`;
    },

    _bindQuestions(root) {
        const list = root.querySelector('[data-questions]');
        if (!list) return;
        root.addEventListener('click', (e) => {
            if (e.target.closest('[data-q-add]')) {
                list.insertAdjacentHTML('beforeend', this._questionHtml());
                const inputs = list.querySelectorAll('[data-q="label"]');
                inputs[inputs.length - 1].focus();
                resizeInputs(list);
            }
            const rm = e.target.closest('[data-q-remove]');
            if (rm) rm.closest('.rs-q').remove();
        });
        root.addEventListener('change', (e) => {
            const t = e.target.closest('[data-q="type"]');
            if (t) t.closest('.rs-q').querySelector('[data-q-opts]').hidden = t.value !== 'choice';
        });
    },

    _readQuestions(root) {
        const rows = [...root.querySelectorAll('.rs-q')];
        // Existing questions keep their key, so answers logged earlier stay linked
        const seen = new Set(rows.map(q => q.dataset.key).filter(Boolean));
        return rows.map(q => {
            const label = q.querySelector('[data-q="label"]').value.trim();
            if (!label) return null;
            if (q.dataset.key) return this._question(q, q.dataset.key, label);
            const base = label.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '').slice(0, 30) || 'note';
            let key = base, n = 2;
            while (seen.has(key)) key = `${base}_${n++}`;
            seen.add(key);
            return this._question(q, key, label);
        }).filter(Boolean);
    },

    _question(q, key, label) {
            const type = q.querySelector('[data-q="type"]').value;
            if (type === 'scale') return { key, label, type, max: 5 };
            if (type === 'choice') {
                const options = q.querySelector('[data-q="options"]').value.split(',').map(x => x.trim()).filter(Boolean);
                return { key, label, type, options, allow_other: true };
            }
            return { key, label, type: 'text' };
    },

    async editor(id) {
        const m = id ? this.metrics.find(x => x.id === id) : null;
        const hres = await apiClient.get('board/api/habits/', { silent: true });
        const habits = hres.status === 'success' ? (hres.data.results || hres.data) : [];
        const attached = new Set(m ? m.habit_ids : []);
        const v = (x, d = '') => esc(x == null ? d : x);
        const R = Resilient;
        const linked = m && m.habit_ids && m.habit_ids.length ? m.habit_ids[0] : '';
        const body = R.lead(m ? 'Change anything below.' : 'What would you like to keep an eye on?') + R.say(
            { need: true, msg: 'Pick one thing, like water, walks, coffee or pages read. The unit is optional.',
              html: `I want to track <input data-f="name" class="form-input" maxlength="64" value="${v(m && m.name)}" placeholder="water">
                     in <input data-f="unit" class="form-input" maxlength="16" value="${v(m && m.unit)}" placeholder="litres">` },
            { msg: 'Water adds up through the day, coffee is counted one cup at a time, sleep is one number for the day. The target is optional; Tab to skip.',
              html: `Each entry is ${R.pick('data-f="kind"', m ? m.kind : 'additive', [['additive', 'an amount that adds up'], ['counter', 'one more (a count)'], ['single', 'one value I update (like sleep or a balance)']])},
                     and I&rsquo;m aiming for ${R.pick('data-f="direction"', m ? m.direction : 'at_least', [['at_least', 'at least'], ['at_most', 'at most']])}
                     <input data-f="target" type="number" step="any" class="form-input" value="${v(m && m.target)}" placeholder="3">
                     ${m && m.is_system ? 'a day<input type="hidden" data-f="period" value="daily">'
                         : R.pick('data-f="period"', (m && m.period) || 'daily', Object.entries(this.PERIODS).map(([k, p]) => [k, p.per]))}` },
            { msg: 'On Light days you can aim lower. Leave it empty to keep the same target.',
              html: `or <input data-f="target_light" type="number" step="any" class="form-input" value="${v(m && m.target_light)}" placeholder="2"> on Light days` },
            { msg: 'These become one-tap buttons on the card, so logging takes a second.',
              html: `Give me quick buttons for <input data-f="quick_steps" class="form-input" value="${v(m && (m.quick_steps || []).join(', '))}" placeholder="0.5, 1">` },
            { msg: 'A reminder puts a &ldquo;Log&rdquo; card on your timeline at that time. Or link it to a habit you already have.',
              html: `Remind me at <input data-f="remind_at" type="time" class="form-input" value="${v(m && m.remind_at)}">
                     <span data-daily>every day, and link it to ${R.pick('data-f="habit"', linked, [['', 'no habit'], ...habits.map(h => [h.id, esc(h.habit)])])}</span><span data-longer>on the last day of the period if I haven&rsquo;t logged (on Sundays for &ldquo;in all&rdquo;)</span>.` },
            { msg: 'Optional. Want to note something each time you log, like where you were or how you felt? Add a question and I&rsquo;ll ask it every time. Your answers help spot patterns.',
              html: `Each time I log, also ask me:
                     <div data-questions>${((m && m.fields) || []).map(f => this._questionHtml(f)).join('')}</div>
                     <button type="button" class="btn btn-paper btn-sm" data-q-add><i class="fas fa-plus me-1"></i>Add a question</button>` },
            { msg: 'Private trackers stay hidden until you unlock them with your PIN.',
              html: `Keep it ${R.pick('data-f="is_private"', m && m.is_private ? 'true' : 'false', [['false', 'visible'], ['true', 'private until I unlock']])}.` },
        );
        const buttons = [{ label: 'Cancel' }];
        if (m && !m.is_system) buttons.unshift({ label: 'Delete', run: async () => {
            const r = await apiClient.delete(`board/api/metrics/${m.id}/`);
            if (r.status !== 'success') return r.error || 'Could not delete';
            await Resilient.loadMetrics();
            return true;
        } });
        buttons.push({ label: m ? 'Save' : 'Add tracker', primary: true, run: async (ov) => {
            const g = (n) => ov.querySelector(`[data-f="${n}"]`);
            const name = g('name').value.trim();
            if (!name) return 'Tell me what you want to track';
            const steps = g('quick_steps').value.split(',').map(x => x.trim()).filter(Boolean).map(Number);
            if (steps.some(Number.isNaN)) return 'Quick-add buttons must be numbers';
            const period = g('period').value, daily = period === 'daily';
            const payload = {
                period, name, unit: g('unit').value.trim(), kind: g('kind').value, direction: g('direction').value,
                target: g('target').value === '' ? null : Number(g('target').value),
                target_light: !daily || g('target_light').value === '' ? null : Number(g('target_light').value),
                quick_steps: steps, remind_at: g('remind_at').value || null,
                fields: this._readQuestions(ov), is_private: g('is_private').value === 'true',
            };
            const res = m ? await apiClient.put(`board/api/metrics/${m.id}/`, payload)
                          : await apiClient.post('board/api/metrics/', payload);
            if (res.status !== 'success') return res.error || 'Could not save the tracker';
            const metricId = res.data.id;
            // A habit is ticked by the day, so longer trackers aren't linked to one
            const chosen = daily ? Number(g('habit').value) || null : null;
            if (chosen !== (Number(linked) || null)) {
                if (linked) await apiClient.patch(`board/api/habits/${linked}/`, { metric: null });
                if (chosen) await apiClient.patch(`board/api/habits/${chosen}/`, { metric: metricId });
            }
            await Resilient.loadMetrics();
            if (typeof Resilient._refresh === 'function') Resilient._refresh();
            return true;
        } });
        const dlg = Resilient.dialog(m ? `Edit ${m.name}` : 'New tracker', body, buttons, 'fa-chart-line', { revealAll: !!m });
        this._bindQuestions(dlg);
        const periodPick = dlg.querySelector('[data-f="period"]');
        const showFor = () => {
            const daily = periodPick.value === 'daily';
            dlg.querySelectorAll('[data-daily]').forEach(el => el.classList.toggle('d-none', !daily));
            dlg.querySelectorAll('[data-longer]').forEach(el => el.classList.toggle('d-none', daily));
            const light = dlg.querySelector('[data-f="target_light"]').closest('.convo-line');
            if (light) light.classList.toggle('d-none', !daily);
        };
        periodPick.addEventListener('change', showFor);
        showFor();
    },

    // ── Habit checklist ──────────────────────────────────────
    async stepsDialog(habitId, name) {
        const res = await apiClient.get(`board/api/habits/${habitId}/steps/`, { silent: true });
        if (res.status !== 'success') return;
        const steps = res.data.steps.filter(s => s.visible);
        const body = steps.length ? Resilient.lead('Tick each step as you do it.') + `<div class="conversational-form rs-steps">${steps.map(s => `
            <div class="convo-line form-check"><input class="form-check-input" type="checkbox" id="rs-st-${s.id}" data-step="${s.id}" ${s.done ? 'checked' : ''}>
            <label class="form-check-label" for="rs-st-${s.id}">${esc(s.name)}${s.target ? ` <small class="text-brown">${esc(s.target)}</small>` : ''}</label>
            ${s.how_to ? `<div class="rs-howto">${esc(s.how_to)}</div>` : ''}</div>`).join('')}</div>`
            : Resilient.lead('No steps yet. Add them from the habit&rsquo;s settings.');
        const ov = Resilient.dialog(name, body, [{ label: 'Close', run: async () => {
            if (typeof loadHabits === 'function') loadHabits();
            Resilient._refresh();
            return true;
        } }], 'fa-list-check');
        ov.addEventListener('change', async (e) => {
            const cb = e.target.closest('[data-step]');
            if (!cb) return;
            const r = await apiClient.put(`board/api/habit_steps/${cb.dataset.step}/log/`, {
                done: cb.checked, date: Resilient.logicalToday(),
            });
            if (r.status !== 'success') cb.checked = !cb.checked;
        });
    },

    // ── New Habit modal extras ───────────────────────────────
    _bindHabitCreate() {
        const form = document.getElementById('habitConvoForm');
        if (!form || document.getElementById('rs-habit-create')) return;
        const R = Resilient;
        const box = document.createElement('div');
        box.id = 'rs-habit-create';
        box.className = 'convo-line convo-step-2';
        box.style.display = 'none';
        box.innerHTML =
            `<div data-msg="Light days are for busy or low-energy days, Disrupted for travel or sickness. Should this habit still count then?">On Light days it&rsquo;s ${R.pick('data-hc="on_light"', 'required', [['required', 'still required'], ['excused', 'excused']])}
             and on Disrupted days ${R.pick('data-hc="on_disrupted"', 'excused', [['excused', 'excused'], ['required', 'still required']])}.</div>
             <div data-msg="Private habits stay hidden until you unlock them with your PIN.">Keep it ${R.pick('data-hc="is_private"', 'false', [['false', 'visible'], ['true', 'private until I unlock']])}.</div>
             <div data-msg="Break it into small steps, separated by commas. You can tick each one off. Optional.">The steps are <input type="text" data-hc="steps" class="form-input" placeholder="glute bridges, plank, bird dog"></div>`;
        box.addEventListener('focusin', (e) => {
            const line = e.target.closest('[data-msg]');
            const msg = document.getElementById('habit_message');
            if (line && msg) msg.innerHTML = line.dataset.msg;
        });
        form.appendChild(box);
        // Shown together with the reminder and days lines, after the identity is filled in
        const step = document.getElementById('habitFrequencyStep');
        if (step && typeof MutationObserver !== 'undefined') {
            new MutationObserver(() => { box.style.display = step.style.display; })
                .observe(step, { attributes: true, attributeFilter: ['style'] });
        }
    },

    /** Extra fields for the create-habit request. */
    habitExtras() {
        const g = (n) => document.querySelector(`#rs-habit-create [data-hc="${n}"]`);
        if (!g('on_light')) return {};
        return {
            on_light: g('on_light').value, on_disrupted: g('on_disrupted').value,
            is_private: g('is_private').value === 'true',
        };
    },

    async afterHabitCreated(habitId) {
        const ta = document.querySelector('#rs-habit-create [data-hc="steps"]');
        if (!ta) return;
        const names = ta.value.split(/[,\n]/).map(x => x.trim()).filter(Boolean);
        for (const name of names) await apiClient.post(`board/api/habits/${habitId}/steps/`, { name });
        document.querySelectorAll('#rs-habit-create [data-hc]').forEach(el => { el.value = el.tagName === 'SELECT' ? el.options[0].value : ''; });
    },

    /** Every note logged with one tracker, newest first. */
    async journalDialog(metricId) {
        const m = this.metrics.find(x => x.id === metricId);
        const res = await apiClient.get(`board/api/journal_entries/?metric=${metricId}`, { silent: true });
        const entries = res.status === 'success' ? res.data : [];
        const unit = m && m.unit ? ' ' + esc(m.unit) : '';
        const body = entries.length
            ? Resilient.lead(`${entries.length} entr${entries.length > 1 ? 'ies' : 'y'} logged with ${esc(m ? m.name : 'this tracker')}.`) +
              entries.map(e => {
                  const { value, previous, ...rest } = e.metric || {};
                  const bits = Object.entries(rest).map(([k, v]) => `${esc(k)}: ${esc(v)}`);
                  const when = new Date(e.at).toLocaleString('en-US', { weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
                  return `<div class="tracker-note mb-2"><span class="tracker-note-time">${when}</span> ${esc(e.text)}
                      ${e.metric ? `<span class="tracker-note-meta">${esc(this._fmt(value))}${unit}${bits.length ? ' &middot; ' + bits.join(' &middot; ') : ''}</span>` : ''}</div>`;
              }).join('')
            : Resilient.lead(`Nothing here yet. When you log ${esc(m ? m.name.toLowerCase() : 'this tracker')}, answer its questions or add a note, and it lands here and in the Journal pane.`);
        Resilient.dialog(`${m ? m.name : 'Tracker'} notes`, body, [{ label: 'Close' }], 'fa-book');
    },

    // ── Journal pane: notes logged with trackers ─────────────
    /** Shown under the day's journal: tracker notes and notebook lines, grouped. */
    async journalNotes(dateStr) {
        const editor = document.getElementById('journal-editor');
        if (!editor) return;
        let box = document.getElementById('tracker-notes');
        if (!box) {
            box = document.createElement('div');
            box.id = 'tracker-notes';
            box.className = 'tracker-notes';
            editor.closest('.write').appendChild(box);
        }
        const res = await apiClient.get(`board/api/journal_entries/?date=${dateStr}`, { silent: true });
        const items = res.status === 'success' ? res.data : [];
        if (!items.length) {
            box.innerHTML = '';
            return;
        }
        const groups = {};
        items.forEach(e => (groups[e.journal_name] = groups[e.journal_name] || []).push(e));
        const clock = document.body.getAttribute('data-clock') || '12h';
        const t = (iso) => new Date(iso).toLocaleTimeString(clock === '24h' ? 'en-GB' : 'en-US',
            { hour: clock === '24h' ? '2-digit' : 'numeric', minute: '2-digit', hour12: clock !== '24h' });
        const detail = (e) => {
            if (!e.metric) return '';
            const { value, previous, ...rest } = e.metric;
            const bits = Object.entries(rest).map(([k, v]) => `${esc(k)}: ${esc(v)}`);
            return `<span class="tracker-note-meta">${esc(this._fmt(value))}${e.unit ? ' ' + esc(e.unit) : ''}${bits.length ? ' &middot; ' + bits.join(' &middot; ') : ''}</span>`;
        };
        box.innerHTML = `<h2 class="t">Also noted</h2>` +
            Object.entries(groups).map(([name, list]) => `
                <div class="tracker-note-group">
                    <h6>${esc(name)}</h6>
                    ${list.map(e => `<div class="tracker-note"><span class="tracker-note-time">${t(e.at)}</span> ${esc(e.text)} ${detail(e)}</div>`).join('')}
                </div>`).join('');
    },
};

UI.on({
    'tracker-pick': (el) => { Trackers.sel = Number(el.dataset.id); Trackers.loadChart(); },
    'tracker-edit': () => Trackers.editor(Trackers.sel),
    'tracker-new': () => Trackers.editor(null),
    'tracker-journal': () => Trackers.journalDialog(Trackers.sel),
    'tracker-entries': () => Resilient.entriesDialog(Trackers.sel, (Trackers.metrics.find(m => m.id === Trackers.sel) || {}).name),
});
