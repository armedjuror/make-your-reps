/**
 * timeline.js — The day's events: loading, answering, rescheduling, and each event's buttons.
 * Today (today.js) decides what to show. Identical in the web app and the extension.
 */

const Timeline = {
    events: [],
    loading: false,
    loaded: false,      // the first day has arrived (or failed)
    hasMore: true,
    currentDate: null,
    generatedDates: new Set(),

    _maxDate() {
        return getDate(new Date(Date.now() + 3 * 86400000));
    },

    init() {
        this.events = [];
        this.hasMore = true;
        this.currentDate = Resilient.logicalToday();
        Resilient.init();
        this.loadEvents();
        this._bindEvents();
    },

    async navigateDate(direction) {
        if (this.loading) return;
        const d = new Date(this.currentDate + 'T12:00:00');
        d.setDate(d.getDate() + direction);
        const newDate = getDate(d);

        if (newDate > this._maxDate()) return;

        this.currentDate = newDate;
        this.events = [];
        this.hasMore = true;
        await this.loadEvents();
    },

    async loadEvents(before = null) {
        if (this.loading || !this.hasMore) return;
        this.loading = true;

        let url = 'board/api/timeline/';
        if (before) {
            url += `?before=${before}`;
        } else {
            url += `?date=${this.currentDate}`;
        }

        const res = await apiClient.get(url);
        this.loading = false;
        this.loaded = true;

        if (res.status === 'success') {
            // Auto-generate if no real events exist yet for this date
            const realTypes = ['routine', 'habit', 'todo', 'meeting', 'accountability_habit', 'accountability_invite', 'friend_request'];
            const hasRealEvents = res.data.some(e => realTypes.includes(e.event_type));
            if (!before && !hasRealEvents && !this.generatedDates.has(this.currentDate)) {
                this.generatedDates.add(this.currentDate);
                await apiClient.post('board/api/timeline/generate/', { date: this.currentDate });
                await this.loadEvents();
                return;
            }
            if (!before && res.day) Resilient.setDay(res.day, this.currentDate);
            if (!before) this.quick = res.quick || null;
            this.events = this.events.concat(res.data);
            this.hasMore = res.has_more;
            this.render();
            if (typeof Greeting !== 'undefined') Greeting.schedule();
        }
    },

    // ── View state ──
    reschedTarget: null,   // event id while the date picker is open
    reschedDate: '',
    groupFilter: '',   // '' = all groups, otherwise a task group id or 'sq:<squad id>'

    esc(str) {
        const d = document.createElement('div');
        d.textContent = str == null ? '' : String(str);
        return d.innerHTML;
    },

    /** Events after the group filter, without the snoozed ones. */
    visible() {
        const events = this.events.filter(e => !(e.action_response && e.action_response.snooze));
        if (!this.groupFilter) return events;
        return events.filter(e => this.groupFilter.startsWith('sq:')
            ? e.squad && 'sq:' + e.squad.id === this.groupFilter : e.group && String(e.group.id) === this.groupFilter);
    },

    /** Task groups and squads present in the loaded events; '' when there is nothing to choose between. */
    groupSelectHtml() {
        const groups = new Map(), squads = new Map();
        this.events.forEach(e => {
            if (e.group) groups.set(String(e.group.id), e.group.name);
            if (e.squad) squads.set('sq:' + e.squad.id, `${e.squad.emoji || ''} ${e.squad.name}`.trim());
        });
        if (this.groupFilter && !groups.has(this.groupFilter) && !squads.has(this.groupFilter)) this.groupFilter = '';
        if (groups.size + squads.size < 2) return '';
        const opt = ([id, name]) => `<option value="${this.esc(id)}" ${id === this.groupFilter ? 'selected' : ''}>${this.esc(name)}</option>`;
        const sorted = (m) => [...m].sort((a, b) => a[1].localeCompare(b[1])).map(opt).join('');
        return `<select class="timeline-group-select" id="timeline-group-filter" aria-label="Show one group"><option value="">All groups</option>${sorted(groups)}
            ${squads.size ? `<optgroup label="Squads">${sorted(squads)}</optgroup>` : ''}</select>`;
    },

    _fmtTime(ts) {
        const clockFormat = document.body.getAttribute('data-clock') || '12h';
        return clockFormat === '24h'
            ? ts.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
            : ts.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', hour12: true });
    },

    _until(ts, now) {
        const min = Math.max(0, Math.round((ts - now) / 60000));
        const h = Math.floor(min / 60), m = min % 60;
        return h ? `${h}h ${m}m` : `${m}m`;
    },

    _tomorrow() {
        return getDate(new Date(Date.now() + 86400000));
    },

    /** Inline date chooser for rescheduling one overdue task or all of them. */
    _pickerHtml(target, verb) {
        if (!this.reschedDate) this.reschedDate = this._tomorrow();
        const d = this.reschedDate;
        const quick = (label, days) => {
            const v = getDate(new Date(Date.now() + days * 86400000));
            return `<button type="button" class="tl-link" data-tl-action="resched-quick" data-date="${v}">${label}</button>`;
        };
        return `
            <div class="tl-resched">
                <input type="date" class="tl-date" data-tl-date min="${Resilient.logicalToday()}" value="${this.esc(d)}" aria-label="New date">
                ${quick('Tomorrow', 1)}${quick('In a week', 7)}
                <button type="button" class="btn btn-paper btn-sm btn-primary" data-tl-action="resched-go" data-target="${this.esc(target)}">${verb}</button>
                <button type="button" class="tl-link" data-tl-action="resched-cancel">Cancel</button>
            </div>`;
    },

    render() { if (typeof Today !== 'undefined') Today.render(); },

    /** Delegated on the Today page, which redraws its rows. */
    _bindEvents() {
        const root = document.getElementById('today-root');
        if (!root || this._bound) return;
        this._bound = true;
        root.addEventListener('click', (e) => {
            const own = e.target.closest('[data-action]');
            if (own) return this._act(own);
            const btn = e.target.closest('[data-tl-action]');
            if (!btn) return;
            const act = btn.dataset.tlAction;
            if (act === 'resched-open') { this.reschedTarget = Number(btn.dataset.target); this.reschedDate = this._tomorrow(); }
            if (act === 'resched-cancel') this.reschedTarget = null;
            if (act === 'resched-quick') this.reschedDate = btn.dataset.date;
            if (act === 'resched-go') {
                if (!this.reschedDate || this.reschedDate < Resilient.logicalToday()) return;
                btn.disabled = true;
                return this.snooze(Number(btn.dataset.target), this.reschedDate);
            }
            this.render();
        });
        root.addEventListener('change', (e) => {
            if (e.target.matches('[data-tl-date]')) this.reschedDate = e.target.value;
            if (e.target.id === 'timeline-group-filter') { this.groupFilter = e.target.value; this.render(); }
            const sel = e.target.closest('[data-action="respond-select"]');
            if (sel) this.respondSelect(+sel.dataset.eventId, sel.dataset.key, sel.value);
        });
        // Keep "now" honest while the tab stays open; not under someone's fingers
        setInterval(() => {
            if (document.body.dataset.pane === 'home' && !document.hidden && !root.contains(document.activeElement)) this.render();
        }, 60000);
    },

    _act(btn) {
        const id = +btn.dataset.eventId;
        switch (btn.dataset.action) {
            case 'respond-accept': return this.respondAccept(id, btn.dataset.value === 'true');
            case 'check-habit': return this.checkHabit(id, +btn.dataset.apId);
            case 'remind-habit': return this.remindHabit(id, +btn.dataset.apId);
            case 'switch-pane': return switchPane(btn.dataset.pane);
            case 'open-sleep-modal': return openSleepModal();
            case 'respond-toggle': return this.respondToggle(id, btn.dataset.key, btn.dataset.value === 'true');
        }
    },

    async snooze(eventId, date = 'tomorrow') {
        const res = await apiClient.put(`board/api/timeline/${eventId}/respond/`, {
            action_response: { snooze: date }
        });
        if (res.status === 'success') {
            this.reschedTarget = null;
            const idx = this.events.findIndex(e => e.id === eventId);
            if (idx >= 0) this.events[idx] = res.data;
            this.render();
            if (typeof TodosPane !== 'undefined' && panesLoaded?.todos) TodosPane.loadTodos();
        }
        return res.status === 'success';
    },

    async snoozeAllOverdue(date = 'tomorrow') {
        const ids = this.events
            .filter(e => this._isOverdue(e) && !(e.action_response && e.action_response.snooze))
            .map(e => e.id);
        for (const id of ids) {
            const idx = this.events.findIndex(e => e.id === id);
            const res = await apiClient.put(`board/api/timeline/${id}/respond/`, { action_response: { snooze: date } });
            if (res.status === 'success' && idx >= 0) this.events[idx] = res.data;
        }
        this.reschedTarget = null;
        this.render();
        if (typeof TodosPane !== 'undefined' && panesLoaded?.todos) TodosPane.loadTodos();
    },

    /**
     * Something you could have marked done and didn't: a routine block, a habit,
     * a task, the journal, a tracker log or the reset card. Meetings, partner
     * check-ins, invites and info cards have buttons but nothing to complete.
     */
    _isUndone(e) {
        if (e.action_response) return false;
        if (e.event_type === 'routine') return e.status === 'pending' || e.status === 'missed';
        const id = String(e.id);
        if (e.event_type === 'meeting') return true;   // until joined or ticked
        if (e.event_type === 'fitness') return !!(e.completable && e.action);
        if (/^metric-\d+-/.test(id)) return !!e.action;
        return ['habit', 'todo', 'journal'].includes(e.event_type) && !!e.action;
    },

    _isOverdue(e) {
        return e.event_type === 'todo' && !e.action_response && /^overdue/i.test(e.event || '');
    },

    getTypeIcon(type) {
        const icons = {
            habit: 'fas fa-bolt',
            todo: 'fas fa-check-square',
            routine: 'fas fa-clock',
            sleep_tracker: 'fas fa-moon',
            journal: 'fas fa-pen-fancy',
            text: 'fas fa-comment',
            meeting: 'fas fa-video',
            friend_request: 'fas fa-user-plus',
            accountability_invite: 'fas fa-handshake',
            accountability_habit: 'fas fa-user-check',
        };
        return icons[type] || 'fas fa-circle';
    },

    renderAction(event) {
        let html = this._renderAction(event);
        if (typeof FitnessTimeline === 'undefined') return html;
        if (event.fit_meal) html = FitnessTimeline.withMeal(html, event);
        if (event.fit_workout) html = FitnessTimeline.withWorkout(html, event);
        return html;
    },

    _renderAction(event) {
        // Only the resilient-day items (blocks, check-in, reset, tracker reminders) are handled there
        if (typeof FitnessTimeline !== 'undefined' && FitnessTimeline.owns(event)) return FitnessTimeline.actions(event);
        if (Resilient.owns(event)) return Resilient.actions(event);
        if (!event.action) return '';
        if (event.action_response) {
            // Already responded
            return this.renderActionResponse(event);
        }

        const keys = Object.keys(event.action);
        let html = '<div class="timeline-actions">';

        for (const key of keys) {
            const values = event.action[key];

            if (key === 'accept') {
                // Friend request or accountability invite — Accept + Decline
                html += `
                    <button class="btn btn-paper btn-sm btn-primary timeline-toggle"
                        data-action="respond-accept" data-event-id="${event.id}" data-value="true">
                        <i class="fas fa-check me-1"></i>Accept
                    </button>
                    <button class="btn btn-paper btn-sm ms-1"
                        data-action="respond-accept" data-event-id="${event.id}" data-value="false">
                        <i class="fas fa-times me-1"></i>Decline
                    </button>`;
            } else if (key === 'check') {
                const apId = event.reference?.id;
                html += `<button class="btn btn-paper btn-sm" id="check-btn-${event.id}"
                    data-action="check-habit" data-event-id="${event.id}" data-ap-id="${apId}">
                    <i class="fas fa-eye me-1"></i>Check
                </button>`;
            } else if (key === 'remind') {
                const apId = event.reference?.id;
                html += `<button class="btn btn-paper btn-sm ms-1" id="remind-btn-${event.id}"
                    data-action="remind-habit" data-event-id="${event.id}" data-ap-id="${apId}">
                    <i class="fas fa-bell me-1"></i>Remind
                </button>`;
            } else if (key === 'join' || (typeof values === 'string' && values.startsWith('http'))) {
                html += `<a href="${values}" target="_blank" class="btn btn-paper btn-sm btn-primary">
                    <i class="fas fa-external-link-alt me-1"></i>Join
                </a>`;
            } else if (key === 'open_journal') {
                html += `<button class="btn btn-paper btn-sm btn-primary" data-action="switch-pane" data-pane="journals">
                    <i class="fas fa-pen me-1"></i>Write
                </button>`;
            } else if (key === 'log_sleep') {
                html += `<button class="btn btn-paper btn-sm btn-primary" data-action="open-sleep-modal">
                    <i class="fas fa-moon me-1"></i>Log Sleep
                </button>`;
            } else if (Array.isArray(values) && values.length === 2 &&
                       values.includes(true) && values.includes(false)) {
                html += `<button class="btn btn-paper btn-sm btn-primary timeline-toggle"
                    data-action="respond-toggle" data-event-id="${event.id}" data-key="${key}" data-value="true">
                    <i class="fas fa-check me-1"></i>Done
                </button>`;
            } else if (Array.isArray(values) && values.length > 2) {
                html += `<select class="form-control form-control-sm timeline-select"
                    data-action="respond-select" data-event-id="${event.id}" data-key="${key}">
                    <option value="">Choose...</option>
                    ${values.map(v => `<option value="${v}">${v}</option>`).join('')}
                </select>`;
            }
        }

        // Focus mode on a task (the web app only: the extension has no player)
        if (event.event_type === 'todo' && event.reference && event.reference.model === 'Task' && typeof FocusPlayer !== 'undefined') {
            html += `<button type="button" class="btn btn-paper btn-sm ms-1 rs-icon-btn" data-fp="focus-entry" data-fp-global data-task="${this.esc(event.reference.id)}" title="Focus on this" aria-label="Focus on this"><i class="fas fa-crosshairs"></i></button>`;
        }
        html += '</div>';
        return html;
    },

    renderActionResponse(event) {
        const resp = event.action_response;
        const keys = Object.keys(resp);
        let label = '';
        for (const key of keys) {
            const val = resp[key];
            const doneText = { open_journal: 'Journaled', log_sleep: 'Logged' }[key] || 'Done';
            if (val === true) label = `<span class="badge-done"><i class="fas fa-check"></i> ${doneText}</span>`;
            else if (val === false) label = '<span class="badge-skipped">Skipped</span>';
            else label = `<span class="badge-done">${val}</span>`;
        }
        return `<div class="timeline-actions">${label}</div>`;
    },

    /** Take back a Done or Skip on a habit or todo. */
    async unrespond(eventId) {
        const res = await apiClient.delete(`board/api/timeline/${eventId}/respond/`);
        if (res.status !== 'success') showError(res.error || 'Could not undo that');
        await Resilient._refresh();
    },

    async respondToggle(eventId, key, value) {
        const res = await apiClient.put(`board/api/timeline/${eventId}/respond/`, {
            action_response: { [key]: value }
        });
        if (res.status === 'success') {
            // Update local event
            const idx = this.events.findIndex(e => e.id === eventId);
            if (idx >= 0) {
                this.events[idx] = res.data;
            }
            this.render();
            if (value === true && typeof Theme !== 'undefined') Theme.celebrate();
            // Refresh productivity score
            General.loadProductivityScore();
        }
    },

    async respondSelect(eventId, key, value) {
        if (!value) return;
        const res = await apiClient.put(`board/api/timeline/${eventId}/respond/`, {
            action_response: { [key]: value }
        });
        if (res.status === 'success') {
            const idx = this.events.findIndex(e => e.id === eventId);
            if (idx >= 0) {
                this.events[idx] = res.data;
            }
            this.render();
            General.loadProductivityScore();
        }
    },

    async respondAccept(eventId, accept) {
        const res = await apiClient.put(`board/api/timeline/${eventId}/respond/`, {
            action_response: { accept }
        });
        if (res.status === 'success') {
            const idx = this.events.findIndex(e => e.id === eventId);
            if (idx >= 0) this.events[idx] = res.data;
            this.render();
            // Refresh misc pane if open
            if (typeof MiscPane !== 'undefined' && panesLoaded.misc) MiscPane.load();
        }
    },

    async checkHabit(eventId, apId) {
        const btn = document.getElementById(`check-btn-${eventId}`);
        if (btn) btn.disabled = true;
        const res = await apiClient.post(`board/api/accountability_partners/${apId}/check/`, { date: this.currentDate });
        if (res.status === 'success') {
            const { is_done } = res.data;
            const label = is_done
                ? '<i class="fas fa-check-circle me-1 text-success"></i>Done'
                : '<i class="fas fa-circle me-1"></i>Not done';
            if (btn) {
                btn.innerHTML = label;
                setTimeout(() => {
                    btn.innerHTML = '<i class="fas fa-eye me-1"></i>Check';
                    btn.disabled = false;
                }, 5000);
            }
        } else {
            if (btn) btn.disabled = false;
        }
    },

    async remindHabit(eventId, apId) {
        const btn = document.getElementById(`remind-btn-${eventId}`);
        if (btn) btn.disabled = true;
        const res = await apiClient.post(`board/api/accountability_partners/${apId}/remind/`);
        if (res.status === 'success') {
            if (btn) {
                btn.innerHTML = '<i class="fas fa-check me-1"></i>Sent!';
                setTimeout(() => {
                    btn.innerHTML = '<i class="fas fa-bell me-1"></i>Remind';
                    btn.disabled = false;
                }, 3000);
            }
        } else {
            if (btn) btn.disabled = false;
        }
    },
};