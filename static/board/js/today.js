/**
 * today.js — the Today page: who you are being right now, the race against a past day,
 * the one thing to do now, what to catch up, what comes later, and your squad.
 * Timeline owns the events and their actions; this file only decides what to show where.
 */
const Today = {
    race: null,          // board/api/race/ for the day on screen
    raceKey: '',
    rival: null,         // 'last' | 'best' | 'squad'; the last pick is remembered
    openCatch: false,
    showDone: false,
    squad: null,         // { board, panel }
    greeting: '',        // Greeting's line, for when there is no race to talk about

    HOUR: 60,
    WORDS: {
        _: { later: 'Later today', catch: (n) => `${n} to catch up` },
        terminal: { later: 'queue', catch: (n) => `${n} error${n === 1 ? '' : 's'}` },
        tech: { later: 'Queued', catch: (n) => `${n} overdue` },
        coach: { later: 'Up next', catch: (n) => `${n} missed rep${n === 1 ? '' : 's'}` },
        garden: { later: 'Later today', catch: (n) => `${n} need${n === 1 ? 's' : ''} water` },
        orbit: { later: 'T-minus', catch: (n) => `${n} anomal${n === 1 ? 'y' : 'ies'}` },
        quest: { later: 'Next quests', catch: (n) => `${n} unfinished quest${n === 1 ? '' : 's'}` },
    },
    word(k, ...a) { const v = (this.WORDS[Theme.current()] || {})[k] || this.WORDS._[k]; return typeof v === 'function' ? v(...a) : v; },

    isToday() { return Timeline.currentDate === Resilient.logicalToday(); },

    // ── Sorting the day ──────────────────────────────────────
    title(e) {
        if (e.event_type === 'habit') return (this.habitFor(e) || {}).habit || String(e.event).replace(/^time to:\s*/i, '').replace(/\s*\([^()]*\)$/, '');
        if (e.event_type === 'journal') return 'Write two lines';
        if (e.event_type === 'sleep_tracker') return 'How did you sleep?';
        const t = Greeting.clean(e.event) || e.event;
        return e.event_type === 'fitness' ? t.split(' · ')[0] : t;
    },
    /** What a fitness event says after its name: "8 exercises · ~26 min". */
    rest(e) { return e.event_type === 'fitness' ? String(e.event).split(' · ').slice(1).join(' · ') : ''; },

    /** now / catch / later / done for the events on screen. */
    sort() {
        const now = new Date(), today = this.isToday();
        let began = 0;   // nothing was missed before the person signed up
        try { began = Number(localStorage.getItem('mr_began')) || 0; } catch (e) { /* storage unavailable */ }
        const shown = Timeline.visible();
        // A block that ticks a habit stands for that habit's reminder too
        const byBlock = new Set(shown.filter(e => e.event_type === 'routine' && e.habit && e.status !== 'dropped').map(e => e.habit));
        const jh = AppConfig.userDetail && AppConfig.userDetail.journal_habit;
        const writes = jh && shown.some(e => e.event_type === 'habit' && e.reference && String(e.reference.id) === String(jh));
        const all = shown.filter(e => !(writes && e.event_type === 'journal') && !String(e.id).startsWith('day-checkin-')   // the switch on top asks that
            && !(e.event_type === 'habit' && !e.action_response && byBlock.has((this.habitFor(e) || {}).habit)));
        const out = { now: null, late: [], missed: [], later: [], done: [] };
        const undone = (e) => Timeline._isUndone(e);
        for (const e of all) {
            const at = new Date(e.timestamp), end = e.ends_at ? new Date(e.ends_at) : null;
            if (Timeline._isOverdue(e)) out.late.push(e);
            else if (undone(e)) {
                if (!today) out.later.push(e);
                else if (e.status === 'missed' || (end ? end <= now : at <= now && e.event_type !== 'todo')) out.missed.push(e);
                else out.later.push(e);
            } else if (e.action && !e.action_response && !(e.event_type === 'meeting' && at < now)) (at > now || !today ? out.later : out.missed).push(e);
            else if (!e.action && !e.action_response && at > now) out.later.push(e);
            else out.done.push(e);
        }
        const gone = this.letGo(Timeline.currentDate);
        out.missed = out.missed.filter(e => new Date(e.ends_at || e.timestamp) > began && !gone.includes(String(e.id)));
        if (today) {
            const running = out.later.filter(e => undone(e) && new Date(e.timestamp) <= now);
            out.now = running[running.length - 1] || out.later.find(undone) || null;
            out.later = out.later.filter(e => e !== out.now);
        }
        const at = (e) => new Date(e.timestamp);
        out.later.sort((a, b) => at(a) - at(b));
        // Easiest first: short things you missed today, then late todos, newest first
        const mins = (e) => e.ends_at ? (new Date(e.ends_at) - new Date(e.timestamp)) / 60000 : 5;
        out.missed.sort((a, b) => mins(a) - mins(b));
        out.late.sort((a, b) => new Date(b.timestamp) - new Date(a.timestamp));
        return out;
    },

    /** The habit behind an event: its own link, or a habit whose words it shares. */
    habitFor(e) {
        const id = e.reference && e.reference.model === 'Habit' ? e.reference.id : e.habit && (e.habit.id || e.habit);
        const list = HabitsPage.habits;
        const own = id && list.find(h => String(h.id) === String(id) || h.habit === id);   // a block names its habit
        if (own || e.event_type === 'habit') return own || null;
        const words = (s) => String(s || '').toLowerCase().replace(/[^\p{L}\p{N} ]/gu, ' ').split(/\s+/).filter(w => w.length > 3);
        const t = words(this.title(e));
        return list.find(h => { const w = words(h.habit); return w.length && w.every(x => t.includes(x)); }) || null;
    },

    // ── Rendering ────────────────────────────────────────────
    render() {
        const root = document.getElementById('today-root');
        if (!root || !Timeline.currentDate) return;
        if (!root.dataset.ready) this.mount(root);
        const s = this.sort();
        const today = this.isToday();
        this.loadRace();

        document.querySelectorAll('[data-t="date"]').forEach(el => {
            el.textContent = UI.date(Timeline.currentDate, el.dataset.short ? { weekday: 'short', day: 'numeric', month: 'short' } : undefined);
        });
        document.querySelectorAll('[data-ui="day-next"]').forEach(b => { b.disabled = Timeline.currentDate >= Timeline._maxDate(); });

        root.querySelector('[data-t="head"]').innerHTML = this.headHtml(s, today);
        root.querySelector('[data-t="rivals"]').innerHTML = this.rivalsHtml(today);
        root.querySelector('[data-t="race"]').innerHTML = this.raceHtml(today);
        const nowBox = root.querySelector('[data-t="now"]');
        nowBox.hidden = !today;
        if (today) nowBox.innerHTML = this.nowHtml(s);
        document.getElementById('timeline-list').innerHTML = this.catchHtml(s) + this.laterHtml(s, today);
        root.querySelector('[data-t="squad"]').innerHTML = this.squadHtml();
    },

    mount(root) {
        root.dataset.ready = '1';
        try { this.rival = localStorage.getItem('mr_rival'); } catch (e) { /* storage unavailable */ }
        const nav = (short) => `<button type="button" class="btn-i bare" data-ui="day-prev" aria-label="Previous day" title="Previous day">${UI.icon('left')}</button>
            <span data-t="date"${short ? ' data-short="1"' : ''}></span>
            <button type="button" class="btn-i bare" data-ui="day-next" aria-label="Next day" title="Next day">${UI.icon('right')}</button>`;
        const top = document.getElementById('day-nav-top');
        if (top) top.innerHTML = nav(true);
        root.innerHTML = `<div class="hd"><div><div class="day-nav wd">${nav(false)}</div><div data-t="head"></div></div><div class="rivals" role="group" aria-label="Who to race" data-t="rivals"></div></div>
            <div data-t="race"></div><div class="sq-pulse" id="sq-pulse"></div>
            <div class="cols"><section class="side now-card" aria-label="Now" data-t="now"></section>
                <section class="side" aria-label="Your day"><div class="timeline-list" id="timeline-list"></div></section>
                <section class="slim" aria-label="Squad today" data-t="squad"></section></div>`;
        if (typeof Squads !== 'undefined') Squads.renderPulse();
    },

    headHtml(s, today) {
        let be, act;
        const any = s.now || s.later.length || s.done.length || s.late.length || s.missed.length;
        if (!today) {
            const past = Timeline.currentDate < Resilient.logicalToday();
            be = UI.date(Timeline.currentDate, { weekday: 'long' });
            act = past ? 'Is in the books' : 'Is still yours';
        } else if (s.now) {
            const h = this.habitFor(s.now);
            be = h && UI.who(h.identity) ? `Be ${UI.esc(UI.who(h.identity))}` : 'Next up';
            act = UI.esc(this.title(s.now));
        } else if (any) { be = 'That is who'; act = 'You are now'; } else { be = 'A clear day'; act = 'Make it count'; }
        return `<h1 class="h"><span class="be">${be}</span><br>${act}</h1><div class="goal">${this.goalHtml(s, today)}</div>`;
    },

    // ── The race ─────────────────────────────────────────────
    async loadRace(force) {
        const date = Timeline.currentDate;
        const ticked = HabitsPage.habits.filter(h => HabitsPage.doneOn(h, HabitsPage.today())).length;
        const key = `${date}|${ticked}|${Timeline.events.filter(e => e.action_response || e.status === 'done').length}|${this.squad ? this.squad.board.id : ''}`;
        if (!force && key === this.raceKey) return;
        this.raceKey = key;
        const sq = this.squad ? `&squad=${this.squad.board.id}` : '';
        const res = await apiClient.get(`board/api/race/?date=${date}${sq}`, { silent: true });
        if (date !== Timeline.currentDate) return;
        this.race = res.status === 'success' ? res.data : null;   // an older server has no race: the page works without it
        this.render();
    },

    /** The day being raced: { key, name, say, end, points, step, mine }. */
    rivals() {
        const r = this.race;
        if (!r) return [];
        const out = [];
        if (r.last) {
            const back = Math.round((new Date(r.date + 'T12:00') - new Date(r.last.date + 'T12:00')) / 864e5);
            const day = back === 1 ? 'Yesterday' : `Last ${UI.date(r.last.date, { weekday: 'long' })}`;
            const say = back === 1 ? 'yesterday' : day.replace('Last', 'last');
            out.push({ key: 'last', name: day, say, points: r.last.points, step: 1, end: (n) => `${day} ended on ${n}` });
        }
        if (r.best && (!r.last || r.best.date !== r.last.date)) {
            out.push({ key: 'best', name: 'My best day', say: 'your best day', points: r.best.points, step: 1,
                       end: (n) => `${UI.date(r.best.date, { day: 'numeric', month: 'short' })} reached ${n}` });
        }
        if (r.squad) out.push({ key: 'squad', name: 'Squad average', say: r.squad.name, points: r.squad.points, step: r.squad.step, mine: r.squad.mine,
                                end: (n) => `${r.squad.name} usually reaches ${n}` });
        return out;
    },
    rivalNow() { const l = this.rivals(); return l.find(x => x.key === this.rival) || l[0] || null; },

    rivalsHtml(today) {
        const list = this.rivals(), cur = this.rivalNow();
        if (!today || list.length < 2) return '';
        return list.map(r => `<button type="button" data-ui="rival" data-val="${r.key}" aria-pressed="${!!cur && r.key === cur.key}">${r.name}</button>`).join('');
    },

    nowMinute() {
        const mid = new Date(Resilient.logicalToday() + 'T00:00:00');
        return Math.round((Date.now() - mid) / 60000);
    },
    round(x) { return Math.round(x * 10) / 10; },

    goalHtml(s, today) {
        const left = (s.now ? 1 : 0) + s.later.filter(e => Timeline._isUndone(e)).length;
        const r = today && this.rivalNow();
        if (!today) {
            const n = this.race ? this.race.points.length : 0;
            return n ? `<b>${n} rep${n === 1 ? '' : 's'}.</b>` : left ? `${left} planned` : '';
        }
        if (!r && this.race) return `<b>Day one.</b> Every rep today is one to beat next ${UI.date(Timeline.currentDate, { weekday: 'long' })}`;
        if (!r) return `<span id="greeting-text" aria-live="polite">${this.greeting || ''}</span>`;
        const mine = r.mine || this.race.points, n = mine.length, at = this.nowMinute();
        const then = this.round(r.points.filter(m => m <= at).length * r.step), total = this.round(r.points.length * r.step);
        const diff = this.round(n - then);
        const race = diff > 0 ? `${diff} ahead of ${UI.esc(r.say)}` : diff < 0 ? `${-diff} behind ${UI.esc(r.say)}` : `Level with ${UI.esc(r.say)}`;
        const mode = Resilient.day && Resilient.day.mode, need = Math.floor(total) + 1 - n;
        const goal = mode && mode !== 'normal' && left ? `${UI.cap(mode)} day. ${left} to go`
            : n > total ? 'You beat it' : !left ? 'Nothing left to do'
            : diff < -2 ? 'Switch to Light and aim smaller'
            : need <= left || r.key === 'squad' ? `${need} more to beat it` : `${left} to go today`;
        return `<b>${race}.</b> ${goal}`;
    },

    raceHtml(today) {
        const r = this.race, rv = today ? this.rivalNow() : null;
        if (!r || (!rv && !r.points.length)) return '';
        const mine = (rv && rv.mine) || r.points, n = mine.length;
        const last = Math.max(23 * 60, ...mine, ...(rv ? rv.points : []));
        const from = Math.min(5 * 60, ...mine, ...(rv ? rv.points : []), today ? this.nowMinute() : 9999);
        const until = today ? Math.max(this.nowMinute(), mine[n - 1] || 0) : last;
        const total = rv ? rv.points.length * rv.step : 0;
        const top = Math.max(n, total, 3);
        const name = rv ? rv.name : '';
        const label = `You have done ${n} rep${n === 1 ? '' : 's'}${today ? ' so far' : ''}.${rv ? ` ${rv.end(this.round(total))}.` : ''}`;
        const draw = (w, h, base, unit, pad, dot, hours, size, cls) => {
            const X = (m) => pad + (m - from) / (last - from) * (w - pad - dot), U = Math.min(unit, (base - (rv ? size * 2.2 : dot)) / top), Y = (v) => base - v * U;
            const path = (pts, step, end) => `M${X(from).toFixed(1)} ${base}` + pts.map((m, i) => ` L${X(m).toFixed(1)} ${Y(i * step).toFixed(1)} L${X(m).toFixed(1)} ${Y((i + 1) * step).toFixed(1)}`).join('')
                + ` L${X(end).toFixed(1)} ${Y(pts.length * step).toFixed(1)}`;
            const my = Math.min(Y(n), base - dot - 2);
            const ticks = hours.filter(x => x * 60 > from && x * 60 < last - 20).map(x => `<text x="${X(x * 60).toFixed(1)}" y="${h - 8}" font-size="${size}" text-anchor="middle">${x === 12 ? '12 pm' : x < 12 ? `${x} am` : `${x - 12} pm`}</text>`).join('');
            return `<svg class="race ${cls}" role="img" aria-label="${UI.attr(label)}" viewBox="0 0 ${w} ${h}"><line class="base" x1="0" y1="${base}" x2="${w}" y2="${base}"/>${ticks}
                ${rv ? `<path class="rv" d="${path(rv.points, rv.step, last)}"/><text class="end" x="${w - dot}" y="${(Y(total) - 12).toFixed(1)}" font-size="${size + 1}" text-anchor="end">${UI.esc(rv.end(this.round(total)))}</text>` : ''}
                <path class="me" d="${path(mine, 1, until)}"/><circle class="dot" cx="${X(until).toFixed(1)}" cy="${my.toFixed(1)}" r="${dot}"/>
                <text class="n" x="${X(until).toFixed(1)}" y="${(my + dot * .35).toFixed(1)}" font-size="${dot}" text-anchor="middle">${n}</text></svg>`;
        };
        return draw(1100, 250, 216, 19, 20, 20, [6, 9, 12, 15, 18, 21], 15, '') + draw(350, 176, 146, 13.5, 4, 16, [7, 12, 17, 22], 14, 's');
    },

    // ── Items ────────────────────────────────────────────────
    /** What tapping an item's circle does, as button attributes; '' when it has its own buttons instead. */
    tap(e) {
        if (e.event_type === 'routine') {
            const id = e.reference && e.reference.id;
            if (!id) return '';
            if (e.status === 'done' || e.status === 'skipped') return `data-rs="block-undo" data-entry="${id}"`;
            return e.status === 'dropped' ? '' : `data-rs="block" data-st="done" data-entry="${id}"`;
        }
        if (e.action_response || !e.action) return '';
        if (e.event_type === 'fitness') {
            const f = e.fit || {}, day = String(e.id).slice(-10);
            if (f.kind === 'snack') return `data-fit-tl="snack" data-date="${day}"`;
            if (f.kind === 'walk' && f.step) return `data-fit-tl="walk" data-date="${day}" data-step="${UI.attr(f.step)}"`;
            return f.kind === 'weighin' ? `data-fit-tl="weigh" data-date="${day}" data-metric="${UI.attr(f.metric)}"` : '';
        }
        if (/^metric-\d+-/.test(String(e.id)) && e.reference) return `data-rs="metric-open" data-metric="${UI.attr(e.reference.id)}"`;
        if ('open_journal' in e.action) return 'data-go="journals"';
        if ('log_sleep' in e.action) return 'data-ui="log-sleep"';
        const key = Object.keys(e.action).find(k => Array.isArray(e.action[k]) && e.action[k].length === 2 && e.action[k].includes(true));
        return key && !Resilient.owns(e) ? `data-ui="tl-done" data-id="${UI.attr(e.id)}" data-key="${UI.attr(key)}"` : '';
    },

    itemHtml(e, { warn = false, side = '', note = '' } = {}) {
        const done = !!e.action_response || ['done', 'skipped', 'dropped'].includes(e.status);
        const tap = this.tap(e);
        const simple = tap || done || !e.action;
        const skipped = e.status === 'skipped' || e.status === 'dropped' || (e.action_response && Object.values(e.action_response).includes(false));
        const extra = [note, this.rest(e), Resilient.note(e).replace(/<[^>]+>/g, ' ').trim(), skipped ? e.status || 'skipped' : '',
                       e.group && e.group.name, e.squad && `${e.squad.emoji || ''} ${e.squad.name}`.trim()].filter(Boolean).join(' · ');
        const verb = done ? 'Undo' : 'Mark done';
        return `<div class="item ${done ? 'done' : ''}" data-id="${UI.attr(e.id)}">
            <button type="button" class="hit" ${tap || 'disabled'} ${tap ? `aria-label="${UI.attr(`${verb}: ${this.title(e)}`)}"` : ''}>
                <span class="ring ${done && !skipped ? 'on' : ''} ${warn ? 'warn' : ''} ${simple ? '' : 'dot'}"></span><span>${UI.esc(this.title(e))}${extra ? `<small>${UI.esc(extra)}</small>` : ''}</span></button>
            ${side || `<span class="when">${UI.time(e.timestamp)}</span>`}
            ${simple ? '' : Timeline.renderAction(e)}
            ${Timeline.reschedTarget === e.id ? Timeline._pickerHtml(String(e.id), 'Move') : ''}</div>`;
    },

    nowHtml(s) {
        const e = s.now;
        if (!e) {
            const g = Gamification.data;
            return `<div><h2>${s.done.length ? 'Done for today' : 'Nothing planned'}</h2><div class="lede">${s.done.length && g && g.current_streak ? `${g.current_streak} day${g.current_streak === 1 ? '' : 's'} in a row` : ''}
                ${s.done.length ? '' : 'Add a routine block or a habit and it shows up here.'}</div></div>
                <div class="acts">${s.done.length ? `<button type="button" class="btn-s" data-go="journals">Write two lines</button>` : `<button type="button" class="btn-p" data-ui="add">Add something</button>`}</div>`;
        }
        const at = new Date(e.timestamp), started = at <= new Date();
        const when = `${started ? '' : 'Next, '}${UI.time(at)}${e.ends_at ? ` to ${UI.time(e.ends_at)}` : ''}`;
        const note = [this.rest(e), Resilient.note(e).replace(/<[^>]+>/g, ' ').trim()].filter(Boolean).join(' · ');
        const tap = this.tap(e);
        const ref = e.reference || {};
        const focus = e.event_type === 'routine' || ref.model === 'Task'
            ? `<button type="button" class="btn-i" data-fp="focus-entry" data-fp-global ${ref.model === 'Task' ? `data-task="${UI.attr(ref.id)}"` : `data-entry="${UI.attr(ref.id)}" data-title="${UI.attr(this.title(e))}"`} title="Focus on this" aria-label="Focus on this">${UI.icon('timer')}</button>` : '';
        const skip = e.event_type === 'routine' && ref.id
            ? `<button type="button" class="btn-i" data-rs="block" data-st="skipped" data-entry="${UI.attr(ref.id)}" title="Skip" aria-label="Skip">${UI.icon('skip')}</button>` : '';
        const verb = { metric: 'Log it', journal: 'Write', sleep_tracker: 'Log it' }[/^metric-/.test(String(e.id)) ? 'metric' : e.event_type] || 'Mark done';
        return `<div><div class="mut">${when}${note ? ` · ${UI.esc(note)}` : ''}</div><h2>${UI.esc(this.title(e))}</h2></div>
            <div class="acts">${tap ? `<button type="button" class="btn-p" ${tap}>${verb}</button>` : Timeline.renderAction(e)}${focus}${skip}</div>`;
    },

    catchHtml(s) {
        const list = [...s.missed, ...s.late];
        if (!list.length) return '';
        const open = this.openCatch || Timeline.reschedTarget != null;
        const sub = [s.late.length && `${s.late.length} late`, s.missed.length && `${s.missed.length} missed today`].filter(Boolean).join(', ');
        const row = (e) => {
            const late = s.late.includes(e);
            const id = UI.attr(e.id), ref = e.reference || {};
            const side = late
                ? `<button type="button" class="btn-i bare" data-tl-action="resched-open" data-target="${id}" title="Move to another day" aria-label="Move ${UI.attr(this.title(e))} to another day">${UI.icon('calendar')}</button>`
                : e.event_type === 'routine' && ref.id ? `<button type="button" class="btn-i bare" data-rs="block" data-st="skipped" data-entry="${UI.attr(ref.id)}" title="Let it go" aria-label="Let ${UI.attr(this.title(e))} go">${UI.icon('close')}</button>` : '<span></span>';
            const days = Math.max(1, Math.round((Date.now() - new Date(e.timestamp)) / 864e5));
            const by = (String(e.event).match(/^overdue by ([^:]+)/i) || [])[1];
            return this.itemHtml(e, { warn: true, side, note: late ? (by ? `${by} late` : `${days} day${days === 1 ? '' : 's'} late`) : `Missed at ${UI.time(e.timestamp)}` });
        };
        return `<div class="catch"><button type="button" class="catch-head" data-ui="catch" aria-expanded="${open}"><span><b>${UI.esc(this.word('catch', list.length))}</b>
                <small>${sub}${open || list.length < 2 ? '' : '. Easiest first'}</small></span>${UI.icon('down')}</button>
            <div class="catch-list">${(open ? list : list.slice(0, 1)).map(row).join('')}</div>
            ${open ? `<div class="row-gap">${s.late.length ? `<button type="button" class="btn-s" data-ui="catch-move">Move late todos to tomorrow</button>` : ''}
                ${s.missed.length ? `<button type="button" class="btn-s" data-ui="catch-drop">Let the missed ones go</button>` : ''}</div>` : ''}</div>`;
    },

    laterHtml(s, today) {
        const rows = s.later;
        const n = s.done.length;
        return `<div class="later-head"><h2 class="t">${UI.esc(today ? this.word('later') : 'The day')}</h2>${Timeline.groupSelectHtml()}</div>
            ${rows.map(e => this.itemHtml(e)).join('') || `<div class="mut">${n || !today ? 'Nothing else' : 'Nothing planned yet'}</div>`}
            ${n ? `<button type="button" class="btn-t mut" data-ui="show-done" aria-expanded="${this.showDone}">${this.showDone ? 'Hide' : 'Show'} ${n} done</button>${this.showDone ? s.done.map(e => this.itemHtml(e)).join('') : ''}` : ''}`;
    },

    /** Missed meals, water and logs have nothing to skip on the server: letting them go is remembered here, for the day. */
    letGo(date, ids) {
        let v = {};
        try { v = JSON.parse(localStorage.getItem('mr_let_go')) || {}; } catch (e) { /* storage unavailable */ }
        const list = v.date === date ? v.ids : [];
        if (!ids) return list;
        try { localStorage.setItem('mr_let_go', JSON.stringify({ date, ids: [...new Set([...list, ...ids])] })); } catch (e) { /* storage unavailable */ }
    },

    /** Everything you missed today, let go: blocks are skipped, habits marked not done, the rest hidden. */
    async dropMissed() {
        const date = Resilient.logicalToday(), missed = this.sort().missed;
        for (const e of missed) {
            if (e.event_type === 'routine' && e.reference?.id) await apiClient.put(`board/api/day_plans/${date}/blocks/${e.reference.id}/`, { status: 'skipped' }, { silent: true });
            else if (['habit', 'todo'].includes(e.event_type) && /^\d+$/.test(String(e.id))) {
                const key = Object.keys(e.action || {}).find(k => Array.isArray(e.action[k]) && e.action[k].includes(false));
                if (key) await apiClient.put(`board/api/timeline/${e.id}/respond/`, { action_response: { [key]: false } }, { silent: true });
            }
        }
        this.letGo(Timeline.currentDate, missed.map(e => String(e.id)));
        this.openCatch = false;
        await Resilient._refresh();
    },

    // ── Squad ────────────────────────────────────────────────
    async loadSquad() {
        const b = (Squads.boards || []).find(x => x.type === 'squad' && x.status === 'active' && x.members > 1);
        if (!b) { this.squad = null; return this.render(); }
        const res = await Squads.get(`boards/${b.id}/today/`);
        this.squad = Squads.ok(res) ? { board: b, panel: res.data } : null;
        this.render();
    },
    squadHtml() {
        if (!this.squad) return `${UI.selvesHtml(4)}<a class="btn-t mut" href="#squads" data-go="squads" data-squads-entry>Do it with a friend</a>`;
        const { board, panel } = this.squad, me = AppConfig.userDetail?.user;
        const val = (m) => m.of ? m.done / m.of : m.state === 'in' ? 1 : 0;
        const rows = [...panel.members].sort((a, b) => val(b) - val(a)).slice(0, 8);
        const out = panel.can_nudge && panel.members.find(m => m.state === 'out' && !m.nudged && m.user_id !== me);
        return `<h2 class="t">${UI.esc(board.name)}${panel.started ? `, ${panel.in} of ${panel.counted} in` : ''}</h2><div class="mates">${rows.map(m => `<div class="mate">
                <span>${m.user_id === me ? 'You' : UI.esc(m.name.split(' ')[0])}</span><span class="bar ${m.user_id === me ? 'me' : ''}"><i style="width:${Math.round(100 * val(m))}%"></i></span>
                <span>${m.state === 'away' ? 'away' : m.of ? `${m.done}/${m.of}` : m.state === 'in' ? 'in' : ''}</span></div>`).join('')}</div>
            ${out ? `<button type="button" class="btn-t" data-ui="nudge" data-id="${out.user_id}">Nudge ${UI.esc(out.name.split(' ')[0])}</button>` : `<a class="btn-t mut" href="#squad/${board.id}" data-ui="open-squad" data-id="${board.id}">Open squad</a>`}`;
    },
};

UI.on({
    'day-prev': () => Timeline.navigateDate(-1),
    'day-next': () => Timeline.navigateDate(1),
    rival: (el) => {
        Today.rival = el.dataset.val;
        try { localStorage.setItem('mr_rival', Today.rival); } catch (e) { /* storage unavailable */ }
        Today.render();
    },
    catch: () => { Today.openCatch = !Today.openCatch; Timeline.reschedTarget = null; Today.render(); },
    'catch-move': (el) => { el.disabled = true; Today.openCatch = false; Timeline.snoozeAllOverdue('tomorrow'); },
    'catch-drop': (el) => { el.disabled = true; Today.dropMissed(); },
    'show-done': () => { Today.showDone = !Today.showDone; Today.render(); },
    'tl-done': (el) => Timeline.respondToggle(/^\d+$/.test(el.dataset.id) ? Number(el.dataset.id) : el.dataset.id, el.dataset.key, true),
    'log-sleep': () => openSleepModal(),
    nudge: async (el) => {
        el.disabled = true;
        const res = await Squads.send('POST', `boards/${Today.squad.board.id}/nudge/`, { user_id: Number(el.dataset.id) });
        if (!Squads.ok(res)) Squads.fail(res);
        Today.loadSquad();
    },
    'open-squad': (el, e) => { e.preventDefault(); Squads.open(Number(el.dataset.id)); },
});
