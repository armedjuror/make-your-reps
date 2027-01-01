/**
 * setup.js — First days: the setup a new account walks through, the guided tour of
 * Today, and the one-time tip on each other page.
 * Identical in the web app and the extension (no inline handlers).
 */
const Setup = {
    STEPS: 8,
    // rep, a smaller or different one, minutes, and from when: 0 = midnight, 1 = bedtime, 2 = waking up
    WHO: {
        'A reader': ['Read one page', 'Read for two minutes', -45, 1],
        'A writer': ['Write two lines', 'Write one sentence', -30, 1],
        'An active person': ['Walk for 10 minutes', 'Walk to the gate and back', 810, 0],
        'A calm person': ['Breathe for two minutes', 'Sit still for one minute', 10, 2],
        'An early riser': ['Drink water on waking', 'Open the curtains', 5, 2],
        'A healthy eater': ['Eat one fruit', 'Fill half the plate with vegetables', 780, 0],
        'A learner': ['Learn for 10 minutes', 'Watch one short lesson', 1140, 0],
        'A strong person': ['Do one push-up', 'Stretch for five minutes', 15, 2],
    },
    PACE: [['trying', 'Just trying it', 'No pressure while you look around'], ['steady', 'Steady', 'Any day you show up counts'],
        ['all_in', 'All in', 'A day counts when every essential and anchor is done']],
    TRACK: [
        { name: 'Water', hint: '3 litres a day', unit: 'l', kind: 'additive', direction: 'at_least', target: 3, quick_steps: [0.25, 0.5] },
        { name: 'Coffee', hint: 'At most 3 cups', unit: 'cups', kind: 'counter', direction: 'at_most', target: 3, quick_steps: [1] },
        { name: 'Screen time', hint: 'At most 2 hours', unit: 'min', kind: 'additive', direction: 'at_most', target: 120, quick_steps: [15, 30] },
        { name: 'Steps', hint: '8,000 a day', unit: 'steps', kind: 'single', direction: 'at_least', target: 8000, quick_steps: [] },
        { name: 'Pages read', hint: '10 a day', unit: 'pages', kind: 'additive', direction: 'at_least', target: 10, quick_steps: [1, 5, 10] },
        { name: 'Workouts', hint: '1 a day', unit: '', kind: 'counter', direction: 'at_least', target: 1, quick_steps: [1] },
        { name: 'Mood', hint: 'Out of 5', unit: '/5', kind: 'single', direction: 'at_least', target: 3, quick_steps: [] },
    ],
    DAYS: ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'],

    start() {
        if (this.el) return;
        this.s = { i: 0, who: [], extra: [], text: {}, wake: '06:00', bed: '22:30', from: '09:00', to: '17:00', off: [5, 6], pace: 'steady', track: ['Water'], more: [], did: false, nudge: false };
        this.el = document.createElement('div');
        this.el.className = 'start';
        this.el.setAttribute('role', 'dialog');
        this.el.setAttribute('aria-modal', 'true');
        this.el.setAttribute('aria-label', 'Set up Make Your Reps');
        document.body.appendChild(this.el);
        document.body.classList.add('starting');
        this.el.addEventListener('click', (e) => { const b = e.target.closest('[data-st]'); if (b) this.act(b.dataset.st, b.dataset.v, b); });
        this.el.addEventListener('input', (e) => this.type(e.target));
        this.el.addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target.matches('[data-own]')) { e.preventDefault(); this.own(); } });
        this.render(true);
    },
    close() {
        this.el?.remove();
        this.el = null;
        document.body.classList.remove('starting');
    },

    // ── Times ────────────────────────────────────────────────
    min(t) { const [h, m] = (t || '0:0').split(':').map(Number); return h * 60 + m; },
    hhmm(n) { const x = (n + 2880) % 1440; return `${String(Math.floor(x / 60)).padStart(2, '0')}:${String(x % 60).padStart(2, '0')}`; },
    info(w) { return this.WHO[w] || ['Spend two minutes on it', 'Do the smallest part', 1140, 0]; },
    rep(w) { const t = this.s.text[w]; return t == null ? this.info(w)[0] : t; },
    at(w) { const k = this.info(w), from = k[3] === 1 ? this.min(this.s.bed) : k[3] === 2 ? this.min(this.s.wake) : 0; return this.hhmm(from + k[2]); },
    low(w) { return w.charAt(0).toLowerCase() + w.slice(1); },

    // ── Drawing ──────────────────────────────────────────────
    titles() {
        const s = this.s, f = s.who[0], who = f ? UI.esc(this.low(f)) : '';
        return [
            ['Who do you want', 'to become?', 'Pick up to three. Every rep you do is a vote for that person'],
            ['One small rep', 'for each', 'Small enough for your worst day. You can grow it later'],
            ['The shape of', 'your day', 'Your routine and reminders fit around this'],
            ['What is a', 'good day?', 'You can change this any time'],
            ['Anything', 'to count?', 'Something you lose track of. Counting it for a while shows the pattern'],
            ['Pick', 'your look', 'Same app, different feel. Tap one to try it on'],
            [`Be ${who}`, UI.esc(f ? this.rep(f) : ''), 'Your first rep is right now'],
            s.did ? ['Day one', `You are ${who}`, 'One rep done. Tomorrow you only have to do it again'] : ['See you at', UI.clock(f ? this.at(f) : s.wake), 'You are all set. Your first rep is waiting there'],
        ][s.i];
    },
    pick(act, v, title, hint, on, cls = '') {
        return `<button type="button" class="st-pick ${cls}" data-st="${act}" data-v="${UI.attr(v)}" aria-pressed="${on}"><b>${UI.esc(title)}</b>${hint ? `<small>${UI.esc(hint)}</small>` : ''}</button>`;
    },
    ownHtml(label) { return `<div class="st-own"><input class="in-u" type="text" data-own maxlength="40" aria-label="${label}" placeholder="${label}" autocomplete="off"><button type="button" class="btn-s" data-st="own">Add</button></div>`; },

    body() {
        const s = this.s;
        switch (s.i) {
            case 0: return `<div class="st-grid three">${[...Object.keys(this.WHO), ...s.extra].map(w => this.pick('who', w, w, '', s.who.includes(w))).join('')}</div>${this.ownHtml('Someone else: a gardener')}`;
            case 1: return s.who.map(w => {
                const k = this.info(w), alt = this.rep(w) === k[1] ? k[0] : k[1];
                return `<div class="st-rep"><div><b>${UI.esc(w)}</b><span>${UI.clock(this.at(w))}</span></div>
                    <input type="text" data-rep="${UI.attr(w)}" maxlength="120" value="${UI.attr(this.rep(w))}" aria-label="Small rep for ${UI.attr(this.low(w))}">
                    <button type="button" class="btn-t mut" data-st="swap" data-v="${UI.attr(w)}">Or: ${UI.esc(this.low(alt))}</button></div>`;
            }).join('');
            case 2: return `<div data-strip>${this.stripHtml()}</div><div class="st-times">${[['wake', 'I wake up at'], ['bed', 'I go to sleep at'], ['from', 'I work from'], ['to', 'until']].map(([k, l]) =>
                    `<label>${l}<input class="in-u" type="time" data-time="${k}" value="${s[k]}"></label>`).join('')}</div>
                <div><b id="st-off">My days off</b><div class="st-week" role="group" aria-labelledby="st-off">${this.DAYS.map((d, i) => `<button type="button" class="st-pick" data-st="off" data-v="${i}" aria-label="${d}" aria-pressed="${s.off.includes(i)}"><b>${d[0]}</b></button>`).join('')}</div></div>`;
            case 3: return `<div class="st-grid one">${this.PACE.map(([v, t, h]) => this.pick('pace', v, t, h, s.pace === v)).join('')}</div>
                <p class="mut">Hard day? Switch it to Light or Disrupted. You do fewer reps and your streak still counts.</p>`;
            case 4: return `<div class="st-grid">${this.TRACK.map(t => this.pick('track', t.name, t.name, t.hint, s.track.includes(t.name))).join('')}${s.more.map(t => this.pick('track', t, t, 'Just count it', s.track.includes(t))).join('')}</div>
                ${this.ownHtml('Something else: push-ups')}<p class="mut">Sleep and slips are already there</p>`;
            case 5: return `<div class="st-looks">${Theme.all.map(t => { const [bg, fg, ac] = Theme.swatch[t]; return `<button type="button" class="theme-swatch" data-st="look" data-v="${t}" aria-pressed="${Theme.current() === t}" style="--tb:${bg};--tf:${fg};--ta:${ac}"><b>${Theme.about[t][0]}</b></button>`; }).join('')}</div>`;
            case 6: return `<div class="card-u st-card"><b>Step away, do it, and come back. Two minutes is plenty.</b><button type="button" class="btn-p" data-st="did">I did it</button>
                <button type="button" class="btn-t" data-st="later">Remind me at ${UI.clock(this.at(s.who[0]))}</button></div>`;
            case 7: return `<div class="st-seven" role="img" aria-label="${s.did ? '1 of 7 days done' : 'Seven days, none done yet'}">${[0, 1, 2, 3, 4, 5, 6].map(n => `<i class="${!n && s.did ? 'on' : ''}">${!n && s.did ? '1' : ''}</i>`).join('')}</div>
                ${this.canAsk() || s.nudge ? `<div class="card-u st-nudge"><span><b>${s.nudge ? 'Reminders are on' : `Want a nudge at ${UI.clock(s.who[0] ? this.at(s.who[0]) : s.wake)}?`}</b><small>${s.nudge ? 'Quiet them any time in Settings, then Alerts' : 'You can turn it off any time'}</small></span>
                    ${s.nudge ? '' : '<button type="button" class="btn-s" data-st="nudge">Turn on</button>'}</div>` : ''}
                <button type="button" class="btn-p" data-st="tour">Show me around</button><button type="button" class="btn-t" data-st="go">Go to today</button>`;
        }
    },
    canAsk() { return 'Notification' in window && Notification.permission === 'default'; },

    stripHtml() {
        const s = this.s, pc = (n) => `${(n / 14.4).toFixed(2)}%`, a = this.min(s.wake), b = this.min(s.bed), w = this.min(s.from), x = this.min(s.to);
        return `<div class="st-strip" role="img" aria-label="Your day from waking up to sleep, with work and your reps marked"><i class="up" style="left:${pc(a)};width:${pc(Math.max(0, (b > a ? b : 1440) - a))}"></i>
            <i class="work" style="left:${pc(w)};width:${pc(Math.max(0, x - w))}"></i>${s.who.map(k => `<i class="rep" style="left:${pc(this.min(this.at(k)))}"></i>`).join('')}</div>
            <p class="mut">The bright marks are your reps, the grey block is work</p>`;
    },

    render(moved) {
        const s = this.s, [a, b, sub] = this.titles(), asks = s.i < 6, none = s.i === 0 && !s.who.length;
        const next = none ? 'Pick at least one' : s.i === 4 && !s.track.length ? 'Nothing for now' : s.i === 5 ? `Use ${Theme.about[Theme.current()][0]}` : 'Next';
        const top = moved ? 0 : this.el.querySelector('.st-main')?.scrollTop || 0;
        this.el.innerHTML = `<div class="st-top">${s.i > 0 && asks ? `<button type="button" class="btn-i bare" data-st="back" aria-label="Back" title="Back">${UI.icon('left')}</button>` : ''}
                <span class="bar me" role="progressbar" aria-label="Step ${s.i + 1} of ${this.STEPS}" aria-valuemin="1" aria-valuemax="${this.STEPS}" aria-valuenow="${s.i + 1}"><i style="width:${(s.i + 1) / this.STEPS * 100}%"></i></span>
                ${asks ? '<button type="button" class="btn-t" data-st="skip">Skip</button>' : ''}</div>
            <div class="st-main ${moved ? 'in' : ''}"><div class="st-side"><h1 class="h" tabindex="-1">${a}<br><span class="be">${b}</span></h1><div class="lede">${sub}</div></div><div class="st-body">${this.body()}</div></div>
            ${asks ? `<div class="st-foot"><span class="st-err" role="alert"></span><button type="button" class="btn-p" data-st="next" ${none ? 'disabled' : ''}>${next}</button></div>` : ''}`;
        if (moved) this.el.querySelector('h1').focus({ preventScroll: true });
        else this.el.querySelector('.st-main').scrollTop = top;
    },

    // ── Answers ──────────────────────────────────────────────
    type(t) {
        if (t.dataset.rep) this.s.text[t.dataset.rep] = t.value;
        else if (t.dataset.time) { this.s[t.dataset.time] = t.value; this.el.querySelector('[data-strip]').innerHTML = this.stripHtml(); }
    },
    flip(list, v) { return list.includes(v) ? list.filter(x => x !== v) : [...list, v]; },
    own() {
        const input = this.el.querySelector('[data-own]'), s = this.s;
        const raw = input.value.trim();
        if (!raw) return input.focus();
        // "gardener" → "A gardener", so it reads well after "Be"
        const v = UI.cap(s.i === 0 && !/^(an?|the|some\w*|my|more)\s/i.test(raw) ? `${/^[aeiou]/i.test(raw) ? 'an' : 'a'} ${raw}` : raw);
        if (s.i === 0) {
            if (!this.WHO[v] && !s.extra.includes(v)) s.extra.push(v);
            if (!s.who.includes(v)) s.who = [...s.who, v].slice(-3);
        } else {
            if (!this.TRACK.some(t => t.name === v) && !s.more.includes(v)) s.more.push(v);
            if (!s.track.includes(v)) s.track.push(v);
        }
        this.render();
    },

    async act(what, v, btn) {
        const s = this.s, go = (i) => { s.i = i; this.render(true); };
        switch (what) {
            case 'who': s.who = s.who.includes(v) ? this.flip(s.who, v) : [...s.who, v].slice(-3); break;
            case 'swap': { const k = this.info(v); s.text[v] = this.rep(v) === k[1] ? k[0] : k[1]; break; }
            case 'off': s.off = this.flip(s.off, Number(v)); break;
            case 'pace': s.pace = v; break;
            case 'track': s.track = this.flip(s.track, v); break;
            case 'look': Theme.set(v); break;
            case 'own': return this.own();
            case 'back': return go(s.i - 1);
            case 'skip': return this.skip();
            case 'next': return s.i === 5 ? this.save(btn) : go(s.i + 1);
            case 'did': s.did = true; await this.firstRep(btn); return go(7);
            case 'later': s.did = false; return go(7);
            case 'nudge': await BrowserNotify.requestPermission(); s.nudge = 'Notification' in window && Notification.permission === 'granted'; break;
            case 'tour': Tour.start(); return this.close();
            case 'go': return this.close();
        }
        const key = `[data-st="${what}"]${v != null ? `[data-v="${CSS.escape(v)}"]` : ''}`;
        this.render();
        this.el.querySelector(key)?.focus({ preventScroll: true });
    },

    async skip() {
        await apiClient.post('board/api/onboarding_complete/', {}, { silent: true });
        if (AppConfig.userDetail) AppConfig.userDetail.is_onboarded = true;
        this.close();
    },

    payload() {
        const s = this.s;
        return {
            seriousness: s.pace,
            habits: s.who.map(w => ({ habit: (this.rep(w).trim() || this.info(w)[0]), detail: 'every day', identity: this.low(w), notify_at: this.at(w) })),
            trackers: s.track.map(n => { const t = this.TRACK.find(x => x.name === n); if (!t) return { name: n, unit: '', kind: 'counter', direction: 'at_least', quick_steps: [1] }; const { hint, ...rest } = t; return rest; }),
            routine: { wake: s.wake || '06:00', sleep: s.bed || '22:30', work_from: s.from, work_to: s.to, weekend_days: s.off },
        };
    },
    /** Everything is created once, when the questions are over. */
    async save(btn) {
        if (!this.saved) {
            btn.disabled = true;
            const res = await apiClient.post('board/api/onboarding/setup/', this.payload(), { silent: true });
            btn.disabled = false;
            if (res.status !== 'success') { this.el.querySelector('.st-err').textContent = res.error || 'Could not save. Try again'; return; }
            this.saved = true;
            try { localStorage.setItem('mr_began', String(Date.now())); } catch (e) { /* storage unavailable */ }
            if (AppConfig.userDetail) AppConfig.userDetail.is_onboarded = true;
            await AppConfig.load();
            Resilient.loadMetrics();
            Resilient._refresh();
            UI.refreshCounts();
        }
        this.s.i = 6;
        this.render(true);
    },
    async firstRep(btn) {
        btn.disabled = true;
        await HabitsPage.fetch();
        const name = this.rep(this.s.who[0]).trim(), h = HabitsPage.habits.find(x => x.habit === name) || HabitsPage.habits[0];
        if (!h || HabitsPage.doneOn(h, HabitsPage.today())) return;
        const res = await apiClient.put(`board/api/habits/${h.id}/toggle/`, { date: HabitsPage.today(), done: true }, { silent: true });
        if (res.gamification) document.dispatchEvent(new CustomEvent('gamification', { detail: res.gamification }));
        Resilient.refreshSoon();
        UI.refreshCounts();
    },
};

/** Seven things to know about Today, each pointed at on the real page. */
const Tour = {
    STEPS: [
        { sel: '#today-root h1.h', title: 'This is you, right now', text: 'The top line says who you are being. The line under it is the one thing to do next.' },
        { sel: '#today-root .now-card', on: '[data-rs="block"][data-st="done"], [data-ui="tl-done"]', title: 'Tap Mark done', text: 'Go on, try it. The clock starts a focus session, and the arrow skips.' },
        { sel: '#today-root [data-t="race"]', title: () => { const r = Today.rivalNow(); return r ? `Race ${r.say}` : 'Race yourself'; },
          text: () => { const r = Today.rivalNow(); return r ? `Bright is today. Dotted is ${r.say}. Get past it before the day ends.` : 'Every rep lifts the line. From tomorrow there is a dotted one to beat.'; } },
        { sel: '#day-bar', title: 'What kind of day is it?', text: 'Tap Light and watch the list get shorter. Your streak still counts.' },
        { sel: '#today-root .catch', title: 'Missed something?', text: 'It waits here, easiest first. Do it, move it to another day, or let it go.' },
        { sel: '.top [data-ui="change"]', title: 'Running late or away?', text: 'Shift the day, use your holiday routine, or take days off. Your streak stays safe.' },
        { sel: '[data-ui="add"]', title: 'Add anything here', text: 'A todo, a habit, a tracker. If you slipped, log it here too. Only you can see it.' },
    ],
    seen(el) { return !!el && !!el.getClientRects().length && el.getBoundingClientRect().height > 8; },
    find(s) { return [...document.querySelectorAll(s.sel)].find(el => this.seen(el)); },

    start() {
        this.end(true);
        switchPane('home');
        // Only what is on the page today: a first day has nothing to catch up, for one
        this.list = this.STEPS.filter(s => this.find(s));
        this.halo = Object.assign(document.createElement('div'), { className: 'tour-halo' });
        this.box = Object.assign(document.createElement('div'), { className: 'tour-box' });
        this.box.setAttribute('role', 'dialog');
        this.box.setAttribute('aria-live', 'polite');
        this.box.addEventListener('click', (e) => { const b = e.target.closest('[data-tour]'); if (b) { if (b.dataset.tour === 'next') this.go(this.i + 1); else if (b.dataset.tour === 'skip') this.go(this.list.length); else this.end(); } });
        this._place = () => this.place();
        this._key = (e) => { if (e.key === 'Escape') this.end(); };
        this._tap = (e) => { const s = this.list[this.i]; if (s && s.on && e.target.closest(s.on) && !this.box.contains(e.target)) setTimeout(() => this.go(this.i + 1), 900); };
        document.body.classList.add('touring');
        document.body.append(this.halo, this.box);
        window.addEventListener('resize', this._place);
        window.addEventListener('scroll', this._place, true);
        document.addEventListener('keydown', this._key);
        document.addEventListener('click', this._tap);
        this._tick = setInterval(this._place, 400);   // the page redraws under the ring
        this.go(0);
    },

    go(i) {
        if (!this.box) return;
        this.i = i;
        const s = this.list[i], n = this.list.length, say = (x) => UI.esc(typeof x === 'function' ? x() : x);
        if (!s) {
            this.box.className = 'tour-box end';
            this.box.innerHTML = `<h2 class="tour-h">That is all<br>you need</h2><p>Other pages explain themselves the first time you open them. To see this again, go to Settings, then Help.</p><button type="button" class="btn-p" data-tour="end">Start my day</button>`;
        } else {
            const el = this.find(s);
            if (!el) return this.go(i + 1);
            this.scrollTo(el);
            this.box.innerHTML = `<b>${say(s.title)}</b><p>${say(s.text)}</p><div><span>${i + 1} of ${n}</span><button type="button" class="skip" data-tour="skip">Skip</button><button type="button" class="next" data-tour="next">${i === n - 1 ? 'Finish' : 'Next'}</button></div>`;
        }
        this.place();
        this.box.querySelector('.next, .btn-p').focus({ preventScroll: true });
    },
    fixed(el) { for (let x = el; x && x !== document.body; x = x.parentElement) if (getComputedStyle(x).position === 'fixed') return true; return false; },
    scrollTo(el) {
        if (this.fixed(el)) return;
        const r = el.getBoundingClientRect(), vh = window.innerHeight;
        if (r.top < 90 || Math.min(r.bottom, r.top + vh * .5) + 220 > vh) window.scrollTo({ top: Math.max(0, window.scrollY + r.top - Math.max(90, vh * .22)), behavior: 'auto' });
    },
    place() {
        if (!this.box) return;
        const s = this.list[this.i], el = s && this.find(s), vw = document.documentElement.clientWidth, vh = window.innerHeight, pad = 12;
        const bh = this.box.offsetHeight, bw = this.box.offsetWidth;
        this.halo.classList.toggle('none', !el);
        if (!el) {
            if (s) return;
            this.box.style.left = `${(vw - bw) / 2}px`;
            this.box.style.top = `${Math.max(20, (vh - bh) / 2)}px`;
            return;
        }
        const r = el.getBoundingClientRect(), g = s.sel.includes('data-ui') ? 4 : 10, h = Math.min(r.height, vh * .62);
        Object.assign(this.halo.style, { left: `${r.left - g}px`, top: `${r.top - g}px`, width: `${r.width + 2 * g}px`, height: `${h + 2 * g}px` });
        const below = r.top + h + g + 14;
        this.box.style.top = `${below + bh + pad < vh ? below : Math.max(pad, r.top - g - 14 - bh)}px`;
        this.box.style.left = `${Math.min(Math.max(pad, r.left), vw - bw - pad)}px`;
    },
    end(quiet) {
        if (!this.box) return;
        clearInterval(this._tick);
        this.halo.remove();
        this.box.remove();
        this.box = null;
        document.body.classList.remove('touring');
        window.removeEventListener('resize', this._place);
        window.removeEventListener('scroll', this._place, true);
        document.removeEventListener('keydown', this._key);
        document.removeEventListener('click', this._tap);
        if (!quiet) window.scrollTo({ top: 0 });
    },
};

/** One tip on a page the first time it opens; closing it is for good. */
const Tips = {
    TEXT: {
        habits: ['Tap a person to see the plan', 'Steps, reminders, hard day rules and a partner all live in there.'],
        journals: ['Two lines is enough', 'Want it private? Hide any journal, habit or tracker behind your PIN.'],
        squads: ['You keep the day alive together', 'If enough of you check in, the squad day survives.'],
        trackers: ['Count it, then look for the pattern', 'Sleep and slips are built in. Notes you log show up in your journal.'],
    },
    key(p) { return `mr_tip_${p}`; },
    show(pane) {
        document.getElementById('tip')?.remove();
        const k = pane === 'squad' ? 'squads' : pane, t = this.TEXT[k];
        if (!t) return;
        try { if (localStorage.getItem(this.key(k))) return; } catch (e) { return; }   // can't remember it was closed: don't nag
        const el = document.createElement('div');
        el.id = 'tip';
        el.className = 'tip';
        el.innerHTML = `<div><b>${t[0]}</b><small>${t[1]}</small></div><button type="button" data-ui="tip-close" data-v="${k}" aria-label="Close this tip" title="Close">${UI.icon('close')}</button>`;
        document.getElementById(`pane-${pane}`)?.prepend(el);
    },
};

UI.on({
    'tip-close': (el) => { try { localStorage.setItem(Tips.key(el.dataset.v), '1'); } catch (e) { /* storage unavailable */ } document.getElementById('tip')?.remove(); },
    tour: () => Tour.start(),
});
