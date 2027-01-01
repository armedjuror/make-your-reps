/**
 * gamification.js — Points, levels, streaks, achievements UI
 */

const Gamification = {
    data: null,

    async load() {
        const res = await apiClient.get('board/api/gamification/', { silent: true });
        if (res.status !== 'success') return;
        this.data = res.data;
        try {
            const { current_streak, level_name, total_points, xp_pct, freezes } = res.data;
            localStorage.setItem('mr_gami', JSON.stringify({ current_streak, level_name, total_points, xp_pct, freezes }));
        } catch (e) { /* storage unavailable */ }
        this.renderStatusBar();
    },

    renderStatusBar() { UI.renderStats(this.data); },

    // Called after any action that returns gamification data
    handleResult(result) {
        if (!result) return;
        if (result.points_awarded) {
            this.showFloatingPoints(result.points_awarded);
            if (result.points_awarded > 0 && typeof Theme !== 'undefined') Theme.celebrate(result.points_awarded);
        }
        if (result.new_achievements && result.new_achievements.length > 0) {
            this.showAchievementToasts(result.new_achievements);
        }
        // Refresh status bar
        this.load();
    },

    // ───────────── Share the victory ─────────────

    _dateLabel(iso) {
        const d = iso ? new Date(iso.length <= 10 ? iso + 'T00:00:00' : iso) : new Date();
        return d.toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' });
    },

    achievementSpec(a) {
        return {
            kind: 'achievement', tag: a.key,
            label: 'Achievement unlocked', title: a.name, subtitle: a.description, icon: a.icon,
            stats: this.data ? [`Level ${this.data.level}`, `${this.data.current_streak}-day streak`] : [],
            dateLabel: this._dateLabel(a.unlocked_at),
            shareText: `I just unlocked "${a.name}" on Make Your Reps.`,
        };
    },

    daySpec(date, d) {
        const b = d.breakdown || {};
        const perfect = d.total >= 10;
        const stats = [];
        if (b.habits_due || b.habits_done) stats.push(`${b.habits_done}/${Math.max(b.habits_due, b.habits_done)} habits`);
        if (b.routine_due) stats.push(`${b.routine_done}/${b.routine_due} routine`);
        if (b.todos_due || b.todos_done) stats.push(`${b.todos_done} task${b.todos_done === 1 ? '' : 's'} done`);
        if (b.journaled) stats.push('Journaled');
        if (b.trackers_due || b.trackers_done) stats.push(`${b.trackers_done}/${Math.max(b.trackers_due, b.trackers_done)} trackers`);
        return {
            kind: perfect ? 'perfect_day' : 'day_score', tag: date,
            label: perfect ? 'Perfect day' : 'Productivity score',
            title: `${d.total}/10`,
            subtitle: perfect ? 'Every rep counted today.' : 'Another day of showing up.',
            icon: perfect ? 'fas fa-crown' : 'fas fa-chart-line',
            stats, dateLabel: this._dateLabel(date),
            shareText: perfect ? 'A perfect 10/10 day on Make Your Reps.' : `Scored ${d.total}/10 today on Make Your Reps.`,
        };
    },

    async dayData(date) {
        const res = await apiClient.get(`board/api/productivity_score/?date=${date}`, { silent: true });
        return res && res.status === 'success' ? res.data : null;
    },

    async shareDay(point) {
        if (typeof SharePoster === 'undefined' || !point) return;
        const d = await this.dayData(point.date);
        SharePoster.open(this.daySpec(point.date, d || { total: point.score, breakdown: {} }));
    },

    streakSpec() {
        const d = this.data;
        return {
            kind: 'streak', tag: String(d.current_streak),
            label: 'Day streak', title: String(d.current_streak),
            subtitle: d.current_streak === 1 ? 'day in a row, and counting.' : 'days in a row, and counting.',
            icon: 'fas fa-fire', stats: [`Best: ${d.longest_streak} days`, `Level ${d.level}`],
            shareText: `${d.current_streak}-day streak on Make Your Reps.`,
        };
    },

    levelSpec() {
        const d = this.data;
        return {
            kind: 'level', tag: String(d.level),
            label: `Level ${d.level}`, title: d.level_name,
            subtitle: `${d.total_points.toLocaleString()} points earned`,
            icon: 'fas fa-bolt', stats: [`${d.unlocked_count}/${d.total_count} badges`, `${d.current_streak}-day streak`],
            shareText: `I'm a "${d.level_name}" (level ${d.level}) on Make Your Reps.`,
        };
    },

    hallmarkSpec(h) {
        const st = h.stats || {};
        return {
            kind: 'hallmark', tag: String(h.id),
            label: 'Habit formed', title: h.habit,
            subtitle: h.identity ? `Becoming ${h.identity}` : '',
            icon: 'fas fa-award',
            stats: [`${st.total_reps || 0} reps`, `Best streak ${st.max_streak || 0}`],
            shareText: `I formed a habit on Make Your Reps: ${h.habit}.`,
        };
    },

    /** The trophy level closest to being earned: by share done, then by the smaller target. */
    nextTrophy(d) {
        const share = (t) => t.next.have / t.next.target;
        return (d.trophies || []).filter(t => t.next && t.next.have < t.next.target).sort((a, b) => share(b) - share(a) || a.next.target - b.next.target)[0] || null;
    },

    async celebrateAchievements(list) {
        await this.load();                       // refresh so descriptions and level are current
        for (const a of list) {
            const full = (this.data && this.data.achievements || []).find(x => x.key === a.key) || a;
            SharePoster.celebrate(this.achievementSpec({ ...full, unlocked_at: new Date().toISOString() }), {
                heading: 'Achievement unlocked!',
                message: `You earned "${a.name}"${a.points ? ` (+${a.points} pts${a.freeze ? ', +1 streak freeze' : ''})` : ''}. Show it off?`,
            });
        }
    },

    /** Called with today's score: congratulate (once per day) on a real 10/10. */
    checkPerfectDay(score) {
        if (typeof SharePoster === 'undefined' || !score || score.total < 10) return;
        const b = score.breakdown || {};
        if (!(b.habits_done > 0 || b.todos_done > 0 || b.routine_done > 0)) return;   // a 10 earned by doing nothing isn't a win
        const today = new Date();
        const key = `mr_perfect_day_${today.getFullYear()}-${today.getMonth() + 1}-${today.getDate()}`;
        try { if (localStorage.getItem(key)) return; localStorage.setItem(key, '1'); } catch (e) { /* show anyway */ }
        const iso = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-${String(today.getDate()).padStart(2, '0')}`;
        SharePoster.celebrate(this.daySpec(iso, score), {
            heading: 'A perfect 10/10 day!',
            message: 'Habits, routine, tasks, trackers and journal, all done. That deserves a poster.',
        });
    },

    bindShareClicks() {
        if (this._shareBound) return;
        this._shareBound = true;
        document.addEventListener('click', (e) => {
            const btn = e.target.closest('[data-share]');
            if (!btn || typeof SharePoster === 'undefined') return;
            e.preventDefault(); e.stopPropagation();
            const kind = btn.dataset.share;
            if (kind === 'achievement') {
                const a = (this.data && this.data.achievements || []).find(x => x.key === btn.dataset.key);
                if (a) SharePoster.open(this.achievementSpec(a));
            } else if (kind === 'streak' && this.data) {
                SharePoster.open(this.streakSpec());
            } else if (kind === 'level' && this.data) {
                SharePoster.open(this.levelSpec());
            } else if (kind === 'hallmark') {
                const h = (this._hallmarks || []).find(x => String(x.id) === btn.dataset.habitId);
                if (h) SharePoster.open(this.hallmarkSpec(h));
            }
        });
    },

    showFloatingPoints(pts) {
        const container = document.getElementById('gami-float-container');
        const el = document.createElement('div');
        el.className = 'gami-float-pts';
        el.textContent = pts > 0 ? `+${pts} pts` : `${pts} pts`;
        if (pts < 0) el.classList.add('gami-float-pts-neg');
        el.style.left = (window.innerWidth / 2 - 30) + 'px';
        el.style.top = '120px';
        container.appendChild(el);
        setTimeout(() => el.remove(), 1600);
    },

    showAchievementToasts(achievements) {
        if (typeof SharePoster !== 'undefined') { this.celebrateAchievements(achievements); return; }
        let delay = 0;
        for (const a of achievements) {
            setTimeout(() => this._showOneToast(a), delay);
            delay += 3500;
        }
    },

    _showOneToast(a) {
        const toast = document.getElementById('gami-achievement-toast');
        document.getElementById('gami-toast-name').innerHTML = `<i class="${a.icon} me-1"></i>${a.name}`;
        toast.style.display = 'flex';
        toast.classList.add('visible');
        setTimeout(() => {
            toast.classList.remove('visible');
            setTimeout(() => { toast.style.display = 'none'; }, 400);
        }, 3000);
    },
};

// Patch apiClient responses to intercept gamification data
(function patchGamification() {
    const _origToggle = window._habitToggleCallback;

    // We hook via event dispatch from existing JS files
    document.addEventListener('gamification', (e) => {
        Gamification.handleResult(e.detail);
    });
    Gamification.bindShareClicks();
})();

// Initialize on DOMContentLoaded (after AppConfig loads)
document.addEventListener('DOMContentLoaded', () => {
    // Load after AppConfig in dashboard.js
    document.addEventListener('appConfigLoaded', () => {
        Gamification.load();
    });
});

// First paint: the last streak, level and points seen, instead of 0 / Newcomer,
// until the live numbers arrive.
(function () {
    try {
        const cached = JSON.parse(localStorage.getItem('mr_gami') || 'null');
        if (cached && !Gamification.data) { Gamification.data = cached; Gamification.renderStatusBar(); Gamification.data = null; }
    } catch (e) { /* nothing cached yet */ }
})();
