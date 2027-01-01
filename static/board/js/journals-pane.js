/**
 * journals-pane.js — Journal: today's entry, a question to start from, the month, and
 * the other books. Identical in the web app and the extension (no inline handlers).
 */
const JournalPane = {
    currentYear: new Date().getFullYear(),
    currentMonth: new Date().getMonth(), // 0-indexed
    journalData: {},                     // { 'YYYY-MM-DD': { journal: '...', notes: n } }
    date: null,
    peek: null,                          // the day whose text shows under the calendar
    book: 'daily',                       // 'daily' | a notebook id
    books: [],
    ask: 0,

    questions() {
        const day = UI.date(this.date, { weekday: 'long' });
        return [`What went better than last ${day}?`, 'What did you do today that the person you want to be would do?', 'What got in the way, and what would make it easier tomorrow?',
            'What are you grateful for today?', 'What did you learn today?', 'What is one thing to let go of tonight?'];
    },

    async init() {
        this.date = this.date || getDate(new Date());
        this.mount();
        await Promise.all([this.loadMonthData(), this.loadDay(this.date), this.loadBooks()]);
    },

    mount() {
        const root = document.getElementById('journal-root');
        if (!root || root.dataset.ready) return;
        root.dataset.ready = '1';
        root.innerHTML = `<div class="page" data-p="head"><div class="page-wait" role="status"><span></span>Loading&hellip;</div></div><div class="cols" data-p="daily"><div class="wide write journal-editor-section"><label for="journal-editor" id="journal-ask"></label>
                <textarea class="form-control journal-area" id="journal-editor" rows="10" placeholder="Two lines is enough" data-grow></textarea>
                <div class="row-gap" style="justify-content:space-between"><span class="mut" id="journal-save-status" aria-live="polite">Saves as you type</span><button type="button" class="btn-t" data-ui="journal-ask">Ask me something else</button></div></div>
            <section class="side" aria-label="Past entries"><div class="row-gap" style="justify-content:space-between;margin-bottom:16px">
                <div class="dropdown"><button type="button" class="journal-month-btn" id="journal-month-btn" data-bs-toggle="dropdown" data-bs-auto-close="outside" aria-expanded="false" aria-label="Choose a month"><span id="journal-month-title"></span>${UI.icon('down')}</button>
                    <div class="dropdown-menu month-picker" aria-labelledby="journal-month-btn"><div class="mp-head"><button type="button" class="mp-step" data-mp-year="-1" aria-label="Previous year">${UI.icon('left')}</button><span class="mp-year" id="journal-mp-year" aria-live="polite"></span>
                        <button type="button" class="mp-step" data-mp-year="1" aria-label="Next year">${UI.icon('right')}</button></div><div class="mp-grid" id="journal-mp-grid"></div></div></div>
                <span class="row-gap">${UI.btnIcon('journal-prev', 'left', 'Earlier month')}${UI.btnIcon('journal-next', 'right', 'Later month')}</span></div>
                <div class="jcal" id="journal-calendar-grid"></div><div class="past" id="journal-past" style="margin-top:20px"></div></section></div><div data-p="book" hidden></div>`;
        const ed = root.querySelector('#journal-editor');
        ed.addEventListener('input', () => { clearTimeout(this._typing); this.status('Writing'); this._typing = setTimeout(() => updateJournal(), 1200); });
        ed.addEventListener('blur', () => { if (this._typing) { clearTimeout(this._typing); this._typing = null; updateJournal(); } });
        this.bindMonthPicker();
    },
    status(text) { const el = document.getElementById('journal-save-status'); if (el) el.textContent = text; },

    // ── Month picker (the month title opens it) ─────────────
    pickerYear: null,

    bindMonthPicker() {
        const btn = document.getElementById('journal-month-btn');
        const menu = btn && btn.nextElementSibling;
        if (!btn || !menu || btn.dataset.bound) return;
        btn.dataset.bound = '1';
        btn.addEventListener('show.bs.dropdown', () => { this.pickerYear = this.currentYear; this.counts = {}; this.renderMonthPicker(); });
        btn.addEventListener('shown.bs.dropdown', () => menu.querySelector('.mp-month.active')?.focus());
        menu.addEventListener('click', (e) => {
            const step = e.target.closest('[data-mp-year]');
            if (step) { this.pickerYear += parseInt(step.dataset.mpYear, 10); return this.renderMonthPicker(); }
            const m = e.target.closest('[data-mp-month]');
            if (!m) return;
            this.currentYear = this.pickerYear;
            this.currentMonth = parseInt(m.dataset.mpMonth, 10);
            this.loadMonthData();
            bootstrap.Dropdown.getOrCreateInstance(btn).hide();
            btn.focus();
        });
    },
    counts: {},
    async loadMonthCounts(year) {
        if (this.counts[year]) return;
        const res = await apiClient.get(`board/api/journal_entries/months/?year=${year}`, { silent: true });
        this.counts[year] = res.status === 'success' ? res.data.months : {};
        if (this.pickerYear === year) this.renderMonthPicker();
    },
    renderMonthPicker() {
        const grid = document.getElementById('journal-mp-grid'), label = document.getElementById('journal-mp-year');
        if (!grid || !label) return;
        const now = new Date(), y = this.pickerYear, counts = this.counts[y];
        label.textContent = y;
        grid.innerHTML = Array.from({ length: 12 }, (_, i) => {
            const active = y === this.currentYear && i === this.currentMonth, isNow = y === now.getFullYear() && i === now.getMonth(), c = counts && counts[i + 1];
            const d = new Date(y, i, 1);
            return `<button type="button" class="mp-month${active ? ' active' : ''}${isNow ? ' is-now' : ''}${c ? ' has-entries' : ''}" data-mp-month="${i}" aria-pressed="${active}" aria-label="${d.toLocaleDateString('en-GB', { month: 'long', year: 'numeric' })}${c ? `, ${c} day${c === 1 ? '' : 's'} written` : ''}">
                <span class="mp-name">${d.toLocaleDateString('en-GB', { month: 'short' })}</span><span class="mp-count">${c || '&nbsp;'}</span></button>`;
        }).join('');
        if (!counts) this.loadMonthCounts(y);
    },

    step(n) {
        const d = new Date(this.currentYear, this.currentMonth + n, 1);
        this.currentYear = d.getFullYear();
        this.currentMonth = d.getMonth();
        return this.loadMonthData();
    },

    async loadMonthData() {
        const y = this.currentYear, m = String(this.currentMonth + 1).padStart(2, '0'), last = new Date(y, this.currentMonth + 1, 0).getDate();
        // Two weeks before it too, so the first of the month still has a last entry to show
        const from = UI.addDays(`${y}-${m}-01`, -14), to = `${y}-${m}-${String(last).padStart(2, '0')}`;
        // Notes logged with trackers also mark the day
        const [res, notes] = await Promise.all([apiClient.get(`board/api/daily_data/?start_date=${from}&end_date=${to}`, { silent: true }),
            apiClient.get(`board/api/journal_entries/?from=${from}&to=${to}`, { silent: true })]);
        this.journalData = {};
        if (res.status === 'success') res.data.forEach(e => { this.journalData[e.date] = { journal: e.journal || '' }; });
        if (notes.status === 'success') notes.data.forEach(n => { const d = this.journalData[n.date] || (this.journalData[n.date] = { journal: '' }); d.notes = (d.notes || 0) + 1; });
        this.peek = null;
        this.renderCalendar();
    },

    async loadDay(date) {
        this.date = date;
        const ed = document.getElementById('journal-editor');
        // No typing over a day whose words haven't arrived: they would be replaced when they do
        if (ed && ed.getAttribute('data-date') !== date) { ed.disabled = true; ed.value = ''; ed.placeholder = 'Loading\u2026'; }
        const res = await apiClient.get(`board/api/daily_data/${date}/`, { silent: true });
        if (ed && this.date === date) { ed.disabled = false; ed.placeholder = 'Two lines is enough'; ed.value = (res.status === 'success' && res.data.journal) || ''; ed.setAttribute('data-date', date); grow(ed); }
        this.render();
        if (typeof Trackers !== 'undefined') Trackers.journalNotes(date);
    },

    written(d) { const x = this.journalData[d]; return !!x && ((x.journal || '').trim().length > 0 || x.notes > 0); },

    render() {
        const root = document.getElementById('journal-root');
        if (!root || !root.dataset.ready) return;
        const today = getDate(new Date()), n = Object.keys(this.journalData).filter(d => d.startsWith(`${this.currentYear}-${String(this.currentMonth + 1).padStart(2, '0')}`) && this.written(d)).length;
        const month = new Date(this.currentYear, this.currentMonth, 1).toLocaleDateString('en-GB', { month: 'long' });
        const opts = [['daily', 'Daily'], ...this.books.filter(b => !b.is_default).map(b => [b.id, UI.esc(b.name)])];
        const writer = HabitsPage.habits.find(h => /journal|writ|diary/i.test(h.habit));
        const book = this.books.find(b => String(b.id) === String(this.book));
        root.querySelector('[data-p="head"]').innerHTML = UI.head({ be: book ? UI.esc(book.name) : `Be ${UI.esc((writer && UI.who(writer.identity)) || 'a writer')}`, act: book ? 'Add a line' : this.date === today ? 'Two lines' : UI.date(this.date, { day: 'numeric', month: 'long' }),
            lede: this.book === 'daily' ? `${UI.date(this.date)}${n ? `. You wrote on ${n} day${n === 1 ? '' : 's'} in ${month}` : ''}` : '',
            tools: `${opts.length > 1 ? UI.seg('journal-book', 'Journal book', opts, this.book) : ''}${this.date !== today && this.book === 'daily' ? '<button type="button" class="btn-s" data-ui="journal-today">Today</button>' : ''}<button type="button" class="btn-s" data-ui="journal-new-book">New book</button>` });
        const qs = this.questions();
        document.getElementById('journal-ask').textContent = qs[this.ask % qs.length];
        root.querySelector('[data-p="daily"]').hidden = this.book !== 'daily';
        root.querySelector('[data-p="book"]').hidden = this.book === 'daily';
        root.querySelectorAll('textarea[data-grow]').forEach(grow);     // it may have been filled while hidden
    },

    renderCalendar() {
        const grid = document.getElementById('journal-calendar-grid');
        if (!grid) return;
        const y = this.currentYear, m = this.currentMonth, today = getDate(new Date());
        document.getElementById('journal-month-title').textContent = new Date(y, m, 1).toLocaleDateString('en-GB', { month: 'long', year: 'numeric' });
        const lead = (new Date(y, m, 1).getDay() + 6) % 7, last = new Date(y, m + 1, 0).getDate();
        let html = '<span></span>'.repeat(lead);
        for (let i = 1; i <= last; i++) {
            const d = `${y}-${String(m + 1).padStart(2, '0')}-${String(i).padStart(2, '0')}`, has = this.written(d);
            html += `<button type="button" class="${has ? 'has' : ''} ${d === this.date ? 'on' : ''} ${d === today ? 'now' : ''}" data-ui="journal-day" data-date="${d}" ${d > today ? 'disabled' : ''} aria-label="${UI.date(d)}${has ? ', written' : ''}">${i}</button>`;
        }
        grid.innerHTML = html;
        // The last day with words, as a reminder of what it felt like
        const past = this.peek || Object.keys(this.journalData).filter(d => d !== this.date && (this.journalData[d].journal || '').trim()).sort().pop();
        const text = past ? (this.journalData[past].journal || '').trim() : '';
        document.getElementById('journal-past').innerHTML = text ? `<b style="font-size:18px">${UI.date(past, { day: 'numeric', month: 'long' })}</b><p>${UI.esc(text.length > 260 ? text.slice(0, 260) + '…' : text)}</p>` : '';
        this.render();
    },

    async openDay(date) {
        if (this._typing) { clearTimeout(this._typing); this._typing = null; await updateJournal(); }
        await this.loadDay(date);
        this.renderCalendar();
        document.getElementById('journal-editor')?.focus();
    },

    // ── Other books ──────────────────────────────────────────
    async loadBooks() {
        const res = await apiClient.get('board/api/journal_books/', { silent: true });
        if (res.status === 'success') this.books = res.data;
        if (this.book !== 'daily' && !this.books.some(b => String(b.id) === String(this.book))) this.book = 'daily';
        this.render();
    },
    async openBook(id) {
        this.book = id;
        this.render();
        if (id === 'daily') return;
        const box = document.querySelector('#journal-root [data-p="book"]');
        const res = await apiClient.get(`board/api/journal_books/${id}/entries/?limit=100`, { silent: true });
        if (String(this.book) !== String(id)) return;
        const rows = res.status === 'success' ? res.data : [];
        box.innerHTML = `<div class="cols"><div class="wide"><form class="write" id="book-add"><textarea class="form-control journal-area" style="min-height:140px" aria-label="New entry" placeholder="Write a line" data-grow></textarea><div><button type="submit" class="btn-p">Add</button></div></form>
            ${rows.map(e => `<div class="past" style="margin-top:22px"><b>${new Date(e.at).toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short' })}, ${UI.time(e.at)}</b><p style="white-space:pre-wrap">${UI.esc(e.text)}</p></div>`).join('') || '<div class="lede">Nothing in this book yet</div>'}</div>
            <section class="slim"><button type="button" class="btn-t bad" data-ui="journal-delete-book">Delete this book</button></section></div>`;
        box.querySelector('#book-add')?.addEventListener('submit', async (ev) => {
            ev.preventDefault();
            const ta = ev.target.querySelector('textarea');
            if (!ta.value.trim()) return ta.focus();
            const res = await apiClient.post(`board/api/journal_books/${id}/entries/`, { text: ta.value.trim() });
            if (res.status !== 'success') return showError(res.error);
            this.openBook(id);
        });
    },
    async newBook() {
        const got = await apiClient.get('board/api/metrics/', { silent: true });
        const list = got.status === 'success' ? (Array.isArray(got.data) ? got.data : got.data.metrics || []) : [];
        const free = list.filter(m => !this.books.some(b => b.metric === m.id));
        const track = free.length ? { html: `It is for <select class="form-input" id="jb-metric"><option value="">no tracker in particular</option>${free.map(m => `<option value="${m.id}">${UI.esc(m.name)}</option>`).join('')}</select>,` } : null;
        Resilient.dialog('New book', Resilient.say({ html: 'Call it <input type="text" class="form-input" id="jb-name" maxlength="64" placeholder="Class notes">', need: true }, track,
            { html: 'and keep it <select class="form-input" id="jb-private"><option value="">visible</option><option value="1">private until I unlock</option></select>.' }), [{ label: 'Cancel' }, { label: 'Create', primary: true, run: async (o) => {
            const name = o.querySelector('#jb-name').value.trim();
            if (!name) return 'Give it a name';
            const res = await apiClient.post('board/api/journal_books/', { name, is_private: !!o.querySelector('#jb-private').value, metric: o.querySelector('#jb-metric')?.value || null });
            if (res.status !== 'success') return res.error || 'Could not create it';
            await this.loadBooks();
            if (this.books.some(b => b.id === res.data.id)) this.openBook(res.data.id);
            return true;
        } }], 'fa-book');
    },
    async deleteBook() {
        const b = this.books.find(x => String(x.id) === String(this.book));
        if (!b || !confirm(`Delete "${b.name}" and everything in it? This cannot be undone.`)) return;
        const res = await apiClient.delete(`board/api/journal_books/${b.id}/`);
        if (res.status !== 'success') return showError(res.error);
        this.book = 'daily';
        this.loadBooks();
    },
};

UI.on({
    'journal-ask': () => { JournalPane.ask++; JournalPane.render(); },
    'journal-prev': () => JournalPane.step(-1),
    'journal-next': () => JournalPane.step(1),
    'journal-day': (el) => JournalPane.openDay(el.dataset.date),
    'journal-today': () => { const n = new Date(); JournalPane.currentYear = n.getFullYear(); JournalPane.currentMonth = n.getMonth(); JournalPane.openDay(getDate(n)).then(() => JournalPane.loadMonthData()); },
    'journal-book': (el) => JournalPane.openBook(el.dataset.val),
    'journal-new-book': () => JournalPane.newBook(),
    'journal-delete-book': () => JournalPane.deleteBook(),
});

/** A writing box as tall as its words. Browsers with field-sizing do this in CSS. */
function grow(ta) {
    if (CSS.supports('field-sizing', 'content') || !ta.offsetParent) return;
    ta.style.height = 'auto';
    ta.style.height = `${ta.scrollHeight + 2}px`;
}
document.addEventListener('input', (e) => { if (e.target.matches('textarea[data-grow]')) grow(e.target); });
window.addEventListener('resize', () => document.querySelectorAll('textarea[data-grow]').forEach(grow));

async function updateJournal() {
    const editor = document.getElementById('journal-editor');
    if (!editor) return;
    JournalPane._typing = null;
    const date = editor.getAttribute('data-date') || getDate(new Date()), journal = editor.value;
    JournalPane.status('Saving');
    const res = await apiClient.put(`board/api/daily_data/${date}/`, { journal }, { silent: true });
    if (res.status !== 'success') {
        const offline = /network|fetch/i.test(String(res.error));
        JournalPane.status(offline ? 'Not saved. Check your connection' : 'Not saved');
        return offline ? undefined : showError(res.error);
    }
    (JournalPane.journalData[date] = JournalPane.journalData[date] || {}).journal = journal;
    JournalPane.renderCalendar();
    JournalPane.status('Saved');
    General.loadProductivityScore();
    Resilient.refreshSoon();
    // The journaling habit follows the journal, so its tick may have changed
    if (AppConfig.userDetail && AppConfig.userDetail.journal_habit) {
        clearTimeout(JournalPane._habitsSoon);
        JournalPane._habitsSoon = setTimeout(loadHabits, 1500);
    }
}

function initJournalsPane() { JournalPane.init(); }
