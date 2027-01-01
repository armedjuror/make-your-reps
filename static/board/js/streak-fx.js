/**
 * streak-fx.js — the streak moments: it went up, a freeze held it, or it broke.
 * The server says what hasn't been shown yet. Identical in the web app and extension.
 */
const StreakFx = {
    FLAME: 'M50 6c5 22 30 30 30 56a30 30 0 0 1-60 0c0-15 10-19 10-34 10 5 15 10 15 20 6-10 11-22 5-42z',
    CORE: 'M50 52c3 10 14 14 14 24a14 14 0 0 1-28 0c0-9 8-12 14-24z',
    queue: [],
    open: false,

    schedule(wait = 700) {
        clearTimeout(this.timer);
        this.timer = setTimeout(() => this.check(), wait);
    },

    async check() {
        if (this.open || this.busy) return;
        this.busy = true;
        const res = await apiClient.get('board/api/streak_events/', { silent: true });
        this.busy = false;
        if (!res || res.status !== 'success' || !res.data.events.length) return;
        this.data = res.data;
        this.queue = res.data.events.slice();
        this.next();
    },

    /** Something else owns the screen: a dialog, a poster, the workout player, setup or the tour. */
    blocked() {
        return document.hidden || document.body.classList.contains('fp-open')
            || !!document.querySelector('.modal.show, .sp-overlay, .sfx-overlay, .start, .tour-box');
    },

    next() {
        if (!this.queue.length) return;
        if (this.blocked()) { this.open = true; clearTimeout(this.wait); this.wait = setTimeout(() => this.next(), 900); return; }
        this.open = true;
        this.show(this.queue.shift());
    },

    /** How freezes work and the ways to earn the next one. */
    async freezeInfo() {
        if (document.querySelector('.sfx-overlay')) return;
        await Gamification.load();
        const g = Gamification.data, r = g && g.freeze_rules;
        if (!r) return;
        const days = (n) => `${n} day${n === 1 ? '' : 's'} to go`;
        const next = Gamification.nextTrophy(g);
        const toGo = g.xp_needed - g.xp_in_level;
        const ways = [
            ['fire', 'Every 7 days in a row', days(r.next_streak_in)],
            ['fire', 'A bonus at every 30 days in a row', days(r.next_month_in)],
            ['star', 'Reach a new level', toGo > 0 ? `${UI.n(toGo)} points to level ${g.level + 1}` : 'Top level reached'],
            ['progress', 'Earn a trophy', next ? `${UI.esc(next.next.title)}: ${next.next.have} of ${next.next.target}` : 'All earned'],
        ];
        const box = document.createElement('div');
        box.className = 'sfx-overlay';
        box.innerHTML = `<div class="sfx-card" role="dialog" aria-modal="true" aria-labelledby="sfx-title">
            <h2 id="sfx-title">${r.have} of ${r.max} streak freezes</h2>
            <p>A freeze is used by itself when you miss a day, so your streak stays. It can&rsquo;t cover two days in a row</p>
            <ul class="sfx-ways">${ways.map(([i, t, s]) => `<li>${UI.icon(i)}<span><b>${t}</b><small>${s}</small></span></li>`).join('')}</ul>
            ${r.have >= r.max ? '<p>You are full. Anything earned now is not added</p>' : ''}
            <div class="sfx-actions"><button type="button" class="btn-p">Got it</button></div></div>`;
        document.body.appendChild(box);
        const back = document.activeElement;
        const close = () => { document.removeEventListener('keydown', onKey, true); box.remove(); if (back && back.focus) back.focus(); };
        const onKey = (e) => { if (e.key === 'Escape') close(); if (e.key === 'Tab') { e.preventDefault(); box.querySelector('button').focus(); } };
        document.addEventListener('keydown', onKey, true);
        box.addEventListener('click', (e) => { if (e.target === box || e.target.closest('button')) close(); });
        box.querySelector('button').focus();
    },

    weekHtml(ev) {
        const names = ['S', 'M', 'T', 'W', 'T', 'F', 'S'], last = this.data.week.length - 1;
        return `<div class="sfx-week">${this.data.week.map((d, i) => {
            let state = d.state;
            if (ev.type === 'up' && i === last) state = 'met new';
            if (ev.type === 'freeze' && ev.dates.includes(d.date)) state = 'frozen new';
            if (ev.type === 'broken' && d.date === ev.missed_on) state = 'missed new';
            const label = { frozen: 'frozen', missed: 'missed', met: 'done' }[state.split(' ')[0]] || 'not done';
            const mark = state.startsWith('frozen') ? UI.icon('ice') : state.startsWith('met') ? UI.icon('todos') : state.startsWith('missed') ? UI.icon('close') : '';
            return `<span class="${state}" title="${UI.date(d.date)}: ${label}"><small>${names[new Date(d.date + 'T00:00:00').getDay()]}</small><i>${mark}</i></span>`;
        }).join('')}</div>`;
    },

    copy(ev) {
        const days = (n) => `${n} day${n === 1 ? '' : 's'}`;
        if (ev.type === 'up') return { from: ev.from, to: ev.to, title: `${ev.to} day streak`, text: ev.to === 1 ? 'Day one. Come back tomorrow to make it two' : 'Today counts. Keep it going tomorrow', go: 'Continue' };
        if (ev.type === 'freeze') {
            return { from: ev.streak, to: ev.streak, title: 'A streak freeze saved you',
                text: `You missed ${ev.dates.map(d => UI.date(d, { weekday: 'long' })).join(' and ')}, so a freeze kept your ${days(ev.streak)}. ${ev.freezes_left ? `${ev.freezes_left} left` : 'None left'}`, go: 'Continue' };
        }
        const held = ev.saved.length ? 'A freeze held for one day, but not the next. ' : '';
        return { from: ev.lost, to: 0, title: 'Your streak broke', text: `${held}${days(ev.lost)} ended on ${UI.date(ev.missed_on, { weekday: 'long' })}. One rep today starts a new one`, go: 'Start again' };
    },

    show(ev) {
        const c = this.copy(ev), still = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        const box = document.createElement('div');
        box.className = `sfx-overlay sfx-${ev.type}`;
        box.innerHTML = `<div class="sfx-card" role="dialog" aria-modal="true" aria-labelledby="sfx-title">
            <div class="sfx-art" aria-hidden="true"><svg viewBox="0 0 100 100"><g class="sfx-flame"><path class="out" d="${this.FLAME}"/><path class="core" d="${this.CORE}"/></g>
                <path class="sfx-crack" d="M52 8L42 34l14 14-16 18 12 12-6 16"/><g class="sfx-ice"><path d="M50 2l38 22v52L50 98 12 76V24z"/><path d="M50 24v52M28 37l44 26M72 37L28 63"/></g></svg>
                <span class="sfx-sparks">${'<i></i>'.repeat(10)}</span></div>
            <div class="sfx-num" aria-hidden="true">${still ? c.to : c.from}</div>
            <h2 id="sfx-title">${c.title}</h2><p>${c.text}</p>${this.weekHtml(ev)}
            <div class="sfx-actions"><button type="button" class="btn-p" data-sfx="go">${c.go}</button>${ev.type === 'up' && typeof SharePoster !== 'undefined' ? '<button type="button" class="btn-t" data-sfx="share">Share my streak</button>' : ''}</div></div>`;
        document.body.appendChild(box);
        const num = box.querySelector('.sfx-num'), back = document.activeElement;
        if (!still && c.from !== c.to) {
            const t0 = performance.now() + 600, dur = ev.type === 'broken' ? 900 : 350;
            const tick = (t) => {
                const k = Math.min(1, Math.max(0, (t - t0) / dur));
                num.textContent = Math.round(c.from + (c.to - c.from) * k);
                if (k >= 1) { num.classList.add('pop'); return; }
                requestAnimationFrame(tick);
            };
            requestAnimationFrame(tick);
        }
        const close = () => {
            document.removeEventListener('keydown', onKey, true);
            box.remove();
            if (back && back.focus) back.focus();
            this.open = false;
            this.next();
        };
        const onKey = (e) => {
            if (e.key === 'Escape') { e.stopPropagation(); close(); }
            if (e.key === 'Tab') {
                const f = [...box.querySelectorAll('button')], i = f.indexOf(document.activeElement);
                e.preventDefault(); f[(i + (e.shiftKey ? f.length - 1 : 1)) % f.length].focus();
            }
        };
        document.addEventListener('keydown', onKey, true);
        box.addEventListener('click', async (e) => {
            const b = e.target.closest('[data-sfx]');
            if (!b) return;
            const share = b.dataset.sfx === 'share';
            close();
            if (share) { await Gamification.load(); SharePoster.open(Gamification.streakSpec()); }
        });
        box.querySelector('button').focus();
        apiClient.post('board/api/streak_events/', { today: this.data.today, up: ev.type === 'up' }, { silent: true });
    },
};

// Any change the user makes can move the streak, so look again after each one
(function () {
    for (const m of ['post', 'put', 'patch', 'delete']) {
        const send = apiClient[m].bind(apiClient);
        apiClient[m] = async (url, ...rest) => {
            const res = await send(url, ...rest);
            if (/^(board|fitness)\//.test(url) && !url.includes('streak_events')) StreakFx.schedule();
            return res;
        };
    }
    document.addEventListener('click', (e) => { if (e.target.closest('[data-freeze]')) { e.preventDefault(); StreakFx.freezeInfo(); } });
    document.addEventListener('appConfigLoaded', () => StreakFx.schedule(1200));
    document.addEventListener('visibilitychange', () => { if (!document.hidden && apiClient && AppConfig.userDetail) StreakFx.schedule(); });
})();
