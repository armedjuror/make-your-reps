/**
 * todos-pane.js — Todos: what is late, today, this week and later; groups; the backlog.
 * Identical in the web app and the extension (no inline handlers).
 */
const TodosPane = {
    groups: [],
    todos: [],
    selectedGroup: 'all',
    filter: 'pending',       // 'pending' | 'done' | 'all'
    backlogOnly: false,
    STALE_DAYS: 7,           // open todos overdue longer than this wait in the backlog

    async init() { await this.reload(); },
    async reload() { await Promise.all([this.loadGroups(), this.loadTodos()]); },

    // ── Data ──
    async fetch() {
        const res = await apiClient.get('board/api/tasks/', { silent: true });
        if (res.status === 'success') this.todos = res.data;
        return res;
    },
    async loadTodos() {
        await this.fetch();
        this.render();
        const open = this.todos.filter(t => !t.is_done && !this.isStale(t));
        UI.count('todos', open.length ? String(open.length) : '', open.some(t => this.isLate(t)));
    },
    async loadGroups() {
        const res = await apiClient.get('board/api/task_groups/', { silent: true });
        if (res.status === 'success') { this.groups = res.data; this.render(); }
    },

    isLate(t) { return !t.is_done && !!t.deadline && new Date(t.deadline) < new Date(); },
    isStale(t) { return !t.is_done && !!t.deadline && new Date(t.deadline).getTime() < Date.now() - this.STALE_DAYS * 864e5; },

    // ── "Send marks Monday 4 pm" ──
    /** Reads a day and a time at the end of what was typed. Returns { name, deadline: Date|null }. */
    parse(text) {
        const now = new Date(), days = ['sunday', 'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday'];
        let s = ` ${text.trim()} `, day = null, time = null;
        const take = (re, fn) => { const m = s.match(re); if (m && fn(m) !== false) s = s.slice(0, m.index) + ' ' + s.slice(m.index + m[0].length); };
        take(/\s(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)(?=\s*$|\s+(?:on\s+|next\s+)?(?:today|tomorrow|tonight|sun|mon|tue|wed|thu|fri|sat))/i, (m) => {
            const h = Number(m[1]), mi = Number(m[2] || 0);
            if (h < 1 || h > 12 || mi > 59) return false;
            time = [h % 12 + (/pm/i.test(m[3]) ? 12 : 0), mi];
        });
        if (!time) take(/\s(?:at\s+)?([01]?\d|2[0-3]):([0-5]\d)(?=\s*$)/, (m) => { time = [Number(m[1]), Number(m[2])]; });
        take(/\s(?:on\s+|by\s+)?(next\s+)?(today|tonight|tomorrow|sun(?:day)?|mon(?:day)?|tue(?:s|sday)?|wed(?:nesday)?|thu(?:rs|rsday)?|fri(?:day)?|sat(?:urday)?)(?=\s*$)/i, (m) => {
            const w = m[2].toLowerCase();
            day = new Date(now);
            if (w === 'tonight' && !time) time = [20, 0];
            if (w === 'tomorrow') day.setDate(day.getDate() + 1);
            else if (!['today', 'tonight'].includes(w)) {
                const i = days.findIndex(d => d.startsWith(w.slice(0, 3)));
                day.setDate(day.getDate() + ((i - day.getDay() + 7) % 7 || 7));
            }
        });
        const name = s.trim().replace(/\s+(on|by|at)$/i, '').replace(/\s{2,}/g, ' ');
        if (!name || (!day && !time)) return { name: text.trim(), deadline: null };
        if (!day) { day = new Date(now); if (time[0] * 60 + time[1] < now.getHours() * 60 + now.getMinutes()) day.setDate(day.getDate() + 1); }
        const [h, mi] = time || [23, 59];
        day.setHours(h, mi, 0, 0);
        return { name, deadline: day };
    },

    when(d) {
        d = new Date(d);
        const day = getDate(d), today = getDate(new Date()), t = d.getHours() === 23 && d.getMinutes() === 59 ? '' : UI.time(d);
        if (day === today) return t || 'Today';
        if (day === UI.addDays(today, 1)) return `Tomorrow${t ? `, ${t}` : ''}`;
        const near = Math.abs(d - Date.now()) < 6 * 864e5 && d > Date.now();
        return near ? d.toLocaleDateString('en-GB', { weekday: 'long' }) : UI.date(day, { day: 'numeric', month: 'short', ...(Math.abs(d - Date.now()) > 180 * 864e5 ? { year: 'numeric' } : {}) });
    },

    // ── Page ──
    sections() {
        let list = this.todos.filter(t => this.selectedGroup === 'all' || String(t.group) === String(this.selectedGroup));
        if (this.filter === 'pending') list = list.filter(t => !t.is_done);
        else if (this.filter === 'done') list = list.filter(t => t.is_done);
        if (this.backlogOnly) return [['Backlog', list.filter(t => this.isStale(t)), true]];
        if (this.filter !== 'done') list = list.filter(t => !this.isStale(t));
        list.sort((a, b) => (a.deadline ? new Date(a.deadline) : Infinity) - (b.deadline ? new Date(b.deadline) : Infinity));
        if (this.filter === 'done') return [['Done', list.reverse().slice(0, 100)]];
        const end = new Date(); end.setHours(24, 0, 0, 0);
        const week = new Date(end.getTime() + 6 * 864e5);
        const at = (t) => t.deadline && new Date(t.deadline), open = list.filter(t => !t.is_done);
        return [['Late', open.filter(t => this.isLate(t)), true], ['Today', open.filter(t => !this.isLate(t) && at(t) && at(t) < end)],
            ['This week', open.filter(t => at(t) && at(t) >= end && at(t) < week)], ['Later', open.filter(t => at(t) && at(t) >= week)],
            ['Any day', open.filter(t => !t.deadline)], ['Done', list.filter(t => t.is_done).reverse().slice(0, 100)]].filter(s => s[1].length);
    },

    render() {
        const root = document.getElementById('todos-root');
        if (!root || (!this.todos.length && !this.groups.length)) return;
        if (!root.dataset.ready) this.mount(root);
        const open = this.todos.filter(t => !t.is_done && !this.isStale(t)), late = open.filter(t => this.isLate(t)), stale = this.todos.filter(t => this.isStale(t));
        if (this.backlogOnly && !stale.length) this.backlogOnly = false;
        root.querySelector('[data-p="head"]').innerHTML = UI.head({
            be: `${open.length} <span style="color:var(--ink-black);-webkit-text-fill-color:currentColor">open</span>`, act: late.length ? `${late.length} late` : open.length ? 'None late' : 'All clear',
            lede: late.length ? `Clear the late ${late.length === 1 ? 'one' : 'ones'} first and the list is honest again` : open.length ? 'You are on top of it' : 'Nothing waiting for you',
            tools: UI.seg('todo-filter', 'Which todos', [['pending', 'Open'], ['done', 'Done'], ['all', 'All']], this.filter) });
        root.querySelector('[data-p="list"]').innerHTML = this.sections().map(([name, items, warn]) => `<section><h2 class="t ${warn ? 'warn' : ''}">${name}</h2>${items.map(t => this.rowHtml(t)).join('')}</section>`).join('')
            || `<div class="lede">Nothing here${this.filter === 'done' ? ' yet' : '. Add one above'}</div>`;
        const sel = root.querySelector('#todo-add-group'), cur = sel.value;
        sel.innerHTML = this.groups.map(g => `<option value="${g.id}">${UI.esc(g.name)}</option>`).join('');
        const general = this.groups.find(g => g.name.toLowerCase() === 'general');
        sel.value = this.selectedGroup !== 'all' ? this.selectedGroup : cur || (general ? general.id : sel.value);
        const pick = (id, name, n) => `<button type="button" class="btn-t group-pick" data-ui="todo-group" data-id="${id}" aria-pressed="${String(id) === String(this.selectedGroup)}"><span>${UI.esc(name)}</span><span>${n}</span></button>`;
        const n = (id) => open.filter(t => String(t.group) === String(id)).length;
        root.querySelector('[data-p="groups"]').innerHTML = `<h2 class="t">Groups</h2>${pick('all', 'All', open.length)}${this.groups.map(g => pick(g.id, g.name, n(g.id))).join('')}
            <button type="button" class="btn-t" data-ui="todo-groups">Manage groups</button>
            ${stale.length ? `<p class="mut" style="margin:20px 0 0">${stale.length} old todo${stale.length === 1 ? ' is' : 's are'} parked in your backlog so ${stale.length === 1 ? 'it does' : 'they do'}n&rsquo;t crowd this list</p>
                <button type="button" class="btn-t" data-ui="todo-backlog">${this.backlogOnly ? 'Back to my list' : 'Review backlog'}</button>` : ''}`;
    },

    mount(root) {
        root.dataset.ready = '1';
        root.innerHTML = `<div class="page" data-p="head"></div>
            <form class="add-form" id="todo-add"><input class="in-u" id="todo-add-text" aria-label="New todo" autocomplete="off" placeholder="Add a todo, like: Send marks Monday 4 pm">
                <select class="in-u" id="todo-add-group" aria-label="Group"></select>
                <button type="submit" class="btn-p" aria-label="Add todo" title="Add todo">${UI.icon('plus')}</button><div class="add-hint" id="todo-add-hint" aria-live="polite"></div></form>
            <div class="cols"><div class="wide" style="display:flex;flex-direction:column;gap:28px" data-p="list"></div><section class="slim" aria-label="Groups" data-p="groups"></section></div>`;
        const input = root.querySelector('#todo-add-text'), hint = root.querySelector('#todo-add-hint');
        input.addEventListener('input', () => {
            const p = this.parse(input.value);
            hint.textContent = p.deadline ? `Due ${p.deadline.toLocaleDateString('en-GB', { weekday: 'long', day: 'numeric', month: 'long' })}${p.deadline.getHours() === 23 && p.deadline.getMinutes() === 59 ? '' : ` at ${UI.time(p.deadline)}`}` : '';
        });
        root.querySelector('#todo-add').addEventListener('submit', async (e) => {
            e.preventDefault();
            const p = this.parse(input.value);
            if (!p.name) return input.focus();
            const body = { task_name: p.name, group: Number(root.querySelector('#todo-add-group').value) || undefined };
            if (p.deadline) body.deadline = p.deadline.toISOString();
            const res = await apiClient.post('board/api/tasks/', body);
            if (res.status !== 'success') return showError(res.error);
            input.value = ''; hint.textContent = '';
            await this.reload();
            Resilient.refreshSoon();
        });
    },

    rowHtml(t) {
        const late = this.isLate(t), due = t.deadline ? this.when(t.deadline) : '';
        return `<div class="item ${t.is_done ? 'done' : ''}"><button type="button" class="hit" data-ui="todo-toggle" data-id="${t.id}" aria-pressed="${t.is_done}" aria-label="${UI.attr(`${t.is_done ? 'Reopen' : 'Mark done'}: ${t.task_name}`)}"><span class="ring ${t.is_done ? 'on' : ''}"></span><span>${UI.esc(t.task_name)}</span></button>
            ${t.group_name ? `<span class="when wd">${UI.esc(t.group_name)}</span>` : ''}<span class="when ${late ? 'late' : ''}">${due}</span>
            ${late ? `<button type="button" class="btn-s wd" data-ui="todo-today" data-id="${t.id}">Move to today</button>` : ''}
            <span style="display:flex"><button type="button" class="btn-i bare wd" data-fp="focus-entry" data-fp-global data-task="${t.id}" title="Focus on this" aria-label="Focus on ${UI.attr(t.task_name)}">${UI.icon('timer')}</button>
            <button type="button" class="btn-i bare" data-ui="todo-edit" data-id="${t.id}" title="Edit" aria-label="Edit ${UI.attr(t.task_name)}">${UI.icon('edit')}</button>
            <button type="button" class="btn-i bare wd" data-ui="todo-delete" data-id="${t.id}" title="Delete" aria-label="Delete ${UI.attr(t.task_name)}">${UI.icon('trash')}</button></span></div>`;
    },

    // ── Todos ──
    async toggleTodo(id) {
        const t = this.todos.find(x => x.id === id);
        if (!t) return;
        t.is_done = !t.is_done;
        this.render();
        const res = await apiClient.put(`board/api/tasks/${id}/`, { is_done: t.is_done }, { silent: true });
        if (res.status !== 'success') showError(res.error);
        else if (res.gamification) document.dispatchEvent(new CustomEvent('gamification', { detail: res.gamification }));
        await this.reload();
        General.loadProductivityScore();
        Resilient.refreshSoon();
    },
    async moveToToday(id) {
        const d = new Date();
        d.setHours(23, 59, 0, 0);
        const res = await apiClient.put(`board/api/tasks/${id}/`, { deadline: d.toISOString() });
        if (res.status !== 'success') return showError(res.error);
        await this.loadTodos();
        Resilient.refreshSoon();
    },
    async deleteTodo(id) {
        const res = await apiClient.delete(`board/api/tasks/${id}/`);
        if (res.status !== 'success') return showError(res.error);
        await this.reload();
        Resilient.refreshSoon();
    },

    showEditTaskModal(id) {
        const t = this.todos.find(x => x.id === id);
        if (!t) return;
        document.getElementById('editTaskId').value = id;
        document.getElementById('editTaskName').value = t.task_name;
        document.getElementById('editTaskGroup').innerHTML = this.groups.map(g => `<option value="${g.id}" ${g.id == t.group ? 'selected' : ''}>${UI.esc(g.name)}</option>`).join('');
        const d = t.deadline && new Date(t.deadline), pad = (n) => String(n).padStart(2, '0');
        document.getElementById('editTaskDeadline').value = d ? `${getDate(d)}T${pad(d.getHours())}:${pad(d.getMinutes())}` : '';
        new bootstrap.Modal(document.getElementById('editTaskModal')).show();
        setTimeout(() => document.getElementById('editTaskName').focus(), 300);
    },
    async saveEditTask() {
        const id = document.getElementById('editTaskId').value;
        const task_name = document.getElementById('editTaskName').value.trim();
        if (!task_name) return;
        const deadline = document.getElementById('editTaskDeadline').value;
        const res = await apiClient.put(`board/api/tasks/${id}/`, {
            task_name, group: parseInt(document.getElementById('editTaskGroup').value), deadline: deadline ? new Date(deadline).toISOString() : null });
        if (res.status !== 'success') return showError(res.error);
        bootstrap.Modal.getInstance(document.getElementById('editTaskModal')).hide();
        await this.reload();
        Resilient.refreshSoon();
    },

    // ── Groups ──
    _groupModal(title, id, name) {
        document.getElementById('groupNameInput').value = name;
        document.getElementById('groupEditId').value = id;
        document.getElementById('groupModalTitle').textContent = title;
        new bootstrap.Modal(document.getElementById('groupModal')).show();
        setTimeout(() => document.getElementById('groupNameInput').focus(), 300);
    },
    showAddGroupModal() { this._groupModal('New group', '', ''); },
    showRenameGroupModal(id, name) { this._groupModal('Rename group', id, name); },
    async saveGroup() {
        const name = document.getElementById('groupNameInput').value.trim(), id = document.getElementById('groupEditId').value;
        if (!name) return;
        const res = id ? await apiClient.put(`board/api/task_groups/${id}/`, { name }) : await apiClient.post('board/api/task_groups/', { name });
        if (res.status !== 'success') return showError(res.error);
        bootstrap.Modal.getInstance(document.getElementById('groupModal')).hide();
        await this.loadGroups();
    },
    showManageGroupsModal() {
        this.renderManageGroupsList();
        new bootstrap.Modal(document.getElementById('manageGroupsModal')).show();
    },
    renderManageGroupsList() {
        const list = document.getElementById('manageGroupsList');
        if (!list) return;
        list.innerHTML = this.groups.map(g => {
            const general = g.name.toLowerCase() === 'general';
            return `<div class="item"><span style="flex:1;font-weight:600">${UI.esc(g.name)}</span><span class="when">${g.pending_count} open</span><span style="display:flex">
                ${UI.btnIcon('group-rename', 'edit', `Rename ${g.name}`, `data-id="${g.id}"`)}&nbsp;${UI.btnIcon('group-delete', 'trash', general ? 'General cannot be deleted' : `Delete ${g.name}`, `data-id="${g.id}" ${general ? 'disabled' : ''}`)}</span></div>`;
        }).join('') || '<p class="mut">No groups yet</p>';
    },
    _fromManager(fn) {
        bootstrap.Modal.getInstance(document.getElementById('manageGroupsModal'))?.hide();
        setTimeout(fn, 350);
    },
    addGroupFromManager() { this._fromManager(() => this.showAddGroupModal()); },
    async deleteGroup(id) {
        const g = this.groups.find(x => x.id === id);
        if (!g || !confirm(`Delete "${g.name}"? Its todos move to General.`)) return;
        const res = await apiClient.delete(`board/api/task_groups/${id}/`);
        if (res.status !== 'success') return showError(res.error);
        if (String(this.selectedGroup) === String(id)) this.selectedGroup = 'all';
        await this.reload();
        this.renderManageGroupsList();
    },
};

UI.on({
    'todo-filter': (el) => { TodosPane.filter = el.dataset.val; TodosPane.backlogOnly = false; TodosPane.render(); },
    'todo-group': (el) => { TodosPane.selectedGroup = el.dataset.id; TodosPane.render(); },
    'todo-groups': () => TodosPane.showManageGroupsModal(),
    'todo-backlog': () => { TodosPane.backlogOnly = !TodosPane.backlogOnly; TodosPane.filter = 'pending'; TodosPane.render(); },
    'todo-toggle': (el) => TodosPane.toggleTodo(Number(el.dataset.id)),
    'todo-today': (el) => TodosPane.moveToToday(Number(el.dataset.id)),
    'todo-edit': (el) => TodosPane.showEditTaskModal(Number(el.dataset.id)),
    'todo-delete': (el) => TodosPane.deleteTodo(Number(el.dataset.id)),
    'group-rename': (el) => { const g = TodosPane.groups.find(x => x.id === Number(el.dataset.id)); TodosPane._fromManager(() => TodosPane.showRenameGroupModal(g.id, g.name)); },
    'group-delete': (el) => TodosPane.deleteGroup(Number(el.dataset.id)),
});

function initTodosPane() { TodosPane.init(); }
