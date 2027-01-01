/**
 * dashboard.js — Main orchestrator: pages, keyboard shortcuts, start-up.
 * Identical in the web app and the extension (no inline handlers).
 */

let currentPane = 'home';
const panesLoaded = {};

/** What each page needs. `first` runs on the first visit, `again` on the later ones. */
const PANES = {
    home: { first: () => initHomePane(), again: () => Today.render() },
    habits: { first: () => HabitsPage.load() },
    todos: { first: () => initTodosPane(), again: () => TodosPane.loadTodos() },
    routine: { first: () => RoutinePage.load() },
    trackers: { first: () => Trackers.init(), again: () => Trackers.loadChart() },
    journals: { first: () => initJournalsPane() },
    fitness: { first: () => Fitness.init(), again: () => {} },
    prep: { first: () => PrepPage.load() },
    squads: { first: () => { MiscPane.initFriends(); Squads.loadPage(); }, again: () => { MiscPane.load(); Squads.loadPage(); } },
    achievements: { first: () => ProgressPage.load() },
    'reading-list': { first: () => ReadingList.loadAll() },
    settings: { first: () => Settings.loadSearchEngines(), again: () => {} },
    plan: { first: () => UI.renderPlan() },
    you: { first: () => UI.renderYou() },
};

function switchPane(pane) {
    if (pane === 'friends') pane = 'squads';   // Friends lives on the Squads page
    if (pane === 'help') return Settings.openTab('sp-help');
    if (pane === currentPane) return;
    const target = document.getElementById(`pane-${pane}`);
    if (!target) return;
    document.querySelectorAll('.pane').forEach(p => { p.style.display = 'none'; });
    target.style.display = 'block';
    currentPane = pane;
    UI.syncNav(pane);
    window.scrollTo(0, 0);
    if (typeof Analytics !== 'undefined') Analytics.pane(pane);

    // Sync URL hash (the squad page keeps its own #squad/<id>/<tab> hash)
    if (pane !== 'squad') history.replaceState(null, '', pane === 'home' ? window.location.pathname : `#${pane}`);

    const p = PANES[pane];
    if (p) {
        if (!panesLoaded[pane] || !p.again) p.first(); else p.again();
        panesLoaded[pane] = true;
    }
    if (typeof Tips !== 'undefined') Tips.show(pane);
}

function showSettings() { switchPane('settings'); }

// ── Logout (the extension's; the web app links to its logout page) ──
function logout() {
    localStorage.removeItem('access_token');
    chrome.cookies.get({ url: 'https://makeyourreps.com', name: 'myrt' }, (cookie) => {
        const doRedirect = () => {
            chrome.cookies.remove({ url: 'https://makeyourreps.com', name: 'myrt' }, () => {
                chrome.cookies.remove({ url: 'https://makeyourreps.com', name: 'sessionid' }, () => {
                    window.location.href = chrome.runtime.getURL('login.html');
                });
            });
        };
        if (cookie && cookie.value) {
            fetch('https://makeyourreps.com/ext-auth/logout/', {
                method: 'POST',
                credentials: 'include',
                headers: { 'Authorization': 'Bearer ' + cookie.value },
            }).finally(doRedirect);
        } else {
            doRedirect();
        }
    });
}

// ── Keyboard Shortcuts ──
document.addEventListener('keydown', function (e) {
    const isMac = navigator.platform.toUpperCase().indexOf('MAC') >= 0;
    const modKey = isMac ? e.metaKey : e.ctrlKey;
    if (modKey && e.key === 'k') {
        e.preventDefault()
        document.getElementById('search-input').focus()
    } else if (modKey && e.key === ';') {
        e.preventDefault();
        Todo.showTodoModal();
    } else if (modKey && e.key === 'h') {
        e.preventDefault();
        Habits.showHabitModal();
    } else if (modKey && e.key === 'j') {
        e.preventDefault();
        switchPane('journals');
        setTimeout(() => {
            const editor = document.getElementById('journal-editor');
            if (editor) editor.focus();
        }, 200);
    }
});

// ── Event Listeners ──
function bindEvents() {
    const on = (id, fn, ev = 'click') => document.getElementById(id)?.addEventListener(ev, fn);
    Theme.bindPicker();

    // Search
    on('search-engine-btn', () => toggleSearchEngineDropdown());
    on('search-input', (e) => { if (e.key === 'Enter') { e.preventDefault(); DefaultPane.doSearch(); } }, 'keydown');

    // Dialogs: todo, habit, routine, sleep, bookmark, group
    on('todoSaveBtn', () => Todo.saveTodo());
    on('habit-save-btn', () => Habits.saveHabit());
    on('habit-toggle-edit-btn', () => toggleEditForm());
    on('habit-hallmark-btn', () => hallmarkHabit());
    on('habit-delete-btn', () => deleteHabit());
    on('habit-partner-edit', () => togglePartnerSection());
    on('assign-partner-btn', () => assignPartner());
    on('habit-cancel-edit-btn', () => cancelEdit());
    on('habit-save-changes-btn', () => saveHabitChanges());
    on('partner-close-btn', () => togglePartnerSection());
    on('hallmark-confirm-btn', () => confirmHallmark());
    on('delete-confirm-btn', () => confirmDelete());
    on('save-sleep-btn', () => saveSleepEntry());
    on('routine-add-row-btn', () => RoutineEditor.addRow());
    on('routine-save-btn', () => RoutineEditor.save());
    on('rlDeleteBtn', () => ReadingList.deleteSelected());
    on('reading-list-save-btn', () => ReadingList.save());
    on('group-save-btn', () => TodosPane.saveGroup());

    // Settings
    on('fontSelect', () => Settings.changeFont(), 'change');
    on('clockFormatSelect', () => Settings.changeClockFormat(), 'change');
    on('searchEngineSelect', () => Settings.changeSearchEngine(), 'change');
    on('sleepTimeInput', () => Settings.changeSleepTime(), 'change');
    ['pomFocus', 'pomBreak', 'pomLongBreak', 'pomCycles'].forEach(id => on(id, () => Settings.savePomodoroSettings(), 'change'));
    on('soundPomodoro', () => Settings.saveSoundSettings(), 'change');
    on('soundNotifications', () => Settings.saveSoundSettings(), 'change');
    on('settings-name-save-btn', () => Settings.saveName());
    on('notif-permission-btn', () => BrowserNotify.requestPermission().then(() => BrowserNotify.updatePermissionUI()));
    on('logout-btn', () => logout());
    on('help-send-feedback-btn', () => Help.submitFeedback());
}

const General = {
    clockInterval: null,
    score: null,
    updateGreeting() {
        if (typeof Greeting !== 'undefined') Greeting.schedule();
    },
    loadProductivityScore() {
        apiClient.get('board/api/productivity_score/', { silent: true }).then(res => {
            if (res.status === 'success') {
                const data = res.data;
                const score = data.total;
                if (typeof Gamification !== 'undefined') Gamification.checkPerfectDay(data);
                this.score = data;
                if (currentPane === 'achievements' && Gamification.data) ProgressPage.render();
            }
        });
    },
    /** Each part's points of what it could give today, with what's still open in it. */
    scoreBreakdownHtml(data) {
        const esc = (x) => { const d = document.createElement('div'); d.textContent = x == null ? '' : String(x); return d.innerHTML; };
        const num = (v) => Number(v).toLocaleString(undefined, { maximumFractionDigits: 2 });
        const parts = data.parts || [];
        if (!parts.length) return '<p class="score-bd-empty">Nothing planned yet today.</p>';
        const item = (p, o) => {
            if (p.key !== 'tracker') return esc(o);
            if (o.target == null) return `${esc(o.name)}: not logged`;
            return `${esc(o.name)} ${num(o.value)} ${o.limit ? 'over' : 'of'} ${num(o.target)} ${esc(o.unit || '')}`;
        };
        return parts.map(p => {
            const full = p.points >= p.max;
            const open = (p.open || []).slice(0, 6);
            const more = (p.open || []).length - open.length;
            return `<div class="score-bd-row${full ? ' full' : ''}">
                <div class="score-bd-top">
                    <span class="score-bd-label">${esc(p.label)}</span>
                    <span class="score-bd-count">${p.done} / ${p.of}</span>
                    <span class="score-bd-pts">${p.points} <small>of ${p.max}</small></span>
                </div>
                <div class="score-bd-bar"><span style="width:${p.max ? Math.round(100 * p.points / p.max) : 0}%"></span></div>
                ${open.length ? `<div class="score-bd-open">${open.map(o => item(p, o)).join(' · ')}${more > 0 ? ` · +${more} more` : ''}</div>` : ''}
            </div>`;
        }).join('');
    },
    /** The day's page follows the clock: what is "now" moves on, and a new day starts at midnight. */
    startClock() {
        if (this.clockInterval) return;
        this.clockInterval = setInterval(() => { if (currentPane === 'home') Today.render(); }, 60000);
    },
};

// ── Offline Game overlay ──
const OfflineOverlay = {
    show() {
        const el = document.getElementById('offline-overlay');
        if (el) {
            el.style.display = 'flex';
            if (typeof OfflineGame !== 'undefined') OfflineGame.start();
        }
    },
    hide() {
        const el = document.getElementById('offline-overlay');
        if (el) {
            el.style.display = 'none';
            if (typeof OfflineGame !== 'undefined') OfflineGame.stop();
        }
    },
};

if (document.getElementById('offline-overlay')) {
    window.addEventListener('offline', () => OfflineOverlay.show());
    window.addEventListener('online', () => OfflineOverlay.hide());
}

/** Every pane in the page, so a new tab (e.g. fitness) can't be forgotten in the hash routing. */
function paneNames() {
    const names = [...document.querySelectorAll('.pane')].map(p => p.id.replace(/^pane-/, '')).filter(Boolean);
    return names.concat('friends', 'help').filter(n => n !== 'squad');
}

// ── Initialize ──
(function initDashboard() {
    UI.init();
    bindEvents();
    if (!navigator.onLine && document.getElementById('offline-overlay')) OfflineOverlay.show();

    const hash = window.location.hash.replace('#', '') || 'home';
    const validPanes = paneNames();
    const initialPane = validPanes.includes(hash) ? hash : 'home';
    const squadRoute = hash.startsWith('squad/') ? hash : null;

    // Wait for every script on the page (greeting.js and the rest load after this
    // one) as well as the config; a fast config response used to win the race.
    const scriptsReady = document.readyState === 'loading'
        ? new Promise(r => document.addEventListener('DOMContentLoaded', r, { once: true }))
        : Promise.resolve();
    Promise.all([AppConfig.load(), scriptsReady]).then(() => {

        panesLoaded.home = true;
        initHomePane();

        if (squadRoute && typeof Squads !== 'undefined') {
            Squads.route(squadRoute);
        } else if (initialPane !== 'home') {
            switchPane(initialPane);
        }
        if (typeof Squads !== 'undefined') Squads.init();

        document.dispatchEvent(new Event('appConfigLoaded'));
        BrowserNotify.updatePermissionUI();
        BrowserNotify.startTimelinePoller?.();
        BrowserNotify.openFromUrl?.();

        if (!AppConfig.userDetail?.is_onboarded) {
            // New users answer a few setup questions, then get the guided tour
            Setup.start();
        }
    });
}());

// Listen for hash changes
window.addEventListener('hashchange', function () {
    const hash = window.location.hash.replace('#', '') || 'home';
    const validPanes = paneNames();
    if (hash.startsWith('squad/') && typeof Squads !== 'undefined') {
        Squads.route(hash);
    } else if (validPanes.includes(hash)) {
        switchPane(hash);
    }
});

document.querySelectorAll('.form-input').forEach(input => {
    input.addEventListener('input', function() {
        this.style.width = this.value.length * 12 + 40 + 'px';
    });
});

document.addEventListener('hide.bs.modal', function () {
    if (document.activeElement) {
        document.activeElement.blur();
    }
});

// ── Pull-to-Refresh (mobile only) ──
const PullToRefresh = {
    startY: 0,
    lastY: 0,
    pulling: false,
    refreshing: false,
    threshold: 75,
    indicator: null,

    init() {
        if (window.innerWidth > 1200) return;
        this.indicator = document.getElementById('ptr-indicator');
        document.querySelectorAll('.pane').forEach(pane => {
            pane.addEventListener('touchstart', e => this._onStart(e, pane), { passive: true });
            pane.addEventListener('touchmove', e => this._onMove(e, pane), { passive: false });
            pane.addEventListener('touchend', () => this._onEnd(), { passive: true });
        });
    },

    _onStart(e, pane) {
        if (this.refreshing) return;
        this.pulling = false;
        if (window.scrollY > 0) return;

        // Don't activate if the touch started inside a scrollable child element
        let el = e.target;
        while (el && el !== pane) {
            const ov = window.getComputedStyle(el).overflowY;
            if ((ov === 'auto' || ov === 'scroll') && el.scrollHeight > el.clientHeight) return;
            el = el.parentElement;
        }

        this.startY = e.touches[0].clientY;
        this.lastY = this.startY;
        this.pulling = true;
    },

    _onMove(e, pane) {
        if (!this.pulling || this.refreshing) return;
        this.lastY = e.touches[0].clientY;
        const delta = this.lastY - this.startY;
        if (delta <= 0 || window.scrollY > 0) { this.pulling = false; this._hide(); return; }
        e.preventDefault();
        const progress = Math.min(delta / this.threshold, 1);
        const translateY = Math.min(delta * 0.45, this.threshold * 0.6);
        const ind = this.indicator;
        if (!ind) return;
        ind.style.display = 'flex';
        ind.style.transition = 'none';
        ind.style.opacity = progress;
        ind.style.transform = `translateX(-50%) translateY(${translateY - 60}px)`;
        ind.querySelector('i').style.transform = `rotate(${progress * 180}deg)`;
    },

    _onEnd() {
        if (!this.pulling || this.refreshing) return;
        this.pulling = false;
        const delta = this.lastY - this.startY;
        if (delta >= this.threshold) {
            this._startRefresh();
        } else {
            this._hide();
        }
    },

    _startRefresh() {
        this.refreshing = true;
        const ind = this.indicator;
        if (ind) {
            const icon = ind.querySelector('i');
            icon.style.transform = '';
            icon.className = 'fas fa-circle-notch fa-spin';
            ind.style.transition = 'transform 0.25s ease, opacity 0.25s ease';
            ind.style.opacity = '1';
            ind.style.transform = 'translateX(-50%) translateY(0px)';
        }
        window.location.reload();
    },

    _hide() {
        const ind = this.indicator;
        if (!ind || ind.style.display === 'none') return;
        ind.style.transition = 'transform 0.25s ease, opacity 0.25s ease';
        ind.style.opacity = '0';
        ind.style.transform = 'translateX(-50%) translateY(-60px)';
        setTimeout(() => {
            ind.style.display = 'none';
            const icon = ind.querySelector('i');
            icon.className = 'fas fa-arrow-down';
            icon.style.transform = '';
        }, 260);
    },
};

document.addEventListener('DOMContentLoaded', () => PullToRefresh.init());
