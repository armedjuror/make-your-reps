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
    showDone: true,      // done items stay in view so a wrong tap can be undone
    PEOPLE: ['accountability_habit', 'accountability_invite', 'friend_request'],
    squad: null,         // { board, panel }
    greeting: '',        // Greeting's line, the headline on today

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
    /** Names are shown with a capital, however they were typed. */
    title(e) { return UI.cap(this.named(e)); },
    named(e) {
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
        const out = { now: null, late: [], missed: [], later: [], done: [], people: [] };
        const undone = (e) => Timeline._isUndone(e);
        for (const e of all) {
            const at = new Date(e.timestamp), end = this.ends(e);
            if (this.isPeople(e)) { if (!e.action_response) out.people.push(e); }
            else if (Timeline._isOverdue(e)) out.late.push(e);
            else if (undone(e)) {
                if (!today) out.later.push(e);
                else if (e.status === 'missed' || (end ? end <= now : at <= now && e.event_type !== 'todo')) out.missed.push(e);
                else out.later.push(e);
            } else if (!e.action && !e.action_response && at > now) out.later.push(e);
            else out.done.push(e);
        }
        const gone = this.letGo(Timeline.currentDate);
        out.missed = out.missed.filter(e => new Date(e.ends_at || e.timestamp) > began && !gone.includes(String(e.id)));
        const byTime = (a, b) => new Date(a.timestamp) - new Date(b.timestamp);
        for (const list of [out.later, out.missed, out.late, out.done, out.people]) list.sort(byTime);
        if (today) {
            const running = out.later.filter(e => undone(e) && new Date(e.timestamp) <= now);
            out.now = running[running.length - 1] || out.later.find(undone) || null;
            out.later = out.later.filter(e => e !== out.now);
        }
        return out;
    },

    /** Items about other people (and decisions waiting on you) sit under the Now card, not on the timeline. */
    isPeople(e) { return this.PEOPLE.includes(e.event_type) || (e.event_type === 'text' && !String(e.id).startsWith('reminder-') && !!e.action); },

    /** When an event is over; calendar events without an end are taken to last an hour. */
    ends(e) {
        const end = e.ends_at || (e.event_type === 'meeting' && e.reference && e.reference.ends_at);
        if (end) return new Date(end);
        return e.event_type === 'meeting' ? new Date(new Date(e.timestamp).getTime() + 36e5) : null;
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
        // Until the day has arrived, say so: an empty day would read as "nothing planned"
        const waiting = !Timeline.loaded || (Timeline.loading && !Timeline.events.length);
        const home = document.getElementById('pane-home');
        home.classList.toggle('waiting', waiting);
        if (waiting) return;
        const root = document.getElementById('today-root');
        if (!root || !Timeline.currentDate) return;
        if (!root.dataset.ready) this.mount(root);
        const s = this.sort();
        const today = this.isToday();
        this.loadRace();

        DayPick.label();

        root.querySelector('[data-t="head"]').innerHTML = this.headHtml(s, today);
        root.querySelector('[data-t="rivals"]').innerHTML = this.rivalsHtml(today);
        root.querySelector('.cols').hidden = !today;
        const cal = root.querySelector('[data-t="cal"]');
        cal.hidden = today;
        cal.innerHTML = today ? '' : this.calHtml(s);
        root.querySelector('[data-t="nowcol"]').hidden = !today;
        if (today) {
            root.querySelector('[data-t="now"]').innerHTML = this.nowHtml(s);
            root.querySelector('[data-t="under"]').innerHTML = this.quickHtml(s) + this.peopleHtml(s) + this.catchHtml(s);
        }
        document.getElementById('timeline-list').innerHTML = today ? this.laterHtml(s, today) : '';
        root.querySelector('[data-t="squad"]').innerHTML = this.squadHtml();
        this.drawRace();
    },

    /** Last, once everything around it is in place: the graph takes the height that is left over. */
    drawRace() {
        const box = document.querySelector('#today-root [data-t="race"]');
        if (!box) return;
        const today = this.isToday();
        box.innerHTML = today ? this.raceHtml(today, this.raceRoom(box)) : '';
    },

    /** Height free for the graph with the Now card and its buttons still on the first screen. */
    raceRoom(box) {
        const card = document.querySelector('#today-root .now-card');
        if (!card || !card.offsetHeight) return 0;
        const end = document.querySelector('#today-root .quick') || card;
        const below = end.getBoundingClientRect().bottom - box.getBoundingClientRect().bottom;   // gap, card and buttons
        const top = box.getBoundingClientRect().top + window.scrollY;
        const bar = window.innerWidth < 700 ? 92 : 24;   // the tab bar, or some air
        return window.innerHeight - top - below - bar;
    },

    mount(root) {
        root.dataset.ready = '1';
        try { this.rival = localStorage.getItem('mr_rival'); } catch (e) { /* storage unavailable */ }
        root.innerHTML = `<div class="hd"><div><div data-t="head"></div></div><div class="rivals" role="group" aria-label="Who to race" data-t="rivals"></div></div>
            <div data-t="race"></div><div class="sq-pulse" id="sq-pulse"></div>
            <div data-t="cal" hidden></div>
            <div class="cols"><div class="side now-col" data-t="nowcol"><section class="now-card" aria-label="Now" data-t="now"></section><div class="under" data-t="under"></div></div>
                <section class="side" aria-label="Your day"><div class="timeline-list" id="timeline-list"></div></section>
                <section class="slim" aria-label="Squad today" data-t="squad"></section></div>`;
        if (typeof Greeting !== 'undefined') Greeting.schedule();   // fill the message line once it exists
        if (typeof Squads !== 'undefined') Squads.renderPulse();
    },

    headHtml(s, today) {
        let be = '', line;
        if (!today) {
            const past = Timeline.currentDate < Resilient.logicalToday();
            be = UI.date(Timeline.currentDate, { weekday: 'long' });
            line = past ? 'Is in the books' : 'Is still yours';
        } else {
            // Greeting's message is the headline: it names the habit and identity when it nudges one
            line = `<span id="greeting-text" aria-live="polite">${this.greeting || UI.esc(Greeting.base(new Date(), Greeting.name()))}</span>`;
        }
        const back = today ? '' : ' <button type="button" class="btn-t dc-back" data-ui="day-today">Back to today</button>';
        return `<h1 class="h">${be ? `<span class="be">${be}</span><br>` : ''}${line}</h1><div class="goal">${this.goalHtml(s, today)}${back}</div>`;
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

    /* A line on the chart is [[minute, value so far]]: the productivity score out of 10, or a count of items */
    counts(points, step = 1) { return points.map((m, i) => [m, (i + 1) * step]); },
    series(day) { return day.score || this.counts(day.points); },   // an older server sends no score
    valueAt(line, minute) { return line.reduce((v, [m, x]) => (m <= minute ? x : v), 0); },
    final(line) { return line.length ? line[line.length - 1][1] : 0; },
    mineFor(rv) { return rv && rv.key === 'squad' && !rv.scored ? this.counts(rv.mine || this.race.points) : this.series(this.race); },

    /** The day being raced: { key, name, say, end, line, scored, mine }. */
    rivals() {
        const r = this.race;
        if (!r) return [];
        const out = [];
        if (r.last) {
            const back = Math.round((new Date(r.date + 'T12:00') - new Date(r.last.date + 'T12:00')) / 864e5);
            const day = back === 1 ? 'Yesterday' : `Last ${UI.date(r.last.date, { weekday: 'long' })}`;
            const say = back === 1 ? 'yesterday' : day.replace('Last', 'last');
            out.push({ key: 'last', name: day, say, line: this.series(r.last), scored: !!r.last.score, end: (n) => `${day} ended on ${n}` });
        }
        if (r.best && (!r.last || r.best.date !== r.last.date)) {
            out.push({ key: 'best', name: 'My best day', say: 'your best day', line: this.series(r.best), scored: !!r.best.score,
                       end: (n) => `${UI.date(r.best.date, { day: 'numeric', month: 'short' })} ${r.best.score ? `scored ${n} of 10` : `reached ${n}`}` });
        }
        if (r.squad) out.push({ key: 'squad', name: 'Squad average', say: r.squad.name, line: r.squad.score || this.counts(r.squad.points, r.squad.step), scored: !!r.squad.score, mine: r.squad.mine,
                                end: (n) => `${r.squad.name} usually ${r.squad.score ? `scores ${n} of 10` : `reaches ${n}`}` });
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
            const n = this.race ? this.final(this.series(this.race)) : 0;
            const done = this.race && this.race.score ? `${n} of 10` : `${n} rep${n === 1 ? '' : 's'}`;
            return n ? `<b>${done}.</b>` : left ? `${left} planned` : '';
        }
        if (!r && this.race) return `<b>Day one.</b> Every rep today is one to beat next ${UI.date(Timeline.currentDate, { weekday: 'long' })}`;
        if (!r) return '';
        const mine = this.mineFor(r), n = this.round(this.final(mine)), at = this.nowMinute();
        const then = this.round(this.valueAt(r.line, at)), total = this.round(this.final(r.line));
        const diff = this.round(n - then);
        const race = diff > 0 ? `${diff} ahead of ${UI.esc(r.say)}` : diff < 0 ? `${-diff} behind ${UI.esc(r.say)}` : `Level with ${UI.esc(r.say)}`;
        const mode = Resilient.day && Resilient.day.mode, need = Math.floor(total) + 1 - n;
        const goal = mode && mode !== 'normal' && left ? `${UI.cap(mode)} day. ${left} to go`
            : n > total ? 'You beat it' : !left ? 'Nothing left to do'
            : diff < -2 ? 'Switch to Light and aim smaller'
            : !r.scored && (need <= left || r.key === 'squad') ? `${need} more to beat it` : `${left} to go today`;
        return `<b>${race}.</b> ${goal}`;
    },

    raceHtml(today, room = 0) {
        const r = this.race, rv = today ? this.rivalNow() : null;
        if (!r || (!rv && !this.series(r).length)) return '';
        const mine = this.mineFor(rv), n = this.round(this.final(mine));
        const scored = rv ? rv.scored : !!r.score;
        const mineAt = mine.map(p => p[0]), theirs = rv ? rv.line.map(p => p[0]) : [];
        const last = Math.max(23 * 60, ...mineAt, ...theirs);
        const from = Math.min(5 * 60, ...mineAt, ...theirs, today ? this.nowMinute() : 9999);
        const until = today ? Math.max(this.nowMinute(), mineAt[mineAt.length - 1] || 0) : last;
        const total = rv ? this.final(rv.line) : 0;
        const top = scored ? 10 : Math.max(n, total, 3);
        const name = rv ? rv.name : '';
        const label = `${scored ? `Your score is ${n} of 10` : `You have done ${n} rep${n === 1 ? '' : 's'}`}${today ? ' so far' : ''}.${rv ? ` ${rv.end(this.round(total))}.` : ''}`;
        const draw = (w, h, base, unit, pad, dot, hours, size, cls) => {
            const X = (m) => pad + (m - from) / (last - from) * (w - pad - dot), U = Math.min(scored ? Infinity : unit, (base - (rv ? size * 2.2 : dot)) / top), Y = (v) => base - v * U;
            const path = (line, end) => `M${X(from).toFixed(1)} ${base}` + line.map(([m, v], i) => ` L${X(m).toFixed(1)} ${Y(i ? line[i - 1][1] : 0).toFixed(1)} L${X(m).toFixed(1)} ${Y(v).toFixed(1)}`).join('')
                + ` L${X(end).toFixed(1)} ${Y(this.final(line)).toFixed(1)}`;
            const my = Math.min(Y(n), base - dot - 2);
            const ticks = hours.filter(x => x * 60 > from && x * 60 < last - 20).map(x => `<text x="${X(x * 60).toFixed(1)}" y="${h - 8}" font-size="${size}" text-anchor="middle">${x === 12 ? '12 pm' : x < 12 ? `${x} am` : `${x - 12} pm`}</text>`).join('');
            return `<svg class="race ${cls}" role="img" aria-label="${UI.attr(label)}" viewBox="0 0 ${w} ${h}"><line class="base" x1="0" y1="${base}" x2="${w}" y2="${base}"/>${ticks}
                ${rv ? `<path class="rv" d="${path(rv.line, last)}"/><text class="end" x="${w - dot}" y="${(Y(total) - 12).toFixed(1)}" font-size="${size + 1}" text-anchor="end">${UI.esc(rv.end(this.round(total)))}</text>` : ''}
                <path class="me" d="${path(mine, until)}"/><circle class="dot" cx="${X(until).toFixed(1)}" cy="${my.toFixed(1)}" r="${dot}"/>
                <text class="n" x="${X(until).toFixed(1)}" y="${(my + dot * .35).toFixed(1)}" font-size="${String(n).length > 2 ? dot * .8 : dot}" text-anchor="middle">${n}</text></svg>`;
        };
        // At least these heights; taller when the screen has room to spare
        const wide = document.getElementById('today-root').clientWidth || 1100;
        const tall = Math.round(Math.max(96, Math.min(250, window.innerHeight * .42 - 100), Math.min(420, room)));
        const short = Math.round(Math.max(84, Math.min(176, window.innerHeight * .5 - 290), Math.min(260, room * 350 / wide)));
        return draw(wide, tall, tall - 30, Math.max(19, tall / 9), 20, Math.min(20, tall / 8), [6, 9, 12, 15, 18, 21], 14, '')
            + draw(350, short, short - 30, Math.max(13.5, short / 9), 4, 16, [7, 12, 17, 22], 14, 's');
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
        if (this.isPeople(e)) return '';   // they have their own buttons
        // A meeting is done once joined, or ticked by hand; either can be undone
        if (e.event_type === 'meeting') return !/^\d+$/.test(String(e.id)) ? '' : e.action_response ? `data-ui="tl-undo" data-id="${e.id}"` : `data-ui="tl-done" data-id="${e.id}" data-key="mark_done"`;
        if (e.action_response) return ['habit', 'todo'].includes(e.event_type) && 'mark_done' in e.action_response && /^\d+$/.test(String(e.id))
            ? `data-ui="tl-undo" data-id="${e.id}"` : '';
        if (!e.action) return '';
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

    joinUrl(e) {
        const url = e.event_type === 'meeting' && e.action && e.action.join;
        return /^https?:\/\//i.test(url || '') ? url : '';
    },

    joinBtn(e, cls) { return `<a class="${cls}" href="${UI.attr(this.joinUrl(e))}" target="_blank" rel="noopener" data-join="${UI.attr(e.id)}">Join</a>`; },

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
            ${done && tap ? `<button type="button" class="btn-t" ${tap} aria-label="${UI.attr(`Undo: ${this.title(e)}`)}">Undo</button>` : ''}
            ${this.joinUrl(e) && this.ends(e) > new Date() ? `<div class="timeline-actions">${this.joinBtn(e, 'btn-s')}</div>` : ''}
            ${!done && this.workout(e) ? `<div class="timeline-actions">${this.workoutBtn(e.fit_workout.id.slice(-10), e.fit_workout.fit.status, 'btn-s')}</div>` : ''}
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
        const main = this.workout(e)
            ? this.workoutBtn(e.fit_workout.id.slice(-10), e.fit_workout.fit.status, 'btn-p') + (tap ? `<button type="button" class="btn-s" ${tap}>${verb}</button>` : '')
            : this.joinUrl(e) ? this.joinBtn(e, 'btn-p') + (tap ? `<button type="button" class="btn-s" ${tap}>${verb}</button>` : '')
            : tap ? `<button type="button" class="btn-p" ${tap}>${verb}</button>` : Timeline.renderAction(e);
        return `<div><div class="mut">${when}${note ? ` · ${UI.esc(note)}` : ''}</div><h2>${UI.esc(this.title(e))}</h2></div>
            <div class="acts">${main}${focus}${skip}</div>`;
    },

    /** A routine block that carries today's workout, still to be done. */
    workout(e) { return this.isToday() && e.fit_workout && !e.fit_workout.action_response; },
    workoutBtn(date, status, cls) {
        return `<button type="button" class="${cls}" data-fit-tl="start" data-date="${UI.attr(date)}">${status === 'in_progress' ? 'Resume workout' : 'Start workout'}</button>`;
    },

    /** The day's one-tap actions in one row of icons: the workout, meals, water, last night's sleep. */
    quickHtml(s) {
        const q = Timeline.quick;
        if (!q) return '';
        const btn = (kind, icon, label) => `<button type="button" class="btn-i" data-ui="quick-log" data-kind="${kind}" title="${label}" aria-label="${label}">${UI.icon(icon)}</button>`;
        // A workout carried by a block that isn't on the Now card still starts from here
        const block = !q.workout && Timeline.visible().find(e => e !== s.now && this.workout(e));
        const w = q.workout || (block && { date: block.fit_workout.id.slice(-10), status: block.fit_workout.fit.status });
        const start = w && (w.status === 'in_progress' ? 'Resume workout' : 'Start workout');
        const html = [w && `<button type="button" class="btn-i go-fit" data-fit-tl="start" data-date="${UI.attr(w.date)}" title="${start}" aria-label="${start}">${UI.icon('fitness')}</button>`,
            (q.protein || q.kcal) && btn('meal', 'meal', 'Log meal'), q.water && btn('water', 'water', 'Log water'),
            q.sleep && !q.sleep.logged && btn('sleep', 'sleep', 'Log sleep')].filter(Boolean).join('');
        return html ? `<div class="quick">${html}</div>` : '';
    },

    peopleHtml(s) {
        return s.people.length ? `<div class="people"><h2 class="t">Your people</h2>${s.people.map(e => this.itemHtml(e)).join('')}</div>` : '';
    },

    catchHtml(s) {
        // Today's by the time they were due, then late todos with the longest overdue first
        const age = (e) => { const m = String(e.event).match(/^overdue by (\d+) (\w)/i); return m ? Number(m[1]) * ({ w: 7, m: 30, y: 365 }[m[2].toLowerCase()] || 1) : 0; };
        const list = [...s.missed, ...[...s.late].sort((a, b) => age(b) - age(a))];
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
                <small>${sub}</small></span>${UI.icon('down')}</button>
            <div class="catch-list">${open ? list.map(row).join('') : ''}</div>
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

    /** A day other than today, laid out by the hour like a calendar. */
    calHtml(s) {
        const date = Timeline.currentDate, future = date > Resilient.logicalToday();
        const zero = new Date(`${date}T00:00:00`), mins = (d) => Math.round((new Date(d) - zero) / 60000);
        const events = [...new Set([...s.missed, ...s.later, ...s.done, ...s.late, ...s.people])];
        const untimed = events.filter(e => Timeline._isOverdue(e) || this.isPeople(e));
        const HOUR_PX = 48, SHORTEST = 34;   // a block is never too small to read or tap
        const items = events.filter(e => !untimed.includes(e)).map(e => {
            const from = mins(e.timestamp), end = this.ends(e);
            const to = end ? mins(end) : from + 30;
            return { e, from, to: Math.max(to, from + SHORTEST / HOUR_PX * 60) };
        }).sort((a, b) => a.from - b.from || b.to - a.to);
        // Events that overlap share the width: each takes the first free lane in its cluster
        let cluster = [], lanes = [], reach = -Infinity;
        const close = () => cluster.forEach(i => { i.of = lanes.length; });
        for (const i of items) {
            if (i.from >= reach) { close(); cluster = []; lanes = []; }
            let n = lanes.findIndex(t => t <= i.from);
            if (n < 0) n = lanes.length;
            lanes[n] = i.to; i.lane = n; cluster.push(i); reach = Math.max(reach, i.to);
        }
        close();
        const first = Math.max(0, Math.floor(Math.min(8 * 60, ...items.map(i => i.from)) / 60));
        const last = Math.min(28, Math.ceil(Math.max(20 * 60, ...items.map(i => i.to)) / 60));
        const y = (m) => (Math.min(m, last * 60) / 60 - first) * HOUR_PX;
        const clock = (h) => UI.time(new Date(zero.getTime() + h * 36e5)).replace(':00', '');
        const hours = Array.from({ length: last - first + 1 }, (_, n) => `<div class="dc-hour" style="top:${n * HOUR_PX}px"><span>${clock(first + n)}</span></div>`).join('');
        const block = (e, style) => {
            const done = !!e.action_response || e.status === 'done';
            const skipped = e.status === 'skipped' || e.status === 'dropped' || (e.action_response && Object.values(e.action_response).includes(false));
            const tap = future || e.event_type === 'routine' ? '' : this.tap(e);   // the server only takes routine ticks for today; nothing ahead can be ticked
            const label = `${done ? 'Undo' : 'Mark done'}: ${this.title(e)}`;
            const join = this.joinUrl(e) && this.ends(e) > new Date() ? this.joinBtn(e, 'dc-join') : '';
            return `<div class="dc-ev ${done ? 'done' : ''} ${skipped ? 'skipped' : ''}" data-id="${UI.attr(e.id)}" ${style}>
                <button type="button" class="dc-hit" ${tap || 'disabled'} ${tap ? `aria-label="${UI.attr(label)}" title="${UI.attr(label)}"` : ''}>
                    ${done && !skipped ? '<span aria-hidden="true">&#10003;</span> ' : ''}${UI.esc(this.title(e))} <small>${UI.time(e.timestamp)}</small></button>${join}</div>`;
        };
        const blocks = items.map(i => block(i.e, `style="top:${y(i.from)}px;height:${Math.max(SHORTEST, y(i.to) - y(i.from)) - 2}px;left:${100 * i.lane / i.of}%;width:${100 / i.of}%"`)).join('');
        const chips = untimed.map(e => block(e, '')).join('');
        return `<div class="dc">
            <div class="row-gap">${Timeline.groupSelectHtml()}</div>
            ${chips ? `<div class="dc-all" aria-label="Any time">${chips}</div>` : ''}
            ${items.length ? `<div class="dc-grid" style="height:${(last - first) * HOUR_PX}px">${hours}<div class="dc-lane">${blocks}</div></div>` : chips ? '' : `<div class="mut">Nothing ${future ? 'planned' : 'recorded'} for this day</div>`}</div>`;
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

/** The water and meal sheets: a few taps for the usual amounts, a box for the rest, undo for mistakes. */
const QuickLog = {
    STEPS: { ml: [250, 500], l: [0.25, 0.5], glass: [1, 2], glasses: [1, 2], g: [10, 20, 30], kcal: [100, 250, 500] },

    open(kind) {
        const q = Timeline.quick || {};
        if (kind === 'sleep') return Resilient.metricDialog(q.sleep.id);
        const keys = (kind === 'water' ? ['water'] : ['protein', 'kcal']).filter(k => q[k]);
        if (!keys.length) return;
        const name = { water: 'Water', protein: 'Protein', kcal: 'Calories' };
        const el = Resilient.dialog(kind === 'water' ? 'Log water' : 'Log a meal', keys.map(k => `<section class="qlog" data-key="${k}">
                <div class="qlog-head"><b>${name[k]}</b><span class="mut" data-total></span></div>
                <div class="qlog-row">${(this.STEPS[q[k].unit.toLowerCase()] || this.STEPS[k === 'protein' ? 'g' : k] || [1, 2]).map(v => `<button type="button" class="btn-s" data-add="${v}">+${v} ${UI.esc(q[k].unit)}</button>`).join('')}</div>
                <div class="qlog-row"><input type="number" class="form-control" min="0" step="any" inputmode="decimal" placeholder="Other amount" aria-label="${name[k]} amount in ${UI.esc(q[k].unit)}">
                    <button type="button" class="btn-s" data-add="custom">Add</button>
                    <button type="button" class="btn-t mut" data-undo>Undo last</button></div></section>`).join(''),
            [{ label: 'Done', primary: true }], kind === 'water' ? 'fa-tint' : 'fa-utensils');
        const totals = () => el.querySelectorAll('.qlog').forEach(box => {
            const m = (Timeline.quick || {})[box.dataset.key];
            if (!m) return;
            const n = (v) => Math.round(v * 100) / 100;
            box.querySelector('[data-total]').textContent = `${n(m.value)}${m.target ? ` of ${n(m.target)}` : ''} ${m.unit} today`;
            box.querySelector('[data-undo]').disabled = !(m.value > 0);
        });
        totals();
        el.addEventListener('click', async (ev) => {
            const btn = ev.target.closest('[data-add], [data-undo]');
            if (!btn) return;
            const box = btn.closest('.qlog'), m = (Timeline.quick || {})[box.dataset.key], input = box.querySelector('input');
            const value = btn.dataset.add === 'custom' ? Number(input.value) : Number(btn.dataset.add);
            if (btn.hasAttribute('data-add') && !(value > 0)) return input.focus();
            btn.disabled = true;
            if (btn.hasAttribute('data-undo')) await Resilient.undoMetric(m.id);
            else { await Resilient.logMetric(m.id, value); input.value = ''; }
            btn.disabled = false;
            totals();
        });
    },
};

UI.on({
    'day-pick': () => DayPick.toggle(),
    'day-today': () => Timeline.goTo(Resilient.logicalToday()),
    rival: (el) => {
        Today.rival = el.dataset.val;
        try { localStorage.setItem('mr_rival', Today.rival); } catch (e) { /* storage unavailable */ }
        Today.render();
    },
    catch: () => { Today.openCatch = !Today.openCatch; Timeline.reschedTarget = null; Today.render(); },
    'catch-move': (el) => { el.disabled = true; Today.openCatch = false; Timeline.snoozeAllOverdue('tomorrow'); },
    'catch-drop': (el) => { el.disabled = true; Today.dropMissed(); },
    'show-done': () => { Today.showDone = !Today.showDone; Today.render(); },
    'tl-undo': (el) => { el.disabled = true; Timeline.unrespond(Number(el.dataset.id)); },
    'quick-log': (el) => QuickLog.open(el.dataset.kind),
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

// Joining a call counts as attending it. The link opens as usual.
document.addEventListener('click', (ev) => {
    const a = ev.target.closest('a[data-join]');
    if (!a) return;
    const e = Timeline.events.find(x => String(x.id) === a.dataset.join);
    if (e && !e.action_response && /^\d+$/.test(String(e.id))) Timeline.respondToggle(Number(e.id), 'mark_done', true);
});

/** The date in the header: a month to pick a day from. The server keeps 30 days back and plans 3 ahead. */
const DayPick = {
    month: null,   // first day of the month on show

    label() {
        const el = document.getElementById('day-pick');
        if (!el || !Timeline.currentDate) return;
        const text = UI.date(Timeline.currentDate, window.innerWidth < 700 ? { weekday: 'short', day: 'numeric', month: 'short' } : undefined);
        el.innerHTML = `${UI.icon('calendar')}<span>${text}</span>`;
    },

    min() { return UI.addDays(Resilient.logicalToday(), -30); },

    toggle() { if (document.getElementById('daypick')) return this.close(); this.open(); },

    open() {
        const btn = document.getElementById('day-pick');
        const box = document.body.appendChild(document.createElement('div'));
        box.id = 'daypick';
        box.className = 'daypick';
        box.setAttribute('role', 'dialog');
        box.setAttribute('aria-label', 'Choose a day');
        this.month = `${Timeline.currentDate.slice(0, 7)}-01`;
        this.draw();
        const r = btn.getBoundingClientRect();
        box.style.top = `${r.bottom + window.scrollY + 8}px`;
        box.style.left = `${Math.max(12, Math.min(r.left, window.innerWidth - box.offsetWidth - 12))}px`;
        btn.setAttribute('aria-expanded', 'true');
        box.addEventListener('click', (e) => {
            e.stopPropagation();
            const step = e.target.closest('[data-step]'), day = e.target.closest('[data-date]');
            if (step) {
                const d = new Date(`${this.month}T12:00:00`);
                d.setMonth(d.getMonth() + Number(step.dataset.step));
                this.month = `${getDate(d).slice(0, 7)}-01`;
                return this.draw();
            }
            if (day) { this.close(); Timeline.goTo(day.dataset.date); }
        });
        (box.querySelector('.on') || box.querySelector('button')).focus();
        this._out = (e) => { if (!box.contains(e.target) && !btn.contains(e.target)) this.close(); };
        this._esc = (e) => { if (e.key === 'Escape') { this.close(); btn.focus(); } };
        document.addEventListener('click', this._out, true);
        document.addEventListener('keydown', this._esc);
    },

    close() {
        document.getElementById('daypick')?.remove();
        document.getElementById('day-pick')?.setAttribute('aria-expanded', 'false');
        document.removeEventListener('click', this._out, true);
        document.removeEventListener('keydown', this._esc);
    },

    draw() {
        const box = document.getElementById('daypick');
        const [y, m] = this.month.split('-').map(Number);
        const min = this.min(), max = Timeline._maxDate(), today = Resilient.logicalToday();
        const lead = (new Date(y, m - 1, 1).getDay() + 6) % 7, days = new Date(y, m, 0).getDate();
        let grid = ['M', 'T', 'W', 'T', 'F', 'S', 'S'].map(d => `<i aria-hidden="true">${d}</i>`).join('') + '<span></span>'.repeat(lead);
        for (let i = 1; i <= days; i++) {
            const d = `${y}-${String(m).padStart(2, '0')}-${String(i).padStart(2, '0')}`;
            grid += `<button type="button" class="${d === Timeline.currentDate ? 'on' : ''} ${d === today ? 'now' : ''}" data-date="${d}" ${d < min || d > max ? 'disabled' : ''} aria-label="${UI.date(d)}">${i}</button>`;
        }
        box.innerHTML = `<div class="dp-head"><button type="button" class="btn-i bare" data-step="-1" aria-label="Earlier month" ${this.month <= min ? 'disabled' : ''}>${UI.icon('left')}</button>
            <b>${UI.date(this.month, { month: 'long', year: 'numeric' })}</b>
            <button type="button" class="btn-i bare" data-step="1" aria-label="Later month" ${this.month.slice(0, 7) >= max.slice(0, 7) ? 'disabled' : ''}>${UI.icon('right')}</button></div>
            <div class="jcal">${grid}</div>
            <button type="button" class="btn-s" data-date="${today}">Today</button>`;
    },
};
