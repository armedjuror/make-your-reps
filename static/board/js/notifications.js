/**
 * notifications.js — Browser notification utility + timeline event notifier
 */

const BrowserNotify = {
    _notifiedIds: new Set(),
    _pollerInterval: null,

    // Must be called from a user gesture (click) for Chrome to show the permission prompt
    async requestPermission() {
        if (!('Notification' in window)) return;
        if (Notification.permission !== 'granted') {
            await Notification.requestPermission();
        }
        this.updatePermissionUI();
    },

    updatePermissionUI() {
        const btn = document.getElementById('notif-permission-btn');
        const status = document.getElementById('notif-permission-status');
        if (!btn || !status) return;
        const p = ('Notification' in window) ? Notification.permission : 'unsupported';
        if (p === 'granted') {
            btn.style.display = 'none';
            status.textContent = 'Browser notifications are enabled.';
        } else if (p === 'denied') {
            btn.style.display = 'none';
            status.textContent = 'Notifications blocked. Enable them in your browser site settings.';
        } else {
            btn.style.display = '';
            status.textContent = '';
        }
    },

    send(title, body, options = {}) {
        if (!('Notification' in window) || Notification.permission !== 'granted') return;
        const { pane, subTab, open, ...notifOptions } = options;
        try {
            const n = new Notification(title, { body, icon: window.ThemeLogo ? window.ThemeLogo.url() : '/static/images/logo.png', ...notifOptions });
            n.onclick = () => {
                window.focus();
                n.close();
                if (open) this.open(open);
                else if (pane && typeof switchPane === 'function') switchPane(pane, subTab || null);
            };
        } catch (e) {
            console.error('[BrowserNotify] Failed:', e);
        }
    },

    async _pushOn() {
        try {
            const reg = navigator.serviceWorker && await navigator.serviceWorker.getRegistration('/board/');
            return !!(reg && await reg.pushManager.getSubscription());
        } catch (e) { return false; }
    },

    /** What tapping a reminder leads to: its logging sheet, or the page it is about. */
    open(what) {
        if (typeof switchPane !== 'function') return;
        if (what === 'water' || what === 'meal' || what === 'sleep') {
            switchPane('home');
            const q = (typeof Timeline !== 'undefined' && Timeline.quick) || {};
            if (what === 'meal' ? q.protein || q.kcal : q[what]) QuickLog.open(what);
            return;
        }
        const pane = { journal: 'journals', trackers: 'trackers', workout: 'fitness', fitness: 'fitness' }[what];
        if (pane) switchPane(pane);
    },

    /** A push notification opens /board/?log=water and the like. */
    openFromUrl() {
        const url = new URL(location.href), what = url.searchParams.get('log');
        if (!what) return;
        url.searchParams.delete('log');
        url.searchParams.delete('remind');
        history.replaceState(null, '', url.pathname + url.search + url.hash);
        const wait = (n) => (typeof Timeline !== 'undefined' && Timeline.quick) || n <= 0 ? this.open(what) : setTimeout(() => wait(n - 1), 300);
        wait(20);
    },

    startTimelinePoller() {
        this._pollTimeline();
        this._pollerInterval = setInterval(() => this._pollTimeline(), 60_000);
    },

    stopTimelinePoller() {
        clearInterval(this._pollerInterval);
    },

    async _pollTimeline() {
        if (!('Notification' in window) || Notification.permission !== 'granted') return;
        try {
            const today = getDate(new Date());
            const res = await apiClient.get(`board/api/timeline/?date=${today}&limit=100`, { silent: true });
            if (res.status !== 'success') return;

            const now = Date.now();
            const WINDOW_MS = 2 * 60 * 1000;
            const due = (event) => !this._notifiedIds.has(event.id) && Math.abs(new Date(event.timestamp).getTime() - now) <= WINDOW_MS;

            for (const event of res.data) {
                if (event.action_response || !due(event)) continue;
                const { pane, subTab } = this._paneForType(event.event_type);
                this.send(this._titleForType(event.event_type), event.event, { pane, subTab });
                this._notifiedIds.add(event.id);
            }

            // Water, meals, sleep, journal and trackers are not on the timeline. With push on, the server sends them.
            if (await this._pushOn()) return;
            const rem = await apiClient.get(`board/api/reminders/?date=${today}`, { silent: true });
            if (rem.status !== 'success') return;
            for (const event of rem.data) {
                if (event.action_response || !due(event)) continue;
                this.send(event.title, event.body, { open: event.open, tag: String(event.id) });
                this._notifiedIds.add(event.id);
            }
        } catch (e) {
            console.error('[BrowserNotify] Poll error:', e);
        }
    },

    _paneForType(type) {
        const map = {
            habit:                  { pane: 'trackers' },
            sleep_tracker:          { pane: 'trackers' },
            accountability_habit:   { pane: 'trackers' },
            todo:                   { pane: 'todos' },
            journal:                { pane: 'journals' },
            friend_request:         { pane: 'others', subTab: 'friends' },
            accountability_invite:  { pane: 'others', subTab: 'friends' },
        };
        return map[type] || { pane: 'home' };
    },

    _titleForType(type) {
        const map = {
            habit: 'Habit Reminder', todo: 'Task Due', routine: 'Routine', fitness: 'Fitness',
            sleep_tracker: 'Sleep Tracker', journal: 'Journal Time', text: 'Reminder',
            meeting: 'Meeting', friend_request: 'Friend Request',
            accountability_invite: 'Accountability Invite',
            accountability_habit: 'Accountability Check',
        };
        return map[type] || 'Steps';
    },
};

(function initNotificationTestButtons() {
    const statusEl = () => document.getElementById('test-notif-status');

    const setStatus = (msg, ok = true) => {
        const el = statusEl();
        if (!el) return;
        el.textContent = msg;
        el.style.color = ok ? 'var(--ink-brown)' : 'var(--danger, #c0392b)';
        setTimeout(() => { if (el) el.textContent = ''; }, 4000);
    };

    document.getElementById('test-browser-notif-btn')?.addEventListener('click', () => {
        if (Notification.permission !== 'granted') {
            setStatus('Enable browser notifications first.', false);
            return;
        }
        BrowserNotify.send('Make Your Reps', 'Browser notifications are working!', { pane: 'home' });
        setStatus('Browser notification sent.');
    });
}());
