/**
 * focus-player.js — one full-screen player for workouts and Pomodoro focus.
 *
 * It plays a flat step list built by the server (fitness/steps.py). Rep sets
 * never auto-advance on time alone: the user taps Done (or the set logs its
 * target after fallback_seconds). Timed steps, rests, focus and breaks advance
 * at zero. State is saved on every step change, so a closed tab resumes at the
 * same step on any device. No inline handlers (data-fp="..."), MV3-safe.
 *
 * Focus mode is the app's only focus timer. It can be minimised to the footer
 * bar (the timer keeps running there) and is mirrored on the Today card. The
 * server session is the source of truth: every device polls it and rebuilds
 * the clock from state.step_started_at / paused_at, so phones and laptops agree.
 */
const FocusPlayer = {
    mode: null,              // 'workout' | 'focus'
    data: null,              // server payload
    steps: [],
    idx: 0,
    stepStart: 0,            // ms, wall clock when the current step started (pauses shift it)
    extra: 0,                // seconds added to the current step (+15 s)
    paused: false,
    pausedAt: 0,
    waiting: false,          // a work step waiting for Start (setup time)
    _waitPaused: false,
    logs: {},                // `${ex}:${set}:${side}` -> set payload
    loads: {},               // exercise -> last load used this session
    struggle: {},            // exercise -> sets below reps_min
    restExt: 0,              // consecutive extended rests
    promptedThisRest: false,
    halfwayShown: false,
    beeped: {},
    _timer: null,
    _wake: null,
    _skew: 0,                // server now - client now (ms)
    minimised: false,        // focus session running in the footer bar
    focusedToday: 0,         // minutes, today's DailyData.focus_minutes
    _sig: '',                // last server state applied (index|start|paused|paused_at)
    _lastLocal: 0,           // ms, last local state change (polls skip right after)
    _inflight: 0,
    _outKey: '',
    _baseTitle: null,
    BANDS: ['yellow band', 'red band', 'green band', 'blue band', 'black band'],

    esc(s) { const d = document.createElement('div'); d.textContent = s == null ? '' : String(s); return d.innerHTML; },
    /** "red + green band" ⇄ ['red band', 'green band'], lightest first. */
    bandsIn(load) {
        const l = String(load || '').toLowerCase().replace(/\s*band$/, '');
        return this.BANDS.filter(b => l.split('+').map(x => x.trim()).includes(b.split(' ')[0]));
    },
    bandLoad(bands) {
        const sorted = this.BANDS.filter(b => bands.includes(b));
        return sorted.length ? `${sorted.map(b => b.split(' ')[0]).join(' + ')} band` : '';
    },
    now() { return Date.now() + this._skew; },
    voice() { try { return localStorage.getItem('myr_coach_voice') || 'quiet'; } catch (e) { return 'quiet'; } },
    setVoice(v) { try { localStorage.setItem('myr_coach_voice', v); } catch (e) { /* storage off */ } },
    /** Quiet calls (no page loader behind the player); errors still surface. */
    async api(method, url, body) {
        const res = method === 'get' || method === 'delete'
            ? await apiClient[method](url, { silent: true })
            : await apiClient[method](url, body, { silent: true });
        if (res.status !== 'success') this.toast(typeof res.error === 'string' ? res.error : 'Something went wrong');
        return res;
    },
    url(u) { return u && u.startsWith('/') && typeof HOST !== 'undefined' ? HOST.replace(/\/$/, '') + u : u; },

    // ── Entry points ──────────────────────────────────────────
    init() {
        document.addEventListener('click', (e) => {
            const b = e.target.closest('[data-fp]');
            if (b && (b.closest('#fp-root') || b.dataset.fpGlobal !== undefined)) this.onClick(b, e);
        });
        document.addEventListener('keydown', (e) => {
            if (!this.el || this.el.hidden) return;
            if (e.key === 'Escape') { e.preventDefault(); this.closeSheet() || this.askClose(); }
            if (e.key === ' ' && !e.target.closest('input, textarea, select, button')) { e.preventDefault(); this.togglePause(); }
        });
        document.addEventListener('visibilitychange', () => { if (!document.hidden && this.el && !this.el.hidden) this.wakeLock(); });
        // ?start=workout (from the extension's Start button)
        const q = new URLSearchParams(location.search);
        if (q.get('start') === 'workout') setTimeout(() => this.startWorkout(), 800);
        if (q.get('start') === 'focus') setTimeout(() => this.startFocus({}), 800);
        try { localStorage.removeItem('pomodoro_state'); } catch (e) { /* storage off */ }   // old widget's timer
        this.startSync();
        this.loadFocusedToday();
        this.renderOutside();
    },

    async startWorkout() {
        const act = await apiClient.get('board/api/fitness/workouts/active/', { silent: true });
        if (act.status === 'success' && act.data) return this.open('workout', act.data);
        const ov = await apiClient.get('board/api/fitness/overview/', { silent: true });
        const a = ov.status === 'success' && ov.data.activity;
        if (!a || !a.session) return showError('There is no workout planned today.', 'Nothing to start');
        const why = ov.data.profile && ov.data.profile.why;
        this.mount();
        this.el.querySelector('.fp-body').innerHTML = `<div class="fp-pre">
            <div class="fp-pre-kicker">Today&rsquo;s workout</div>
            <h2>${this.esc(a.session.name)}</h2>
            <div class="fp-pre-meta">about ${a.session.minutes || this.estMinutes(a)} min &middot; ${a.session.exercise_count} exercises</div>
            ${why ? `<blockquote class="fp-why">&ldquo;${this.esc(why)}&rdquo;</blockquote>` : ''}
            <div class="fp-pre-actions">
                <button type="button" class="btn btn-paper btn-primary btn-lg" data-fp="go-workout"><i class="fas fa-play me-2"></i>Start</button>
                <button type="button" class="btn btn-paper" data-fp="log-instead">I already did it</button>
            </div></div>`;
        this.show();
    },

    estMinutes(a) { return Math.max(1, Math.round((a.steps || []).length * 1.5)); },

    async startFocus(opts) {
        opts = opts || {};
        if (this.mode === 'focus' && this.data) return this.expand();
        const act = await apiClient.get('board/api/focus/sessions/active/', { silent: true });
        if (act.status === 'success' && act.data) return this.open('focus', act.data);
        const def = await apiClient.get('board/api/focus/sessions/', { silent: true });
        const p = (def.status === 'success' && def.data) || { focus_min: 25, break_min: 5, cycles: 4, long_break_min: 15 };
        this._focusOpts = opts;
        this.mount();
        this.el.querySelector('.fp-body').innerHTML = `<div class="fp-pre">
            <div class="fp-pre-kicker">Focus mode</div>
            <h2>${this.esc(opts.title || 'Deep work')}</h2>
            <div class="conversational-form fp-plan">
                <div class="convo-line">I&rsquo;ll focus for <input type="number" min="1" max="180" class="form-input" data-fp-plan="focus_min" value="${p.focus_min}"> min,
                    rest <input type="number" min="1" max="60" class="form-input" data-fp-plan="break_min" value="${p.break_min}"> min,
                    and do <input type="number" min="1" max="12" class="form-input" data-fp-plan="cycles" value="${p.cycles}"> rounds.</div>
            </div>
            <div class="fp-pre-actions"><button type="button" class="btn btn-paper btn-primary btn-lg" data-fp="go-focus"><i class="fas fa-play me-2"></i>Start</button></div>
        </div>`;
        if (typeof resizeInputs === 'function') resizeInputs(this.el);
        this.el.dataset.mode = 'start';
        this.show();
        this._preStart = true;
    },

    // ── Lifecycle ─────────────────────────────────────────────
    mount() {
        if (!this.el) {
            this.el = document.createElement('div');
            this.el.id = 'fp-root';
            this.el.className = 'fp-root';
            this.el.setAttribute('role', 'dialog');
            this.el.setAttribute('aria-modal', 'true');
            this.el.setAttribute('aria-label', 'Session player');
            this.el.hidden = true;
            document.body.appendChild(this.el);
        }
        this.el.innerHTML = `<div class="fp-top">
                <div class="fp-top-l">
                    <button type="button" class="fp-icon" data-fp="close" aria-label="Close"><i class="fas fa-times"></i></button>
                    <button type="button" class="fp-icon" data-fp="minimise" aria-label="Minimise to the footer bar" title="Minimise" hidden><i class="fas fa-compress-alt"></i></button>
                </div>
                <div class="fp-clock"><span data-fp-el="elapsed">0:00</span> &middot; <span data-fp-el="pct">0%</span></div>
                <div class="fp-top-r">
                    <button type="button" class="fp-icon" data-fp="voice-pick" aria-label="Choose coach voice" title="Choose coach voice"><i class="fas fa-user-circle"></i></button>
                    <button type="button" class="fp-icon" data-fp="voice" aria-label="Coach voice" title="Coach voice"><i class="fas fa-volume-down"></i></button>
                </div>
            </div>
            <div class="fp-segments" data-fp-el="segments"></div>
            <div class="fp-body"></div>
            <div class="fp-sheet" data-fp-el="sheet" hidden></div>
            <div class="fp-toast" data-fp-el="toast" aria-live="polite"></div>`;
        this.renderVoice();
    },

    show() {
        this.el.hidden = false;
        this.minimised = false;
        document.body.classList.add('fp-open');
        this.wakeLock();
        this.renderOutside();
    },

    hide() {
        // A running focus session is never closed, only tucked into the footer bar
        if (this.mode === 'focus' && this.data) return this.minimise();
        this._preStart = false;
        this.minimised = false;
        clearInterval(this._timer);
        this._timer = null;
        if (typeof Exercise3D !== 'undefined') Exercise3D.unmount(this.el.querySelector('.fp-visual'));
        if (this.el) this.el.hidden = true;
        document.body.classList.remove('fp-open');
        if (this._wake) { this._wake.release().catch(() => {}); this._wake = null; }
        if (typeof Fitness !== 'undefined' && Fitness.data) Fitness.load();
        if (typeof Resilient !== 'undefined') Resilient._refresh();
        this.renderOutside();
    },

    minimise() {
        if (!this.data || this.mode !== 'focus') return;
        this.closeSheet();
        this.el.hidden = true;
        this.minimised = true;
        this._preStart = false;
        document.body.classList.remove('fp-open');
        if (this._wake) { this._wake.release().catch(() => {}); this._wake = null; }
        this.renderOutside();
    },

    expand() {
        if (!(this.mode === 'focus' && this.data)) return this.startFocus({});
        this.show();
        this.renderStep();
    },

    async wakeLock() {
        try { if ('wakeLock' in navigator && !this._wake) this._wake = await navigator.wakeLock.request('screen'); } catch (e) { /* not allowed */ }
    },

    open(mode, payload, { minimised = false } = {}) {
        this.mode = mode;
        this._preStart = false;
        this.data = payload;
        this.steps = payload.steps;
        const st = payload.session.state || {};
        this._skew = payload.session.now ? Date.parse(payload.session.now) - Date.now() : 0;
        this.idx = Math.min(st.index || 0, this.steps.length - 1);
        this.stepStart = st.step_started_at ? Date.parse(st.step_started_at) : this.now();
        this.paused = !!payload.session.paused;
        this.pausedAt = payload.session.paused_at ? Date.parse(payload.session.paused_at) : this.now();
        this.extra = 0;
        // A fresh workout opens on an exercise that waits for Start, like every later one
        const first = this.steps[this.idx];
        this.waiting = this._waitPaused = mode === 'workout' && !payload.resumed && !(payload.sets || []).length
            && !!first && (first.kind === 'exercise_set' || first.kind === 'exercise_timed');
        if (this.waiting) { this.paused = true; this.stepStart = this.pausedAt = this.now(); }
        this.logs = {};
        this.loads = {};
        this.struggle = {};
        this.restExt = 0;
        this.beeped = {};
        this.halfwayShown = this.progressShare() >= 0.5;
        (payload.sets || []).forEach(s => { this.logs[this.key(s.exercise, s.set_index, s.side)] = s; if (s.load) this.loads[s.exercise] = s.load; });
        this._sig = mode === 'focus' ? this.sig(payload.session) : '';
        this.mount();
        this.el.dataset.mode = mode;   // a focus session is laid out around its clock (ui.css)
        this.el.querySelector('[data-fp="minimise"]').hidden = mode !== 'focus';
        if (minimised) {
            this.el.hidden = true;
            this.minimised = true;
        } else {
            this.show();
        }
        this.renderStep();
        if (payload.resumed && !minimised) this.toast('Picked up where you left off');
        if (!this._timer) this._timer = setInterval(() => this.tick(), 200);
        this.renderOutside();
    },

    key(ex, set, side) { return `${ex}:${set}:${side || ''}`; },
    step() { return this.steps[this.idx]; },
    base() { return this.mode === 'workout' ? `board/api/fitness/workouts/${this.data.session.id}` : `board/api/focus/sessions/${this.data.session.id}`; },
    stateUrl() { return this.mode === 'workout' ? `${this.base()}/state/` : `${this.base()}/`; },
    exInfo(id) { return id && this.data.meta.exercises ? this.data.meta.exercises[id] : null; },

    // ── Timing ────────────────────────────────────────────────
    elapsedInStep() {
        const end = this.paused ? this.pausedAt : this.now();
        return Math.max(0, (end - this.stepStart) / 1000);
    },

    duration(s) { return ((s.target && s.target.seconds) || s.est_seconds || 0) + this.extra; },

    total() { return this.steps.reduce((a, s) => a + (s.est_seconds || 0), 0) || 1; },

    progressShare() {
        let done = 0;
        for (let i = 0; i < this.idx; i++) done += this.steps[i].est_seconds || 0;
        const s = this.step();
        if (s) done += Math.min(this.elapsedInStep(), s.est_seconds || 0);
        return done / this.total();
    },

    remainingSeconds() {
        let left = 0;
        for (let i = this.idx + 1; i < this.steps.length; i++) left += this.steps[i].est_seconds || 0;
        const s = this.step();
        return left + Math.max(0, (s ? s.est_seconds : 0) - this.elapsedInStep());
    },

    fmt(sec) {
        sec = Math.max(0, Math.round(sec));
        const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
        return h ? `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}` : `${m}:${String(s).padStart(2, '0')}`;
    },

    tick() {
        const s = this.step();
        if (!s || this.paused) return this.renderClock();
        const t = this.elapsedInStep();
        if (s.advance === 'auto') {
            const left = this.duration(s) - t;
            if (s.kind === 'rest' && left <= 3.05 && left > 0) {
                const n = Math.ceil(left);
                if (!this.beeped[n]) { this.beeped[n] = true; this.cue(n === 1 ? 'beep-high' : 'beep', n); }
            }
            if (left <= 0) {
                if (this.mode === 'focus') return this.advanceFocus();
                if (s.kind === 'focus' || s.kind === 'break') this.cue('chime');
                else if (s.kind === 'exercise_timed') this.cue('done');
                this.next(true);
                return;
            }
        } else if (s.kind === 'exercise_set') {
            // Last-3-reps countdown, then the fallback logs the target and moves on
            const spr = s.sec_per_rep || 3;
            const est = s.est_seconds || 30;
            const leftReps = Math.ceil((est - t) / spr);
            if (leftReps <= 3 && leftReps >= 1 && !this.beeped[`r${leftReps}`]) {
                this.beeped[`r${leftReps}`] = true;
                this.cue('beep', leftReps);
            }
            if (s.fallback_seconds && t >= s.fallback_seconds && !this.logs[this.key(s.exercise_id, s.set_index, s.side)]) {
                const hi = s.target.reps[1];
                this.logSet(s, { reps_done: hi, load: this.defaultLoad(s.exercise_id) }).then(() => {
                    this.toast(`Logged ${hi} reps. Tap Log to change it.`);
                    this.next(true);
                });
                return;
            }
        }
        if (this.mode === 'workout') this.coachTick(s, t);
        if (!this.halfwayShown && this.mode === 'workout' && this.progressShare() >= 0.5) {
            this.halfwayShown = true;
            const n = this.coachName();
            this.say(`Halfway${n ? `, ${n}` : ''}. The second half is lighter.`, `Halfway${n ? `, ${n}` : ''}. The second half is lighter.`);
        }
        this.renderClock();
    },

    // ── Audio, haptics, voice ─────────────────────────────────
    cue(kind, n) {
        const v = this.voice();
        if (v === 'off') return;
        if (this.mode === 'focus' && typeof AppConfig !== 'undefined' && AppConfig.userDetail && AppConfig.userDetail.sound_pomodoro === false) return;
        if (navigator.vibrate) navigator.vibrate(kind === 'done' || kind === 'chime' ? [80, 60, 80] : 40);
        if (v === 'full' && n && 'speechSynthesis' in window && (kind === 'beep' || kind === 'beep-high')) return this.speak(String(n));
        try {
            this._ctx = this._ctx || new (window.AudioContext || window.webkitAudioContext)();
            const ctx = this._ctx, o = ctx.createOscillator(), g = ctx.createGain();
            const f = { beep: 660, 'beep-high': 990, done: 880, chime: 523 }[kind] || 660;
            o.frequency.value = f;
            o.connect(g); g.connect(ctx.destination);
            g.gain.setValueAtTime(0.0001, ctx.currentTime);
            g.gain.exponentialRampToValueAtTime(0.25, ctx.currentTime + 0.02);
            g.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + (kind === 'chime' ? 0.9 : 0.25));
            o.start(); o.stop(ctx.currentTime + (kind === 'chime' ? 1 : 0.3));
        } catch (e) { /* no audio */ }
    },

    // The browser's default voice differs per device (and can be a novelty or
    // robotic one), so the coach always picks a natural English voice itself.
    _BAD_VOICE: /whisper|zarvox|bad news|good news|bahh|bells|boing|bubbles|cellos|deranged|hysterical|jester|organ|superstar|trinoids|wobble|albert|fred|junior|ralph|kathy|espeak|compact|novelty|grandpa|grandma/i,
    _GOOD_VOICE: /natural|neural|online|google (uk|us) english|samantha|karen|daniel|moira|tessa|serena|aaron|nicky|zira|aria|jenny|guy|davis|libby|ryan|sonia/i,
    // Ordered by how normal they sound; first installed match wins.
    _VOICE_PREF: [/^samantha/i, /^ava\b/i, /^allison/i, /^susan/i, /^zoe/i, /^serena/i, /^karen/i, /^moira/i, /^tessa/i,
        /google us english/i, /google uk english female/i, /(aria|jenny|sonia|libby).*natural|natural.*(aria|jenny|sonia|libby)/i, /^daniel/i],
    pickVoice() {
        const all = speechSynthesis.getVoices() || [];
        if (this._voice !== undefined && this._voiceN === all.length) return this._voice;
        const en = all.filter(v => /^en([-_]|$)/i.test(v.lang) && !this._BAD_VOICE.test(v.name));
        let pick = null;
        try { const saved = localStorage.getItem('myr_coach_voice_name'); if (saved) pick = all.find(v => v.name === saved) || null; } catch (e) { /* storage off */ }
        if (!pick) for (const re of this._VOICE_PREF) { pick = en.find(v => re.test(v.name)); if (pick) break; }
        if (!pick) pick = en.find(v => v.localService) || en[0] || null;
        this._voice = pick;
        this._voiceN = all.length;
        return pick;
    },

    openVoicePicker() {
        if (!('speechSynthesis' in window)) return this.toast('This browser has no speech');
        const all = (speechSynthesis.getVoices() || []).filter(v => /^en([-_]|$)/i.test(v.lang));
        let saved = ''; try { saved = localStorage.getItem('myr_coach_voice_name') || ''; } catch (e) { /* storage off */ }
        const cur = this.pickVoice();
        const row = (name, label, on) => `<button type="button" class="btn btn-paper ${on ? 'btn-primary' : ''}" data-fp="voice-set" data-name="${this.esc(name).replace(/"/g, '&quot;')}">${this.esc(label)}</button>`;
        this.sheet(`<h5>Coach voice</h5><p class="fp-muted">Tap a voice to hear it. Now: ${this.esc(cur ? cur.name : 'device default')}.</p>
            <div class="fp-sheet-actions fp-stack">${row('', 'Automatic', !saved)}${all.map(v => row(v.name, `${v.name} (${v.lang})`, v.name === saved)).join('')}
            <button type="button" class="btn btn-paper" data-fp="close-sheet">Close</button></div>`);
    },

    setVoiceName(name) {
        try { name ? localStorage.setItem('myr_coach_voice_name', name) : localStorage.removeItem('myr_coach_voice_name'); } catch (e) { /* storage off */ }
        this._voice = undefined;
        if (this.voice() !== 'full') this.setVoice('full'), this.renderVoice();
        this.speak('Come on, last set. You have got this.');
        this.openVoicePicker();
    },

    speak(text) {
        if (this.voice() !== 'full' || !('speechSynthesis' in window)) return;
        try {
            const u = new SpeechSynthesisUtterance(text);
            const v = this.pickVoice();
            if (v) { u.voice = v; u.lang = v.lang; } else { u.lang = 'en-US'; }
            u.rate = 1; u.pitch = 1; u.volume = 1;
            speechSynthesis.cancel();
            speechSynthesis.speak(u);
        } catch (e) { /* no speech */ }
    },

    say(line, spoken) {
        const el = this.el.querySelector('[data-fp-el="motivation"]');
        if (el) { el.textContent = line; el.classList.remove('fp-pop'); void el.offsetWidth; el.classList.add('fp-pop'); }
        if (spoken) this.speak(spoken);
    },

    renderVoice() {
        const b = this.el && this.el.querySelector('[data-fp="voice"]');
        if (!b) return;
        const v = this.voice();
        b.innerHTML = `<i class="fas ${{ off: 'fa-volume-mute', quiet: 'fa-volume-down', full: 'fa-volume-up' }[v]}"></i>`;
        b.title = `Coach voice: ${v}`;
    },

    toast(text) {
        const t = this.el && this.el.querySelector('[data-fp-el="toast"]');
        if (!t) return;
        t.textContent = text;
        t.classList.add('show');
        clearTimeout(this._toastT);
        this._toastT = setTimeout(() => t.classList.remove('show'), 2600);
    },

    // ── Render ────────────────────────────────────────────────
    renderSegments() {
        const wrap = this.el.querySelector('[data-fp-el="segments"]');
        const segs = [];
        this.steps.forEach((s, i) => {
            const k = s.segment == null ? 0 : s.segment;
            let g = segs.find(x => x.k === k);
            if (!g) segs.push(g = { k, from: i, to: i, est: 0 });
            g.to = i;
            g.est += s.est_seconds || 0;
        });
        wrap.innerHTML = segs.map(g => `<span class="fp-seg" style="flex:${Math.max(1, g.est)}" data-from="${g.from}" data-to="${g.to}"><i></i></span>`).join('');
    },

    renderClock() {
        this.renderOutside();
        if (!this.el || this.el.hidden || !this.data) return;
        const s = this.step();
        if (!s) return;
        const started = Date.parse(this.data.session.started_at);
        const el = (k) => this.el.querySelector(`[data-fp-el="${k}"]`);
        el('elapsed') && (el('elapsed').textContent = this.fmt(((this.paused ? this.pausedAt : this.now()) - started) / 1000));
        el('pct') && (el('pct').textContent = `${Math.round(this.progressShare() * 100)}%`);
        const t = this.elapsedInStep();
        const timer = el('timer');
        if (timer) {
            if (s.advance === 'auto') timer.textContent = this.fmt(Math.ceil(this.duration(s) - t));
            else timer.textContent = this.fmt(t);
        }
        const ring = el('ring');
        if (ring && s.advance === 'auto') {
            const C = 2 * Math.PI * 90;
            ring.style.strokeDasharray = C;
            ring.style.strokeDashoffset = C * Math.min(1, t / Math.max(1, this.duration(s)));
        }
        this.el.querySelectorAll('.fp-seg').forEach(seg => {
            const from = +seg.dataset.from, to = +seg.dataset.to;
            let done = 0, all = 0;
            for (let i = from; i <= to; i++) {
                const e = this.steps[i].est_seconds || 0;
                all += e;
                if (i < this.idx) done += e;
                else if (i === this.idx) done += Math.min(t, e);
            }
            seg.firstElementChild.style.width = `${all ? (done / all) * 100 : 0}%`;
        });
        // Only swap the icon when it changes: replacing it every tick swallowed clicks that
        // landed mid-swap (the pressed element was gone by the time the button was released)
        const pause = this.el.querySelector('[data-fp="pause"]');
        const want = this.waiting ? 'start' : this.paused ? 'play' : 'pause';
        if (pause && pause.dataset.icon !== want) {
            pause.dataset.icon = want;
            pause.classList.toggle('fp-ctl-start', want === 'start');
            pause.innerHTML = want === 'start' ? 'Start' : `<i class="fas fa-${want}"></i>`;
            pause.setAttribute('aria-label', want === 'start' ? 'Start this exercise' : 'Pause or resume');
        }
    },

    renderStep() {
        const s = this.step();
        if (!s) return;
        this.renderSegments();
        this.beeped = {};
        this.promptedThisRest = false;
        const body = this.el.querySelector('.fp-body');
        const ex = this.exInfo(s.exercise_id) || (s.kind === 'rest' ? this.exInfo(s.next_exercise_id) : null);
        const isSet = s.kind === 'exercise_set';
        const isWork = isSet || s.kind === 'exercise_timed';
        const label = this.mode === 'focus' ? s.title : `${this.esc(s.title)}${s.last_set ? ' <span class="fp-last">Last set!</span>' : ''}`;
        const target = isSet ? `${s.target.reps[0]}–${s.target.reps[1]} reps` : (s.kind === 'transition' ? 'Get set on the other side' : '');
        let visual;
        if (this.mode === 'focus' || !ex) {
            visual = `<svg class="fp-ring" viewBox="0 0 200 200" aria-hidden="true"><circle class="fp-ring-bg" cx="100" cy="100" r="90"/><circle class="fp-ring-fill" data-fp-el="ring" cx="100" cy="100" r="90"/></svg>
                <div class="fp-timer fp-timer-in" data-fp-el="timer" role="timer">0:00</div>`;
        } else {
            visual = `<div class="fp-visual" data-ex="${this.esc(ex.id)}">${ex.still ? `<img src="${this.url(ex.still)}" alt="${this.esc(ex.name)}">` : ''}</div>`;
        }
        const nxt = s.next_preview ? `<div class="fp-next"><span class="fp-next-k">Up next</span>
            ${(() => { const n = this.exInfo(s.next_exercise_id); return n && n.still ? `<img src="${this.url(n.still)}" alt="">` : ''; })()}
            <span>${this.esc(s.next_preview)}</span></div>` : '';
        const focusExtras = this.mode === 'focus' ? `
            ${this.data.session.title ? `<div class="fp-task"><i class="fas fa-crosshairs"></i> ${this.esc(this.data.session.title)}</div>` : ''}
            <div class="fp-focus-actions">
                <button type="button" class="btn btn-paper btn-sm" data-fp="park"><i class="fas fa-inbox me-1"></i>Park a thought</button>
                <button type="button" class="btn btn-paper btn-sm" data-fp="distracted"><i class="fas fa-bolt me-1"></i>I got distracted <span data-fp-el="intr">${this.data.session.interruptions || 0}</span></button>
            </div>` : '';
        body.innerHTML = `
            <div class="fp-label">${label}</div>
            <div class="fp-stage ${s.kind}">${visual}</div>
            ${visual.includes('fp-timer-in') ? '' : '<div class="fp-timer" data-fp-el="timer" role="timer">0:00</div>'}
            <div class="fp-target">${this.esc(target)}</div>
            ${this.waiting ? '<div class="fp-ready">Get set up, then tap Start.</div>' : ''}
            <div class="fp-motivation" data-fp-el="motivation">${this.esc(this.motivation(s))}</div>
            <div class="fp-controls">
                <button type="button" class="fp-ctl" data-fp="prev" aria-label="Previous" ${this.idx === 0 ? 'disabled' : ''}><i class="fas fa-step-backward"></i></button>
                ${this.mode === 'workout' ? '<button type="button" class="fp-ctl fp-ctl-sm" data-fp="restart" aria-label="Restart this step\'s timer" title="Restart timer"><i class="fas fa-rotate-left"></i></button>' : ''}
                <button type="button" class="fp-ctl fp-ctl-main" data-fp="pause" aria-label="Pause or resume"><i class="fas fa-pause"></i></button>
                ${isSet ? '<button type="button" class="fp-ctl fp-ctl-done" data-fp="done" aria-label="Done"><i class="fas fa-check"></i></button>' : ''}
                <button type="button" class="fp-ctl" data-fp="next" aria-label="Next"><i class="fas fa-step-forward"></i></button>
            </div>
            <div class="fp-sub">
                ${this.mode === 'workout' && (isWork || s.kind === 'rest') ? '<button type="button" class="btn btn-paper btn-sm" data-fp="guide"><i class="fas fa-book-open me-1"></i>Guide</button>' : ''}
                ${isWork ? '<button type="button" class="btn btn-paper btn-sm" data-fp="log"><i class="fas fa-pen me-1"></i>Log</button>' : ''}
                ${s.kind === 'rest' ? '<button type="button" class="btn btn-paper btn-sm" data-fp="more-rest">+15 s</button>' : ''}
                ${this.cardioAhead(s) ? '<button type="button" class="btn btn-paper btn-sm" data-fp="skip-cardio"><i class="fas fa-forward me-1"></i>Skip cardio</button>' : ''}
                ${this.suggestChip(s)}
            </div>
            ${focusExtras}
            ${nxt}`;
        if (ex && typeof Exercise3D !== 'undefined' && this.mode === 'workout') {
            Exercise3D.mount(body.querySelector('.fp-visual'), ex, { side: s.side === 'left' ? 'left' : 'right', autoplay: s.kind !== 'rest', compact: true });
        }
        if (this.mode === 'workout') this.coachStart(s, ex, target);
        this.renderClock();
    },

    // ── Coach: named, moment-aware callouts (shown always, spoken in full voice) ──
    coachName() {
        const u = typeof AppConfig !== 'undefined' && AppConfig.userDetail;
        return String((u && u.first_name) || '').trim().split(/\s+/)[0] || '';
    },
    /** Nearest work step (not rest / transition) before (dir -1) or after (dir 1) step i. */
    coachWork(i, dir) {
        for (let j = i + dir; j >= 0 && j < this.steps.length; j += dir) {
            const x = this.steps[j];
            if (x.kind === 'exercise_set' || x.kind === 'exercise_timed') return x;
        }
        return null;
    },
    coachPick(lines, s) { return lines[(s.index || 0) % lines.length]; },
    coachSay(line) { if (line) this.say(line, line); },

    coachStart(s, ex, target) {
        const n = this.coachName(), N = n ? `, ${n}` : '';
        const name = (ex && ex.name) || '';
        const prev = this.coachWork(this.idx, -1), next = this.coachWork(this.idx, 1);
        const first = !prev || prev.block !== s.block;
        const last = !next || next.block !== s.block;
        if (s.kind === 'rest') {          // spoken only: the card keeps its tip and time left
            if (!s.next_preview) return;
            const up = s.next_preview.split(' · ')[0];
            if (next && next.block === 'cooldown') return this.speak(`Rest. That's the hard work done${N}. Cool-down next.`);
            if (next && next.block === 'cardio') return this.speak(`Rest. Cardio next${N}: ${up}. Get ready to move.`);
            if (next && next.last_set && !next.warmup) return this.speak(`Rest. Next: ${up}. Last set coming.`);
            return this.speak(`Rest. Next: ${up}.`);
        }
        if (s.kind === 'transition') return this.coachSay('Other side. Match it.');
        if (s.block === 'warmup') {
            if (first) return this.coachSay(`Let's go${N}. Easy warm-up. ${name}.`);
            if (last) return this.coachSay(`Last warm-up move${N}. ${name}. Then we lift.`);
            return this.coachSay(this.coachPick([`${name}. Loosen up.`, `${name}. Easy, move well.`, `${name}. Get the blood moving.`], s));
        }
        if (s.block === 'cooldown') {
            if (first) return this.coachSay(`Work's done${N}. Slow it down. ${name}.`);
            if (last) return this.coachSay(`Last stretch${N}. ${name}. Breathe out and sink in.`);
            return this.coachSay(this.coachPick([`${name}. Long, slow breaths.`, `${name}. Relax into it.`], s));
        }
        if (s.block === 'cardio') {
            const cardio = this.steps.filter(x => x.block === 'cardio');
            const rounds = Math.max(...cardio.map(x => x.round || 1));
            const moreHard = this.steps.slice(this.idx + 1).some(x => x.block === 'cardio' && x.intensity !== 'light');
            const firstHard = !this.steps.slice(0, this.idx).some(x => x.block === 'cardio' && x.intensity !== 'light');
            if (s.intensity === 'light') {
                return this.coachSay(!moreHard ? 'Recover. Nice work on that cardio.' : this.coachPick(['March. Get your breath back.', 'Easy march. Shake it out.', 'Breathe. Next one\'s coming.'], s));
            }
            if (firstHard) return this.coachSay(`Cardio time${N}! ${name}, ${s.target.seconds} seconds. Go!`);
            if (!moreHard) return this.coachSay(`Last one${N}! ${name}. Empty the tank!`);
            if (s.round === rounds && s.round > 1) return this.coachSay(`Final round${N}. ${name}. Go!`);
            if (s.round === Math.ceil(rounds / 2) + 1 && s.set_index === s.round) return this.coachSay(`Round ${s.round} of ${rounds}. Second half${N}, keep the pace!`);
            return this.coachSay(this.coachPick([`${name}. Go hard!`, `${name}! Push the pace${N}!`, `${name}. Drive it!`, `Round ${s.round} of ${rounds}. ${name}!`], s));
        }
        // Strength sets
        const lastLog = (this.data && this.data.meta && this.data.meta.last || {})[s.exercise_id];
        if (s.side === 'left') {
            return this.coachSay(s.last_set ? `Left side${N}. Last one, finish strong!` : 'Left side. Match the right.');
        }
        if (s.last_set && s.set_total > 1) {
            return this.coachSay(this.coachPick([`Come on${N}, last set!`, `Last set${N}. Make it count!`, `Last set of ${name}${N}. Everything you've got!`], s));
        }
        if (s.set_index === 1) {
            const lead = first && prev && prev.block === 'warmup' ? `Warm-up done${N}. ` : '';
            const beat = lastLog && lastLog.reps ? ` Last time ${lastLog.reps}. Beat it.` : '';
            return this.coachSay(`${lead}${name}. ${target}.${beat}`);
        }
        return this.coachSay(this.coachPick([`Set ${s.set_index}. Same form.`, `Set ${s.set_index} of ${s.set_total}. Stay tight.`, `Set ${s.set_index}${N}. Control the way back.`], s));
    },

    /** Mid-step pushes; keys live in this.beeped, which resets on every step. */
    coachTick(s, t) {
        const n = this.coachName(), N = n ? `, ${n}` : '';
        const once = (k, line) => { if (!this.beeped[k]) { this.beeped[k] = true; this.coachSay(line); } };
        if (s.kind === 'exercise_timed') {
            const dur = this.duration(s), left = dur - t;
            if (s.block === 'cardio' && s.intensity !== 'light' && dur >= 20 && left <= 10 && left > 0) {
                const lastHard = !this.steps.slice(this.idx + 1).some(x => x.block === 'cardio' && x.intensity !== 'light');
                return once('c10', lastHard ? `Ten seconds${N}! All out!` : `Ten seconds${N}! Don't slow down!`);
            }
            if (dur >= 30 && t >= dur / 2 && left > 10) {
                if (s.block === 'warmup') return once('chalf', 'Good. Keep it moving.');
                if (s.block === 'cooldown') return once('chalf', 'Breathe. Let it go.');
                if (s.block !== 'cardio') return once('chalf', s.last_set ? `Halfway${N}. Hold it!` : 'Halfway. Hold your form.');
            }
            return;
        }
        if (s.kind === 'exercise_set' && !s.warmup) {
            const est = s.est_seconds || 30;
            if (s.last_set && t >= est * 0.5) once('cpush', this.coachPick([`Come on${N}! Finish strong!`, `Don't stop now${N}!`, `Push${N}! Last few!`], s));
        }
    },

    motivation(s) {
        if (this.mode === 'focus') return s.kind === 'focus' ? 'One thing at a time.' : 'Stand up, stretch, drink some water.';
        if (s.kind === 'exercise_set') {
            const last = (this.data.meta.last || {})[s.exercise_id];
            return last ? `Last time: ${last.reps} reps${last.load ? `, ${last.load}` : ''}. Beat it?` : '';
        }
        if (s.kind === 'rest') {
            const n = this.exInfo(s.next_exercise_id);
            const tip = n && ((n.avoid && n.avoid[0] && `Avoid: ${n.avoid[0].toLowerCase()}`) || (n.steps && n.steps[1]));
            const left = new Set(this.steps.slice(this.idx + 1).filter(x => x.exercise_id && !x.warmup).map(x => x.exercise_id)).size;
            const mins = Math.max(1, Math.round(this.remainingSeconds() / 60));
            return `${tip ? tip + ' · ' : ''}${left} exercise${left === 1 ? '' : 's'} left · about ${mins} min`;
        }
        if (s.kind === 'transition') return 'Switch sides';
        return '';
    },

    suggestChip(s) {
        if (this.mode !== 'workout' || s.kind !== 'exercise_set') return '';
        const sg = (this.data.meta.suggestions || {})[s.exercise_id];
        if (!sg || sg.type !== 'up' || !sg.load) return '';
        return `<button type="button" class="btn btn-paper btn-sm fp-chip" data-fp="heavier" data-load="${this.esc(sg.load)}"><i class="fas fa-arrow-up me-1"></i>Go heavier</button>`;
    },

    // ── Navigation ────────────────────────────────────────────
    async go(i, { auto = false, at = null } = {}) {
        if (i >= this.steps.length) return this.finish('finish');
        this.idx = Math.max(0, i);
        this.stepStart = at != null && !this.paused ? at : this.now();
        this.pausedAt = this.now();
        this.extra = 0;
        // An exercise waits for Start: most need setting up (anchor the band, get on the mat)
        const nxt = this.steps[this.idx];
        this.waiting = this.mode === 'workout' && !!nxt && (nxt.kind === 'exercise_set' || nxt.kind === 'exercise_timed');
        if (this.waiting) { this.paused = true; this.stepStart = this.pausedAt; }
        else if (this.mode === 'workout' && this._waitPaused) { this.paused = false; this.stepStart = this.now(); }
        this._waitPaused = this.waiting;
        this.renderStep();
        this.putState({
            index: this.idx, ...(this.mode === 'workout' ? { rest_extensions: this.restExt, paused: this.paused } : {}),
            ...(this.mode === 'focus' ? { step_started_at: new Date(this.stepStart).toISOString() } : {}),
        });
    },

    /** Save state; for focus, adopt the server's copy so every device converges on it. */
    async putState(body) {
        this._lastLocal = Date.now();
        this._inflight++;
        const sid = this.data && this.data.session.id;
        let res;
        try { res = await this.api('put', this.stateUrl(), body); } finally { this._inflight--; }
        this._lastLocal = Date.now();
        if (res && res.status === 'success' && this.mode === 'focus' && this.data && this.data.session.id === sid) this.applyServer(res.data);
        return res;
    },

    /**
     * Time-driven moves on, catching up on every round that ended while the tab
     * slept: each step starts when the last one really ended, not when we noticed.
     */
    advanceFocus() {
        const now = this.now();
        let i = this.idx, start = this.stepStart;
        while (i < this.steps.length) {
            const end = start + (this.steps[i].est_seconds || 0) * 1000;
            if (end > now) break;
            start = end;
            i++;
        }
        if (i === this.idx) return;
        this.cue('chime');
        if (i >= this.steps.length) {
            this.phaseNote('Focus session done', 'Nice work. See your summary.');
            return this.finish('finish');
        }
        const n = this.steps[i];
        if (n.kind === 'focus') this.phaseNote('Break over', `${n.title}. Back to it.`);
        else this.phaseNote('Round done', `${n.title}: ${Math.round((n.est_seconds || 0) / 60)} min. Step away from the screen.`);
        return this.go(i, { auto: true, at: start });
    },

    /** Tell the user about a phase change they cannot see on the full-screen player. */
    phaseNote(title, body) {
        if (document.hidden) {
            if (typeof BrowserNotify !== 'undefined') BrowserNotify.send(title, body, { pane: 'home' });
        } else if (this.minimised) {
            this.outsideToast(title, body);
        }
    },

    outsideToast(title, body) {
        const t = document.getElementById('pomodoro-toast');
        if (!t) return;
        t.querySelector('.pomo-toast-title').textContent = title;
        t.querySelector('.pomo-toast-body').textContent = body;
        t.classList.add('show');
        clearTimeout(this._outToastT);
        this._outToastT = setTimeout(() => t.classList.remove('show'), 5000);
    },

    async next(auto = false) {
        const s = this.step();
        if (s && s.kind === 'exercise_set' && !auto && !this.logs[this.key(s.exercise_id, s.set_index, s.side)]) {
            await this.logSet(s, { skipped: true });
        }
        if (s && s.kind === 'rest' && this.extra === 0) this.restExt = 0;
        return this.go(this.idx + 1, { auto });
    },

    prev() { if (this.idx > 0) this.go(this.idx - 1); },

    togglePause() {
        if (!this.data) return;
        if (this.waiting) {                   // Start: the timer begins now
            this.waiting = this._waitPaused = false;
            this.paused = false;
            this.stepStart = this.now();
            const r = this.el.querySelector('.fp-ready');
            if (r) r.remove();
            this.cue('beep-high');
            this.putState({ paused: false });
            return this.renderClock();
        }
        if (this.paused) {
            this.stepStart += this.now() - this.pausedAt;
            this.paused = false;
        } else {
            this.pausedAt = this.now();
            this.paused = true;
        }
        this.putState({ paused: this.paused });
        this.renderClock();
    },

    /** Restart the current step's timer (paused stays paused, at zero). */
    restartStep() {
        if (!this.data) return;
        const now = this.now();
        this.stepStart = now;
        if (this.paused) this.pausedAt = now;
        this.extra = 0;
        this.beeped = {};
        this.putState({ restart: true, paused: this.paused });
        this.toast('Timer restarted');
        this.renderClock();
    },

    // ── Sets ──────────────────────────────────────────────────
    defaultLoad(ex) {
        return this.loads[ex] || ((this.data.meta.last || {})[ex] || {}).load || '';
    },

    async logSet(s, body) {
        const payload = { exercise: s.exercise_id, set_index: s.set_index, side: s.side || '', ...body };
        if (s.kind === 'exercise_timed' && body.seconds_done == null && !body.skipped) payload.seconds_done = s.target.seconds;
        const res = await this.api('post', `${this.base()}/sets/`, payload);
        if (res.status !== 'success') return res;
        this.logs[this.key(s.exercise_id, s.set_index, s.side)] = payload;
        if (payload.load) this.loads[s.exercise_id] = payload.load;
        if (!body.skipped) {
            if (navigator.vibrate) navigator.vibrate(60);
            this.floatXp('+2 XP');
        }
        if (res.data.pr) this.celebrate(res.data.pr);
        return res;
    },

    floatXp(text) {
        const f = document.createElement('div');
        f.className = 'fp-xp';
        f.textContent = text;
        this.el.appendChild(f);
        setTimeout(() => f.remove(), 1400);
    },

    celebrate(pr) {
        const c = document.createElement('div');
        c.className = 'fp-celebrate';
        c.innerHTML = `<div><i class="fas fa-trophy"></i><div class="fp-cel-k">New personal record</div><div class="fp-cel-t">${this.esc(pr)}</div></div>`;
        this.el.appendChild(c);
        this.cue('chime');
        this.speak('New personal record!');
        c.addEventListener('click', () => c.remove());
        setTimeout(() => c.remove(), 2600);
    },

    repPicker(s) {
        if (s.kind === 'exercise_timed') {
            return this.sheet(`<h5>${this.esc(s.title)}</h5>
                <div class="conversational-form"><div class="convo-line">I held it for <input type="number" class="form-input" data-fp-f="seconds" value="${s.target.seconds}" min="0"> seconds.</div></div>
                <div class="fp-sheet-actions"><button type="button" class="btn btn-paper btn-primary" data-fp="save-timed">Save</button></div>`);
        }
        const [lo, hi] = s.target.reps;
        const prev = this.logs[this.key(s.exercise_id, s.set_index, s.side)];
        const sel = prev && prev.reps_done != null ? prev.reps_done : hi;
        const reps = [];
        for (let r = Math.max(1, lo - 3); r <= hi + 3; r++) reps.push(r);
        const load = (prev && prev.load) || this.defaultLoad(s.exercise_id);
        const isKg = /kg$/.test(load);
        const picked = this.bandsIn(load);
        this.sheet(`<h5>How many reps?</h5>
            <div class="fp-reps" role="radiogroup" aria-label="Reps">${reps.map(r => `<button type="button" class="fp-rep ${r === sel ? 'on' : ''} ${r < lo ? 'low' : ''}" data-fp="rep" data-val="${r}" role="radio" aria-checked="${r === sel}">${r}</button>`).join('')}
                <input type="number" class="form-input fp-rep-more" data-fp-f="reps-more" min="0" max="500" inputmode="numeric" placeholder="more" aria-label="Reps, if more than shown"></div>
            <div class="fp-sheet-row"><span class="fp-sheet-k">Load <small>(tap more than one band to combine them)</small></span>
                <div class="fp-loads" aria-label="Bands: tap more than one to combine them">${this.BANDS.map(b => `<button type="button" class="fp-load ${picked.includes(b) ? 'on' : ''} fp-band-${b.split(' ')[0]}" data-fp="load" data-val="${b}" aria-pressed="${picked.includes(b)}">${b.split(' ')[0]}</button>`).join('')}
                <input type="text" class="form-input fp-kg" data-fp-f="kg" placeholder="kg" value="${isKg ? this.esc(load.replace(/\s*kg$/, '')) : ''}" inputmode="decimal" aria-label="Weight in kg"></div></div>
            <div class="fp-sheet-row"><span class="fp-sheet-k">Reps left in the tank <small>(optional)</small></span>
                <div class="fp-rirs">${['0', '1', '2', '3+'].map(r => `<button type="button" class="fp-rir ${prev && String(prev.rir) === r.replace('+', '') ? 'on' : ''}" data-fp="rir" data-val="${r.replace('+', '')}">${r}</button>`).join('')}</div></div>
            <div class="fp-sheet-actions"><button type="button" class="btn btn-paper btn-primary btn-lg" data-fp="save-set">Done</button></div>`);
        this._pick = { step: s, reps: sel, load, rir: prev ? prev.rir : null };
    },

    async saveSet() {
        const p = this._pick;
        const kg = this.el.querySelector('[data-fp-f="kg"]');
        // A typed rep count (for anything past the buttons) wins over the highlighted button
        const more = this.el.querySelector('[data-fp-f="reps-more"]');
        if (more && more.value.trim() !== '') {
            const n = Math.round(+more.value);
            if (Number.isFinite(n) && n >= 0) p.reps = Math.min(n, 500);
        }
        let load = p.load;
        if (kg && kg.value.trim()) load = `${parseFloat(kg.value)} kg`;
        const s = p.step;
        const res = await this.logSet(s, { reps_done: p.reps, load, rir: p.rir });
        if (res.status !== 'success') return;
        this.closeSheet();
        // Struggling: reps below the range on 2 sets of a move
        if (p.reps < s.target.reps[0]) {
            this.struggle[s.exercise_id] = (this.struggle[s.exercise_id] || 0) + 1;
            if (this.struggle[s.exercise_id] === 2) { this._offerEasier = s; }
        }
        if (this.idx === this.steps.indexOf(s)) await this.next(true);
        if (this._offerEasier) { const x = this._offerEasier; this._offerEasier = null; this.offerEasier(x); }
    },

    offerEasier(s) {
        if (this.promptedThisRest) return;
        this.promptedThisRest = true;
        const reg = (this.data.meta.regressions || {})[s.exercise_id];
        this.sheet(`<h5>That one&rsquo;s tough today</h5><p class="fp-muted">No problem. Pick what helps:</p>
            <div class="fp-sheet-actions fp-stack">
                ${reg ? `<button type="button" class="btn btn-paper btn-primary" data-fp="easier" data-ex="${this.esc(s.exercise_id)}">Switch to ${this.esc(reg.name)}</button>` : ''}
                <button type="button" class="btn btn-paper" data-fp="drop-round" data-ex="${this.esc(s.exercise_id)}">Drop the last round</button>
                <button type="button" class="btn btn-paper" data-fp="close-sheet">Keep going</button></div>`);
    },

    rewriteAhead(fn) {
        const ahead = this.steps.slice(this.idx + 1);
        const kept = fn(ahead);
        // no two rests in a row, none at the end
        const clean = [];
        kept.forEach(x => { if (!(x.kind === 'rest' && (!clean.length || clean[clean.length - 1].kind === 'rest'))) clean.push(x); });
        while (clean.length && clean[clean.length - 1].kind === 'rest') clean.pop();
        this.steps = this.steps.slice(0, this.idx + 1).concat(clean).map((x, i) => ({ ...x, index: i }));
        this.api('put', `${this.base()}/state/`, { steps: this.steps });
        this.renderStep();
    },

    switchEasier(exId) {
        const reg = (this.data.meta.regressions || {})[exId];
        if (!reg) return;
        this.rewriteAhead(ahead => ahead.map(x => x.exercise_id === exId
            ? { ...x, exercise_id: reg.id, title: x.title.replace(/^[^·]+/, reg.name + ' ') } : x));
        this.toast(`Switched to ${reg.name}`);
    },

    dropLastRound(exId) {
        const cur = this.steps.find(x => x.exercise_id === exId);
        if (!cur) return;
        const block = cur.segment;
        const maxRound = Math.max(...this.steps.filter(x => x.segment === block && x.round).map(x => x.round));
        this.rewriteAhead(ahead => ahead.filter(x => !(x.segment === block && x.round === maxRound)));
        this.toast('Last round dropped');
    },

    // ── Sheets ────────────────────────────────────────────────
    sheet(html) {
        const sh = this.el.querySelector('[data-fp-el="sheet"]');
        sh.innerHTML = `<div class="fp-sheet-card">${html}</div>`;
        sh.hidden = false;
        const f = sh.querySelector('button.on, input, button');
        if (f) setTimeout(() => f.focus(), 30);
        if (typeof resizeInputs === 'function') resizeInputs(sh);
    },

    closeSheet() {
        const sh = this.el && this.el.querySelector('[data-fp-el="sheet"]');
        if (!sh || sh.hidden) return false;
        sh.hidden = true;
        sh.innerHTML = '';
        return true;
    },

    guide() {
        const s = this.step();
        const ex = this.exInfo(s.exercise_id) || this.exInfo(s.next_exercise_id);
        if (!ex) return;
        this.sheet(`<h5>${this.esc(ex.name)}</h5>
            <ol>${(ex.steps || []).map(x => `<li>${this.esc(x)}</li>`).join('')}</ol>
            ${ex.avoid && ex.avoid.length ? `<h6>Avoid</h6><ul>${ex.avoid.map(x => `<li>${this.esc(x)}</li>`).join('')}</ul>` : ''}
            ${ex.breathing ? `<p class="fp-muted"><i class="fas fa-wind"></i> ${this.esc(ex.breathing)}</p>` : ''}
            <div class="fp-sheet-actions">
                ${ex.video_url ? `<a class="btn btn-paper" href="${ex.video_url}" target="_blank" rel="noopener"><i class="fas fa-play-circle me-1"></i>Video</a>` : ''}
                <button type="button" class="btn btn-paper" data-fp="hurts"><i class="fas fa-band-aid me-1"></i>Something hurts</button>
                <button type="button" class="btn btn-paper btn-primary" data-fp="close-sheet">Back</button></div>`);
    },

    hurts() {
        const joints = [['knee', 'Knee'], ['lower_back', 'Lower back'], ['shoulder', 'Shoulder'], ['wrist', 'Wrist'], ['neck', 'Neck'], ['hip', 'Hip'], ['ankle', 'Ankle']];
        this.sheet(`<h5>What hurts?</h5><p class="fp-muted">Moves that load it will switch to an easier version or drop out, today and in the rest of your plan. If the pain is sharp or doesn&rsquo;t settle, stop and see a doctor.</p>
            <div class="fp-loads">${joints.map(([k, l]) => `<button type="button" class="fp-load" data-fp="joint" data-val="${k}">${l}</button>`).join('')}</div>
            <div class="fp-sheet-actions"><button type="button" class="btn btn-paper" data-fp="close-sheet">Cancel</button></div>`);
    },

    async pain(joint) {
        const res = await this.api('post', 'board/api/fitness/pain/', { joint });
        if (res.status !== 'success') return;
        this.closeSheet();
        if (res.data.session) {
            const keepIdx = this.idx;
            this.data = res.data.session;
            this.steps = this.data.steps;
            this.idx = Math.min(keepIdx, this.steps.length - 1);
            this.renderStep();
        }
        const n = Object.keys(res.data.changes || {}).length;
        this.toast(n ? `${n} move${n > 1 ? 's' : ''} changed for your ${joint.replace('_', ' ')}` : 'Nothing in your plan loads that joint');
    },

    askClose() {
        if (!this.data) return this.hide();
        const pct = Math.round(this.progressShare() * 100);
        const mins = Math.max(1, Math.round(this.remainingSeconds() / 60));
        const what = this.mode === 'workout' ? `${pct}% done, just ${mins} min left` : `${pct}% done`;
        // The first button is the cancel: a stray tap on × must never cost the session
        const focus = this.mode === 'focus';
        this.sheet(`<h5>${what}</h5>
            <div class="fp-sheet-actions fp-stack">
                <button type="button" class="btn btn-paper btn-primary" data-fp="close-sheet">Keep going</button>
                ${focus ? '' : '<button type="button" class="btn btn-paper" data-fp="lighter">Finish lighter</button>'}
                <button type="button" class="btn btn-paper" data-fp="later">${focus ? 'Pause and minimise' : 'Save and resume later'}</button>
                <button type="button" class="btn btn-paper" data-fp="end">${focus ? 'End session' : 'End anyway'}</button></div>`);
    },

    /** On a cardio step, or resting right before one: offer to skip the whole cardio block. */
    cardioAhead(s) {
        if (this.mode !== 'workout') return false;
        if (s.block === 'cardio') return true;
        const nxt = s.kind === 'rest' ? this.coachWork(this.idx, 1) : null;
        return !!(nxt && nxt.block === 'cardio');
    },

    /** Cardio is an extra: skipping it still completes the workout (the server leaves it out of the count). */
    skipCardio() {
        const onCardio = (this.step() || {}).block === 'cardio';
        this.rewriteAhead(ahead => ahead.filter(x => x.block !== 'cardio'));
        const n = this.coachName();
        this.toast('Cardio skipped. The workout still counts as complete.');
        this.speak(`Cardio skipped${n ? `, ${n}` : ''}. Straight to the cool-down.`);
        if (onCardio) this.go(this.idx + 1);
    },

    /** "Ready for <harder move>": swap it in from the next session on; its family may level up. */
    async takeProgression(btn) {
        btn.disabled = true;
        const res = await apiClient.post('board/api/fitness/progression/', { exercise: btn.dataset.ex, to_exercise: btn.dataset.to }, { silent: true });
        if (res.status !== 'success') { btn.disabled = false; return this.toast(typeof res.error === 'string' ? res.error : 'Could not switch'); }
        const d = res.data;
        btn.outerHTML = '<span class="fp-muted"><i class="fas fa-check"></i> Switched</span>';
        const n = this.coachName();
        this.toast(d.level_up ? `${d.name} from next time. ${(d.level && (d.level.families || []).find(f => f.family === d.family) || {}).name || 'That family'} moves up a level!` : `${d.name} from next time.`);
        if (d.level_up) { this.cue('chime'); this.speak(`Level up${n ? `, ${n}` : ''}! ${d.name} from next time.`); }
    },

    finishLighter() {
        // Skip the remaining accessory (circuits), cardio and the cool-down
        const skip = ['circuit', 'cardio', 'cooldown'];
        const cardio = this.steps.slice(this.idx + 1).some(x => x.block === 'cardio');
        this.rewriteAhead(ahead => ahead.filter(x => !skip.includes(x.block)));
        this.closeSheet();
        this.toast(`Lighter finish: accessories${cardio ? ', cardio' : ''} and cool-down skipped`);
    },

    // ── Finish ────────────────────────────────────────────────
    async finish(mode) {
        clearInterval(this._timer);
        this._timer = null;
        this.closeSheet();
        if (this.mode === 'focus') {
            if (this.minimised || this.el.hidden) this.show();
            this._lastLocal = Date.now();
            const res = await apiClient.post(`${this.base()}/finish/`, {}, { silent: true });
            if (res.status !== 'success') return this.endedElsewhere();   // another device finished it
            this.focusEnd(res.data);
            if (res.data.gamification) document.dispatchEvent(new CustomEvent('gamification', { detail: res.data.gamification }));
            this.loadFocusedToday();
            return;
        }
        const res = await this.api('post', `${this.base()}/finish/`, { mode });
        if (res.status === 'success') this.workoutEnd(res.data);
    },

    workoutEnd(s) {
        const sm = s.summary || {};
        const sug = Object.values(sm.suggestions || {});
        const partial = s.status !== 'completed';
        if (typeof Exercise3D !== 'undefined') Exercise3D.unmount(this.el.querySelector('.fp-visual'));
        this.el.querySelector('[data-fp-el="segments"]').innerHTML = '';
        const stats = `<div class="fp-stats">
                <div><b>${this.fmt(sm.duration_seconds || 0)}</b><span>time</span></div>
                <div><b>${sm.sets_done || 0}/${sm.sets_planned || 0}</b><span>sets</span></div>
                <div><b>${sm.total_reps || 0}</b><span>reps</span></div>
                <div><b>~${s.est_kcal || 0}</b><span>kcal (estimate)</span></div>
                ${!partial ? `<div><b><i class="fas fa-fire"></i> ${sm.streak || 0}</b><span>day streak</span></div>` : ''}
                ${(sm.prs || []).length ? `<div><b><i class="fas fa-trophy"></i> ${sm.prs.length}</b><span>record${sm.prs.length === 1 ? '' : 's'}</span></div>` : ''}
            </div>`;
        const extras = `${(sm.prs || []).length ? `<div class="fp-end-sec"><h6><i class="fas fa-trophy"></i> Personal records</h6><ul>${sm.prs.map(p => `<li>${this.esc(p)}</li>`).join('')}</ul></div>` : ''}
            ${sug.length ? `<div class="fp-end-sec"><h6>Next time</h6><ul>${sug.map(x => `<li>${this.esc((this.exInfo(x.exercise) || {}).name || x.exercise)}: ${this.esc(x.text)}${x.type === 'up' && x.to_exercise
                ? ` <button type="button" class="btn btn-paper btn-sm fp-chip" data-fp="progress" data-ex="${this.esc(x.exercise)}" data-to="${this.esc(x.to_exercise)}"><i class="fas fa-arrow-up me-1"></i>Switch</button>` : ''}</li>`).join('')}</ul></div>` : ''}
            ${this.stickersNewHtml(sm.stickers_new)}`;
        let html;
        if (partial) {
            const why = sm.duration_ok === false
                ? 'That was quicker than the plan allows, so it&rsquo;s saved without XP.'
                : `You did ${sm.sets_done || 0} of ${sm.sets_planned || 0} sets. Every set still counts toward your progress.`;
            html = `<div class="fp-end">
                <div class="fp-end-icon"><i class="fas fa-floppy-disk"></i></div>
                <h2>Saved as partial</h2>
                <p class="fp-muted">${why}</p>
                ${stats}
                <p class="fp-muted small">Do at least half the sets, over at least half the planned time, to earn XP and keep the streak.</p>
                ${extras}
                <div class="fp-pre-actions">${this.stravaButton(s)}
                    <button type="button" class="btn btn-paper btn-primary btn-lg" data-fp="done-close">Done</button></div>
            </div>`;
        } else {
            const lines = ['Workout crushed!', 'Reps banked!', 'Strong work!', 'That&rsquo;s a wrap!', 'You showed up!'];
            const lv = s.level;
            const bar = lv ? `<div class="fp-level" aria-label="Level ${lv.level}, ${lv.max ? 'top level' : `${lv.span - lv.into} XP to the next level`}">
                    <div class="fp-level-row"><span>Level ${lv.level} &middot; ${this.esc(lv.name || '')}</span>
                        <span>${lv.max ? 'Top level' : `${lv.span - lv.into} XP to level ${lv.level + 1}`}</span></div>
                    <div class="fp-level-bar"><span data-fp-el="level-fill" style="width:${lv.max ? 100 : Math.round(100 * Math.max(0, lv.into - (s.xp || 0)) / lv.span)}%"
                        data-to="${lv.max ? 100 : Math.round(100 * lv.into / lv.span)}"></span></div>
                </div>` : '';
            html = `<div class="fp-end fp-end-win">
                <div class="fp-end-badge"><i class="fas fa-medal"></i></div>
                <h2>${lines[Math.floor(Math.random() * lines.length)]}</h2>
                <p class="fp-muted mb-0">${this.esc(s.name || 'Workout')} done${sm.streak ? ` &middot; ${sm.streak}-day streak` : ''}</p>
                ${s.xp ? `<div class="fp-xp-big" aria-label="${s.xp} XP earned">+<span data-fp-el="xp-count">0</span> XP</div>` : ''}
                ${bar}
                ${stats}
                ${extras}
                <div class="fp-pre-actions">
                    ${typeof SharePoster !== 'undefined' ? '<button type="button" class="btn btn-paper btn-lg" data-fp="share-workout"><i class="fas fa-share-nodes me-1"></i>Share</button>' : ''}
                    ${this.stravaButton(s, true)}
                    <button type="button" class="btn btn-paper btn-primary btn-lg" data-fp="done-close">Done</button></div>
            </div>`;
        }
        this.el.querySelector('.fp-body').innerHTML = html;
        this._ended = s;
        // Achievements and level-ups pop after Done, so they don't cover this screen
        this._pendingGami = s.gamification || null;
        if (!partial) {
            this.cue('chime');
            const n = this.coachName();
            this.speak(n ? `That's the workout, ${n}. Great work today.` : 'Workout done. Great work.');
            this.party(s);
        }
        this.data = null;
    },

    /** Confetti, the XP counting up and the level bar filling. Skipped with reduced motion. */
    party(s) {
        const still = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        const count = this.el.querySelector('[data-fp-el="xp-count"]');
        const fill = this.el.querySelector('[data-fp-el="level-fill"]');
        if (still) {
            if (count) count.textContent = s.xp;
            if (fill) fill.style.width = `${fill.dataset.to}%`;
            return;
        }
        if (typeof SharePoster !== 'undefined' && SharePoster.confetti) {
            const c = document.createElement('canvas');
            c.className = 'fp-confetti';
            c.setAttribute('aria-hidden', 'true');
            this.el.appendChild(c);
            const stop = SharePoster.confetti(c);
            setTimeout(() => { stop(); c.remove(); }, 3200);
        }
        if (count) {
            const t0 = performance.now(), dur = 900;
            const step = (now) => {
                const k = Math.min(1, (now - t0) / dur);
                count.textContent = Math.round(s.xp * (1 - Math.pow(1 - k, 3)));
                if (k < 1) requestAnimationFrame(step);
            };
            requestAnimationFrame(step);
        }
        if (fill) setTimeout(() => { fill.style.width = `${fill.dataset.to}%`; }, 500);
    },

    shareWorkout() {
        const s = this._ended;
        if (!s) return;
        // The PRD poster (photo, filters, layouts, stickers) when loaded; the simple card otherwise
        if (typeof ActivityPoster !== 'undefined') return ActivityPoster.openWorkout(s);
        if (typeof SharePoster === 'undefined') return;
        const sm = s.summary || {};
        SharePoster.open({
            kind: 'workout', tag: String(s.id), label: 'Workout done', title: s.name || 'Workout',
            subtitle: sm.streak ? `${sm.streak}-day streak` : 'Another session in the bank.', icon: 'fas fa-dumbbell',
            stats: [this.fmt(sm.duration_seconds || 0), `${sm.sets_done || 0} sets`, `${sm.total_reps || 0} reps`, s.xp ? `+${s.xp} XP` : ''],
            dateLabel: new Date(s.date + 'T00:00').toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' }),
            shareText: `Finished ${s.name || 'a workout'} on Make Your Reps.`,
        });
    },

    stickersNewHtml(keys) {
        if (!keys || !keys.length || typeof ActivityPoster === 'undefined') return '';
        return `<div class="fp-stickers-new">${keys.map(k => `<img alt="" src="data:image/svg+xml;charset=utf-8,${encodeURIComponent(ActivityPoster.art[k] || '')}"><span>New sticker: <b>${this.esc(ActivityPoster.stickerName(k))}</b></span>`).join('')}</div>`;
    },

    stravaButton(s, large = false) {
        const st = s.strava || {};
        const lg = large ? ' btn-lg' : '';
        if (!st.connected) return '';
        if (st.activity_id) return `<a class="btn btn-paper${lg}" href="https://www.strava.com/activities/${encodeURIComponent(st.activity_id)}" target="_blank" rel="noopener"><i class="fab fa-strava me-1"></i>View on Strava</a>`;
        if (st.always && s.status === 'completed') return `<span class="fp-muted small"><i class="fab fa-strava me-1"></i>Saving to Strava…</span>`;
        return `<button type="button" class="btn btn-paper${lg}" data-fp="strava" data-id="${s.id}"><i class="fab fa-strava me-1"></i>Save to Strava</button>`;
    },

    async saveToStrava(btn) {
        btn.disabled = true;
        btn.innerHTML = '<i class="fab fa-strava me-1"></i>Saving…';
        const res = await apiClient.post(`board/api/integrations/strava/workouts/${btn.dataset.id}/`, {});
        if (res.status === 'success') {
            const a = document.createElement('a');
            a.className = btn.className; a.target = '_blank'; a.rel = 'noopener'; a.href = res.data.url;
            a.innerHTML = '<i class="fab fa-strava me-1"></i>View on Strava';
            btn.replaceWith(a);
        } else {
            btn.disabled = false;
            btn.innerHTML = '<i class="fab fa-strava me-1"></i>Save to Strava';
            this.toast(res.error || 'Could not save to Strava');
        }
    },

    focusEnd(s) {
        const linked = s.task || s.habit || s.routine_entry;
        this.el.querySelector('[data-fp-el="segments"]').innerHTML = '';
        this.el.querySelector('.fp-body').innerHTML = `<div class="fp-end">
            <div class="fp-end-icon"><i class="fas fa-brain"></i></div>
            <h2>Focus session done</h2>
            <div class="fp-stats">
                <div><b>${s.focus_minutes}</b><span>focused min</span></div>
                <div><b>${s.completed_cycles}</b><span>cycles</span></div>
                <div><b>${s.interruptions}</b><span>distractions</span></div>
                ${s.parked ? `<div><b>${s.parked}</b><span>parked</span></div>` : ''}
                ${s.xp ? `<div><b>+${s.xp}</b><span>XP</span></div>` : ''}
            </div>
            ${this.stickersNewHtml(s.stickers_new)}
            ${s.focus_minutes ? `<div class="fp-end-share"><button type="button" class="btn btn-paper" data-fp="poster-focus"><i class="fas fa-image me-1"></i>Make poster</button></div>` : ''}
            ${linked ? `<div class="form-check fp-tick"><input class="form-check-input" type="checkbox" id="fp-tick" checked><label class="form-check-label" for="fp-tick">Mark &ldquo;${this.esc(s.title)}&rdquo; done</label></div>` : ''}
            <div class="fp-pre-actions"><button type="button" class="btn btn-paper btn-primary btn-lg" data-fp="done-focus" data-id="${s.id}">Done</button></div>
        </div>`;
        this._focusEnded = s;
        this.cue('chime');
        this.data = null;
        this.renderOutside();
    },

    // ── Sync between devices ──────────────────────────────────
    sig(sess) {
        const st = (sess && sess.state) || {};
        return [sess && sess.id, st.index, st.step_started_at, !!sess.paused, sess.paused_at || ''].join('|');
    },

    startSync() {
        if (this._syncT) return;
        let n = 0;
        // Every 15 s with a session on screen; every minute otherwise, to pick up one started elsewhere
        this._syncT = setInterval(() => {
            n++;
            if (document.hidden) return;
            if ((this.mode === 'focus' && this.data) || n % 4 === 0) this.poll();
        }, 15000);
        document.addEventListener('visibilitychange', () => { if (!document.hidden) { this.poll(); this.loadFocusedToday(); } });
        setTimeout(() => this.poll(), 1200);
    },

    async poll() {
        if (this._polling || (this.mode === 'workout' && this.data)) return;
        const quiet = () => this._inflight || Date.now() - this._lastLocal < 3000;
        if (quiet()) return;
        this._polling = true;
        try {
            const res = await apiClient.get('board/api/focus/sessions/active/', { silent: true });
            if (res.status !== 'success' || quiet() || (this.mode === 'workout' && this.data)) return;
            const p = res.data;
            const mine = this.mode === 'focus' && this.data ? this.data.session.id : null;
            if (!p) { if (mine) this.endedElsewhere(); return; }
            if (p.session.id !== mine) {
                // Started on another device: show it big only if the focus start screen is open here
                return this.open('focus', { ...p, resumed: false }, { minimised: !this._preStart });
            }
            this.applyServer(p.session);
        } finally {
            this._polling = false;
        }
    },

    applyServer(sess) {
        if (!this.data || sess.id !== this.data.session.id) return;
        if (sess.now) this._skew = Date.parse(sess.now) - Date.now();
        const sig = this.sig(sess);
        Object.assign(this.data.session, sess);
        if (sig === this._sig) return;
        this._sig = sig;
        const st = sess.state || {};
        const idx = Math.min(st.index || 0, this.steps.length - 1);
        const moved = idx !== this.idx;
        this.idx = idx;
        this.stepStart = st.step_started_at ? Date.parse(st.step_started_at) : this.now();
        this.paused = !!sess.paused;
        this.pausedAt = sess.paused_at ? Date.parse(sess.paused_at) : this.now();
        this.extra = 0;
        if (moved) { this.beeped = {}; this.renderStep(); }
        const c = this.el && this.el.querySelector('[data-fp-el="intr"]');
        if (c) c.textContent = sess.interruptions || 0;
        this.renderClock();
    },

    endedElsewhere() {
        clearInterval(this._timer);
        this._timer = null;
        const wasMin = this.minimised;
        this.data = null;
        if (this.el && !this.el.hidden) this.hide();
        this.minimised = false;
        this.renderOutside();
        this.loadFocusedToday();
        if (wasMin) this.outsideToast('Focus session ended', 'It was finished on another device.');
    },

    // ── Outside the player: Today card + footer bar ───────────
    async loadFocusedToday() {
        if (typeof getDate !== 'function') return;
        const res = await apiClient.get(`board/api/daily_data/${getDate(new Date())}/`, { silent: true });
        if (res.status !== 'success' || !res.data) return;
        this.focusedToday = res.data.focus_minutes || 0;
        const el = document.getElementById('pomodoro-focused-today');
        if (el) {
            const h = Math.floor(this.focusedToday / 60), m = this.focusedToday % 60;
            el.textContent = this.focusedToday ? `${h ? `${h}h ` : ''}${m}m focused today` : '';
        }
    },

    /** For the greeting: is focus running, and how much was done today. */
    greetingState() {
        const s = this.mode === 'focus' && this.data ? this.step() : null;
        return { todayFocusMinutes: this.focusedToday,
            state: s ? { running: !this.paused, mode: s.kind === 'focus' ? 'focus' : 'break' } : null };
    },

    renderOutside() {
        const on = !!(this.mode === 'focus' && this.data && this.step());
        const ud = (typeof AppConfig !== 'undefined' && AppConfig.userDetail) || {};
        const s = on ? this.step() : null;
        const label = !on ? 'Focus' : s.kind === 'focus' ? s.title : s.title || 'Break';
        const time = on ? this.fmt(Math.ceil(this.duration(s) - this.elapsedInStep())) : this.fmt((ud.pomodoro_focus || 25) * 60);
        const showMini = on && this.minimised;
        const cycles = on ? (this.data.session.plan || {}).cycles || 1 : ud.pomodoro_cycles || 4;
        const done = on ? this.steps.slice(0, this.idx).filter(x => x.kind === 'focus').length : 0;
        const cur = on && s.kind === 'focus' ? s.cycle : 0;
        const key = [on, label, time, this.paused, showMini, cycles, done, cur].join('|');
        if (key === this._outKey) return;
        this._outKey = key;
        const $ = (id) => document.getElementById(id);
        const icon = (n) => `<i class="fas ${n}"></i>`;
        if ($('pomodoro-mode')) $('pomodoro-mode').textContent = on && this.paused ? `${label} · paused` : label;
        if ($('pomodoro-time')) $('pomodoro-time').textContent = time;
        const start = $('focus-card-start');
        if (start) {
            start.innerHTML = icon(on ? 'fa-expand' : 'fa-play');
            start.title = on ? 'Open focus mode' : 'Start focus';
            start.setAttribute('aria-label', start.title);
        }
        const pause = $('focus-card-pause');
        if (pause) { pause.hidden = !on; pause.innerHTML = icon(this.paused ? 'fa-play' : 'fa-pause'); }
        const dots = $('pomodoro-cycles');
        if (dots) {
            let h = '';
            for (let i = 1; i <= cycles; i++) h += `<span class="cycle-dot ${i <= done ? 'done' : ''} ${i === cur ? 'current' : ''}"></span>`;
            dots.innerHTML = h;
        }
        const fc = $('footer-copyright'), fp = $('footer-pomodoro');
        if (fc) fc.style.display = showMini ? 'none' : '';
        if (fp) fp.style.display = showMini ? '' : 'none';
        if (showMini) {
            $('pomo-mini-mode').textContent = on && this.paused ? `${label} · paused` : label;
            $('pomo-mini-time').textContent = time;
            const mp = $('pomo-mini-start');
            if (mp) mp.innerHTML = icon(this.paused ? 'fa-play' : 'fa-pause');
        }
        if (this._baseTitle === null) this._baseTitle = document.title;
        document.title = showMini ? `${this.paused ? '⏸ ' : ''}${time} ${label} · ${this._baseTitle}` : this._baseTitle;
    },

    // ── Clicks ────────────────────────────────────────────────
    async onClick(b) {
        const a = b.dataset.fp;
        const s = this.step();
        switch (a) {
            case 'close': return this.data ? this.askClose() : this.hide();
            case 'minimise': return this.minimise();
            case 'expand': return this.expand();
            case 'focus-card': return this.mode === 'focus' && this.data ? this.expand() : this.startFocus({});
            case 'mini-pause': return this.mode === 'focus' && this.data && this.togglePause();
            case 'voice-pick': return this.openVoicePicker();
            case 'voice-set': return this.setVoiceName(b.dataset.name || '');
            case 'voice': {
                const order = ['quiet', 'full', 'off'];
                this.setVoice(order[(order.indexOf(this.voice()) + 1) % 3]);
                this.renderVoice();
                return this.toast(`Coach voice: ${this.voice()}`);
            }
            case 'focus-entry':
                return this.startFocus({ task: b.dataset.task ? +b.dataset.task : undefined,
                    routine_entry: b.dataset.entry ? +b.dataset.entry : undefined, title: b.dataset.title });
            case 'go-workout': {
                const res = await this.api('post', 'board/api/fitness/workouts/start/', {});
                if (res.status === 'success') this.open('workout', res.data);
                return;
            }
            case 'log-instead': this.hide(); return Fitness.logWorkoutDialog();
            case 'go-focus': {
                const body = { ...(this._focusOpts || {}) };
                this.el.querySelectorAll('[data-fp-plan]').forEach(i => { body[i.dataset.fpPlan] = +i.value; });
                const res = await this.api('post', 'board/api/focus/sessions/', body);
                if (res.status === 'success') this.open('focus', res.data);
                return;
            }
            case 'pause': return this.togglePause();
            case 'restart': return this.restartStep();
            case 'prev': return this.prev();
            case 'next': return this.next(false);
            case 'done': return s && this.repPicker(s);
            case 'log': {
                // The set on screen, or (during a rest) the set just done
                let t = s;
                if (s && s.kind === 'rest') for (let i = this.idx - 1; i >= 0; i--) if (this.steps[i].exercise_id) { t = this.steps[i]; break; }
                return t && t.exercise_id && this.repPicker(t);
            }
            case 'rep':
                this._pick.reps = +b.dataset.val;
                { const more = this.el.querySelector('[data-fp-f="reps-more"]'); if (more) more.value = ''; }
                b.parentElement.querySelectorAll('.fp-rep').forEach(x => { x.classList.toggle('on', x === b); x.setAttribute('aria-checked', x === b); });
                return;
            case 'load': {
                // Bands combine: tap more than one ("red + green band")
                const on = !b.classList.contains('on');
                b.classList.toggle('on', on);
                b.setAttribute('aria-pressed', on);
                const picked = [...this.el.querySelectorAll('.fp-load.on')].map(x => x.dataset.val);
                this._pick.load = this.bandLoad(picked);
                { const kg = this.el.querySelector('[data-fp-f="kg"]'); if (kg) kg.value = ''; }
                return;
            }
            case 'rir':
                this._pick.rir = this._pick.rir === +b.dataset.val ? null : +b.dataset.val;
                this.el.querySelectorAll('.fp-rir').forEach(x => x.classList.toggle('on', x === b && this._pick.rir != null));
                return;
            case 'save-set': return this.saveSet();
            case 'save-timed': {
                const v = +this.el.querySelector('[data-fp-f="seconds"]').value;
                const res = await this.logSet(s, { seconds_done: v });
                if (res.status === 'success') { this.closeSheet(); if (s.advance !== 'auto') this.next(true); }
                return;
            }
            case 'heavier':
                this.loads[s.exercise_id] = b.dataset.load;
                b.classList.add('on');
                return this.toast(`Load set to ${b.dataset.load}`);
            case 'more-rest':
                this.extra += 15;
                this.restExt += 1;
                this.beeped = {};
                if (this.restExt >= 2) {
                    const prevEx = [...this.steps.slice(0, this.idx)].reverse().find(x => x.exercise_id && !x.warmup);
                    if (prevEx) this.offerEasier(prevEx);
                }
                return this.renderClock();
            case 'guide': return this.guide();
            case 'hurts': return this.hurts();
            case 'joint': return this.pain(b.dataset.val);
            case 'easier': this.closeSheet(); return this.switchEasier(b.dataset.ex);
            case 'drop-round': this.closeSheet(); return this.dropLastRound(b.dataset.ex);
            case 'close-sheet': return this.closeSheet();
            case 'lighter': return this.finishLighter();
            case 'skip-cardio': return this.skipCardio();
            case 'progress': return this.takeProgression(b);
            case 'later':
                if (!this.paused) this.togglePause();
                this.closeSheet();
                return this.hide();
            case 'end': return this.finish('end');
            case 'done-close': {
                const g = this._pendingGami;
                this._pendingGami = null;
                this.el.querySelectorAll('.fp-confetti').forEach(c => c.remove());
                this.hide();
                if (g) document.dispatchEvent(new CustomEvent('gamification', { detail: g }));
                return;
            }
            case 'share-workout': return this.shareWorkout();
            case 'strava': return this.saveToStrava(b);
            case 'poster-focus': return this._focusEnded && typeof ActivityPoster !== 'undefined' && ActivityPoster.openFocus(this._focusEnded);
            case 'park': return this.sheet(`<h5>Park a thought</h5><p class="fp-muted">It goes to your todos. Back to focus.</p>
                <input type="text" class="form-control" data-fp-f="thought" maxlength="200" placeholder="Call the bank about the card">
                <div class="fp-sheet-actions"><button type="button" class="btn btn-paper" data-fp="close-sheet">Cancel</button>
                <button type="button" class="btn btn-paper btn-primary" data-fp="save-thought">Park it</button></div>`);
            case 'save-thought': {
                const t = this.el.querySelector('[data-fp-f="thought"]').value.trim();
                if (!t) return;
                const res = await this.api('post', `${this.base()}/park/`, { text: t });
                if (res.status === 'success') { this.closeSheet(); this.toast('Parked in your todos'); }
                return;
            }
            case 'distracted': {
                const res = await this.api('post', `${this.base()}/distracted/`, {});
                if (res.status === 'success') {
                    this.data.session.interruptions = res.data.interruptions;
                    const c = this.el.querySelector('[data-fp-el="intr"]');
                    if (c) c.textContent = res.data.interruptions;
                    this.toast('Noted. Back to it.');
                }
                return;
            }
            case 'done-focus': {
                const tick = this.el.querySelector('#fp-tick');
                if (tick && tick.checked && this._focusEnded) {
                    await this.api('post', `board/api/focus/sessions/${this._focusEnded.id}/tick/`, {});
                }
                this._focusEnded = null;
                return this.hide();
            }
        }
    },
};

if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => FocusPlayer.init());
else FocusPlayer.init();
