/**
 * settings.js — Settings modal handler for all tabs
 */

const Settings = {
    searchEngines: [],

    /** Show one settings tab, by the id of its .tab-pane (e.g. 'sp-appearance'). */
    openTab(id) {
        switchPane('settings');
        const b = document.querySelector(`#pane-settings [href="#${id}"]`);
        if (b) bootstrap.Tab.getOrCreateInstance(b).show();
    },

    async loadSearchEngines() {
        if (this.searchEngines.length > 0) return; // already loaded
        const res = await apiClient.get('board/api/search_engines/');
        if (res.status === 'success') {
            this.searchEngines = res.data;
            this.populateSearchEngineSelect();
        }
    },

    populateSearchEngineSelect() {
        const select = document.getElementById('searchEngineSelect');
        if (!select) return;
        select.innerHTML = this.searchEngines.map(e =>
            `<option value="${e.key}" ${e.key === (AppConfig.userDetail?.default_search_engine || 'google') ? 'selected' : ''}>${e.name}</option>`
        ).join('');
    },

    changeFont() {
        const font = document.getElementById('fontSelect').value;
        if (AppConfig.userDetail) AppConfig.userDetail.font_family = font;
        applyFont(font);
        apiClient.put('board/api/user_details/', { font_family: font });
    },

    changeClockFormat() {
        const format = document.getElementById('clockFormatSelect').value;
        if (AppConfig.userDetail) AppConfig.userDetail.clock_format = format;
        document.body.setAttribute('data-clock', format);
        apiClient.put('board/api/user_details/', { clock_format: format });
        // Refresh the clock display
        DefaultPane.startClock();
    },

    changeSearchEngine() {
        const engine = document.getElementById('searchEngineSelect').value;
        if (AppConfig.userDetail) AppConfig.userDetail.default_search_engine = engine;
        DefaultPane.currentEngine = engine;
        DefaultPane.updateSearchIcon();
        DefaultPane.buildSearchDropdown();
        apiClient.put('board/api/user_details/', { default_search_engine: engine });
    },

    changeSleepTime() {
        const time = document.getElementById('sleepTimeInput').value;
        if (AppConfig.userDetail) AppConfig.userDetail.sleep_time = time || null;
        apiClient.put('board/api/user_details/', { sleep_time: time || null });
    },

    savePomodoroSettings() {
        const focus = parseInt(document.getElementById('pomFocus').value) || 25;
        const brk = parseInt(document.getElementById('pomBreak').value) || 5;
        const longBreak = parseInt(document.getElementById('pomLongBreak').value) || 15;
        const cycles = parseInt(document.getElementById('pomCycles').value) || 4;

        apiClient.put('board/api/user_details/', {
            pomodoro_focus: focus,
            pomodoro_break: brk,
            pomodoro_long_break: longBreak,
            pomodoro_cycles: cycles,
        });

        if (AppConfig.userDetail) Object.assign(AppConfig.userDetail, {
            pomodoro_focus: focus, pomodoro_break: brk, pomodoro_long_break: longBreak, pomodoro_cycles: cycles,
        });
        if (typeof FocusPlayer !== 'undefined') FocusPlayer.renderOutside();
    },

    async saveName() {
        const first_name = document.getElementById('settingsFirstName').value.trim();
        const last_name = document.getElementById('settingsLastName').value.trim();
        const btn = document.getElementById('settings-name-save-btn');
        btn.disabled = true;
        const res = await apiClient.put('board/api/user_details/', { first_name, last_name });
        btn.disabled = false;
        if (res.status === 'success') {
            if (AppConfig.userDetail) {
                AppConfig.userDetail.first_name = first_name;
                AppConfig.userDetail.last_name = last_name;
            }
            btn.textContent = 'Saved!';
            setTimeout(() => { btn.textContent = 'Save'; }, 2000);
        }
    },

    saveSoundSettings() {
        const pomSound = document.getElementById('soundPomodoro').checked;
        const notifSound = document.getElementById('soundNotifications').checked;
        if (AppConfig.userDetail) {
            AppConfig.userDetail.sound_pomodoro = pomSound;
            AppConfig.userDetail.sound_notifications = notifSound;
        }
        apiClient.put('board/api/user_details/', {
            sound_pomodoro: pomSound,
            sound_notifications: notifSound,
        });
    }
};

/**
 * GoogleCalendar — Integrations tab UI for connecting and managing Google Calendars.
 */
window.GoogleCalendar = {
    loaded: false,

    async connect() {
        const res = await apiClient.get('board/api/calendar/auth/');
        if (res.url) {
            window.location.href = res.url;
        }
    },

    async load() {
        if (this.loaded) return;
        this.loaded = true;
        const res = await apiClient.get('board/api/calendar/accounts/');
        if (res.status === 'success') {
            this._render(res.data);
        }
    },

    async refresh(tokenId) {
        await apiClient.post(`board/api/calendar/accounts/${tokenId}/refresh/`);
        this.loaded = false;
        await this.load();
    },

    async disconnect(tokenId) {
        this._pendingDisconnectId = tokenId;
        new bootstrap.Modal(document.getElementById('calendarDisconnectModal')).show();
    },

    async _confirmDisconnect() {
        const tokenId = this._pendingDisconnectId;
        if (!tokenId) return;
        this._pendingDisconnectId = null;
        bootstrap.Modal.getInstance(document.getElementById('calendarDisconnectModal'))?.hide();
        await apiClient.delete(`board/api/calendar/accounts/${tokenId}/disconnect/`);
        this.loaded = false;
        await this.load();
    },

    async toggleCalendar(calId, field, value) {
        await apiClient.patch(`board/api/calendar/calendars/${calId}/`, { [field]: value });
        this.loaded = false;
        await this.load();
    },

    // Accounts whose calendar list is open; kept across re-renders (each toggle reloads the list)
    _open: new Set(),

    _esc(v) {
        const d = document.createElement('div');
        d.textContent = v == null ? '' : String(v);
        return d.innerHTML;
    },

    toggleList(id) {
        const key = String(id);
        if (this._open.has(key)) this._open.delete(key); else this._open.add(key);
        const btn = document.querySelector(`[data-cal-action="toggle-list"][data-cal-id="${key}"]`);
        const list = document.getElementById(`cal-list-${key}`);
        const open = this._open.has(key);
        if (btn) btn.setAttribute('aria-expanded', open);
        if (list) list.hidden = !open;
    },

    _render(accounts) {
        const container = document.getElementById('calendar-accounts-list');
        if (!container) return;
        const status = document.getElementById('fold-gcal');
        if (status) {
            const shown = accounts.reduce((n, a) => n + (a.calendars || []).filter(c => c.is_enabled).length, 0);
            status.textContent = accounts.length
                ? `${accounts.length} account${accounts.length === 1 ? '' : 's'} · ${shown} calendar${shown === 1 ? '' : 's'} shown`
                : 'Not connected';
            status.classList.toggle('on', accounts.length > 0);
        }
        if (!accounts.length) {
            container.innerHTML = '<p class="text-brown small">No Google accounts connected yet.</p>';
            return;
        }
        const esc = (v) => this._esc(v);
        container.innerHTML = accounts.map(account => {
            const cals = account.calendars || [];
            const shown = cals.filter(c => c.is_enabled).length;
            const pushing = cals.filter(c => c.sync_habits || c.sync_tasks).length;
            const open = this._open.has(String(account.id));
            const summary = `${shown} of ${cals.length} calendar${cals.length === 1 ? '' : 's'} in your timeline`
                + (pushing ? ` &middot; ${pushing} getting reminders` : '');
            return `
            <div class="settings-card mb-3 cal-account">
                <div class="d-flex align-items-center justify-content-between gap-2">
                    <button type="button" class="cal-account-toggle" data-cal-action="toggle-list" data-cal-id="${account.id}"
                        aria-expanded="${open}" aria-controls="cal-list-${account.id}">
                        <i class="fab fa-google" style="color:var(--ink-brown)"></i>
                        <span class="cal-account-text"><strong>${esc(account.google_email)}</strong>
                            <small>${summary}</small></span>
                        <i class="fas fa-chevron-down cal-account-chev" aria-hidden="true"></i>
                    </button>
                    <div class="d-flex gap-2 flex-shrink-0">
                        <button class="btn btn-paper btn-sm" data-cal-action="refresh" data-cal-id="${account.id}" title="Refresh calendar list" aria-label="Refresh calendar list">
                            <i class="fas fa-sync-alt"></i>
                        </button>
                        <button class="btn btn-paper btn-sm" data-cal-action="disconnect" data-cal-id="${account.id}">
                            <i class="fas fa-unlink me-1"></i>Disconnect
                        </button>
                    </div>
                </div>
                <div class="cal-list" id="cal-list-${account.id}" ${open ? '' : 'hidden'}>
                ${cals.map(cal => `
                    <div class="d-flex align-items-start gap-3 mb-3 pb-3" style="border-bottom:1px solid rgba(152,117,63,0.1)">
                        <span style="width:12px;height:12px;border-radius:50%;background:${esc(cal.color || '#98753f')};flex-shrink:0;margin-top:3px"></span>
                        <div style="flex:1;min-width:0">
                            <div style="font-size:0.88rem;font-weight:600;color:var(--ink-brown)">${esc(cal.name)}</div>
                            <div class="d-flex flex-wrap gap-3 mt-2">
                                <label class="d-flex align-items-center gap-2" style="font-size:0.8rem;cursor:pointer">
                                    <input type="checkbox" ${cal.is_enabled ? 'checked' : ''}
                                        data-cal-id="${cal.id}" data-cal-toggle="is_enabled">
                                    Show in timeline
                                </label>
                                <label class="d-flex align-items-center gap-2" style="font-size:0.8rem;cursor:pointer">
                                    <input type="checkbox" ${cal.sync_habits ? 'checked' : ''}
                                        data-cal-id="${cal.id}" data-cal-toggle="sync_habits">
                                    Push habit reminders
                                </label>
                                <label class="d-flex align-items-center gap-2" style="font-size:0.8rem;cursor:pointer">
                                    <input type="checkbox" ${cal.sync_tasks ? 'checked' : ''}
                                        data-cal-id="${cal.id}" data-cal-toggle="sync_tasks">
                                    Push task deadlines
                                </label>
                            </div>
                        </div>
                    </div>
                `).join('')}
                </div>
            </div>`;
        }).join('');
    },
};

(function initCalendarUI() {
    const intTab = document.getElementById('tab-integrations');
    const connectBtn = document.getElementById('btn-calendar-connect');

    if (intTab) {
        intTab.addEventListener('shown.bs.tab', () => window.GoogleCalendar.load());
    }
    if (connectBtn) {
        connectBtn.addEventListener('click', () => window.GoogleCalendar.connect());
    }

    const disconnectConfirmBtn = document.getElementById('calendar-disconnect-confirm-btn');
    if (disconnectConfirmBtn) {
        disconnectConfirmBtn.addEventListener('click', () => window.GoogleCalendar._confirmDisconnect());
    }

    // Delegate clicks for dynamically rendered disconnect/refresh/toggle buttons
    const accountsList = document.getElementById('calendar-accounts-list');
    if (accountsList) {
        accountsList.addEventListener('click', e => {
            const btn = e.target.closest('[data-cal-action]');
            if (!btn) return;
            const action = btn.dataset.calAction;
            const id = btn.dataset.calId;
            if (action === 'disconnect') window.GoogleCalendar.disconnect(id);
            if (action === 'refresh') window.GoogleCalendar.refresh(id);
            if (action === 'toggle-list') window.GoogleCalendar.toggleList(id);
        });
        accountsList.addEventListener('change', e => {
            const input = e.target.closest('[data-cal-toggle]');
            if (!input) return;
            window.GoogleCalendar.toggleCalendar(input.dataset.calId, input.dataset.calToggle, input.checked);
        });
    }

    // Auto-open Integrations tab if redirected back from Google OAuth
    const params = new URLSearchParams(window.location.search);
    if (params.get('calendar') === 'connected' && params.get('pane') === 'settings') {
        history.replaceState({}, '', window.location.pathname);
        setTimeout(() => {
            switchPane('settings');
            if (intTab) intTab.click();
        }, 300);
    }
}());