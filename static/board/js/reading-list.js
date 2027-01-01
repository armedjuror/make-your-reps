/**
 * reading-list.js — Bookmarks: the pinned row under the search bar and the Bookmarks page.
 * Identical in the web app and the extension (no inline handlers).
 */
const ReadingList = {
    items: [],
    view: 'all',          // 'all' | 'pinned' | 'list'

    async fetch() {
        const res = await apiClient.get('board/api/reading_list/', { silent: true });
        if (res.status === 'success') this.items = res.data;
        return res;
    },
    async loadFeatured() { await this.fetch(); this.renderPins(); },
    async loadAll() { await this.fetch(); this.renderPins(); this.render(); },

    inExtension() { return typeof chrome !== 'undefined' && !!(chrome.runtime && chrome.runtime.id && chrome.tabs); },

    /** In the extension, a bookmark that stands for an installed extension opens it instead of its URL. */
    bind() {
        if (this._bound) return;
        this._bound = true;
        document.addEventListener('click', (e) => {
            const link = e.target.closest('a[data-ext-bookmark]');
            if (!link || !this.inExtension() || e.ctrlKey || e.metaKey || e.shiftKey || e.button !== 0) return;
            const item = this.items.find(i => String(i.id) === link.dataset.extBookmark);
            if (!item?.extension_ids?.length) return;
            e.preventDefault();
            this.openExtensionOrUrl(item.extension_ids, link.href);
        }, true);
        // A favicon that fails to load leaves the letter behind it
        document.addEventListener('error', (e) => { if (e.target.matches?.('img[data-letter]')) e.target.replaceWith(e.target.dataset.letter); }, true);
    },
    async openExtensionOrUrl(ids, url) {
        for (const id of ids) {
            try {
                const res = await chrome.runtime.sendMessage(id, { type: 'open-dashboard' });
                if (res?.ok) return;
            } catch (e) { /* not installed in this browser, or an older version */ }
        }
        chrome.tabs.create({ url });
    },

    /** Only web addresses become links: anything else (javascript:, data:) is dropped. */
    url(u) { return /^https?:\/\//i.test(u || '') ? u : '#'; },
    host(u) { try { return new URL(u).hostname.replace(/^www\./, ''); } catch (e) { return u; } },
    icon(item) {
        const letter = UI.esc((item.name || '?').trim().charAt(0).toUpperCase());
        return item.icon ? `<img src="${UI.attr(this.url(item.icon))}" alt="" loading="lazy" data-letter="${letter}">` : letter;
    },
    extAttr(item) { return item.extension_ids?.length ? ` data-ext-bookmark="${UI.attr(item.id)}"` : ''; },
    link(item) { return `href="${UI.attr(this.url(item.url))}" target="_blank" rel="noopener"${this.extAttr(item)}`; },

    renderPins() {
        this.bind();
        const row = document.getElementById('pins');
        if (!row) return;
        const pinned = this.items.filter(i => i.is_featured);
        row.innerHTML = pinned.slice(0, 14).map(i => `<a class="pin" ${this.link(i)} title="${UI.attr(i.name)}" aria-label="${UI.attr(i.name)}">${this.icon(i)}</a>`).join('')
            + `<a class="pin all" href="#reading-list" data-go="reading-list" title="All bookmarks" aria-label="All bookmarks">${UI.icon('grid')}</a>`;
    },

    render() {
        const root = document.getElementById('bookmarks-root');
        if (!root) return;
        if (!root.dataset.ready) this.mount(root);
        const all = this.items, pinned = all.filter(i => i.is_featured), list = all.filter(i => !i.is_featured);
        const show = { all, pinned, list }[this.view];
        root.querySelector('[data-p="head"]').innerHTML = UI.head({ be: `${all.length} <span style="color:var(--ink-black);-webkit-text-fill-color:currentColor">saved</span>`, act: `${list.length} to read`, back: 'you',
            lede: 'Pinned links sit under the search bar on every page', tools: UI.seg('bookmark-view', 'Which bookmarks', [['all', 'All'], ['pinned', 'Pinned'], ['list', 'Reading list']], this.view) });
        root.querySelector('[data-p="list"]').innerHTML = show.map(i => `<div class="tile"><span class="ic">${this.icon(i)}</span><a ${this.link(i)}><b>${UI.esc(i.name)}</b></a><small>${UI.esc(this.host(i.url))}</small>
            ${i.virtual ? '' : `<span class="tools"><button type="button" class="btn-i bare" data-ui="bookmark-edit" data-id="${i.id}" title="Edit" aria-label="Edit ${UI.attr(i.name)}">${UI.icon('edit')}</button>
                <button type="button" class="btn-i bare" data-ui="bookmark-pin" data-id="${i.id}" aria-pressed="${!!i.is_featured}" title="${i.is_featured ? 'Unpin' : 'Pin'}" aria-label="${i.is_featured ? 'Unpin' : 'Pin'} ${UI.attr(i.name)}">${UI.icon('pin')}</button></span>`}</div>`).join('') || '<div class="lede">Nothing here yet. Paste a link above</div>';
    },
    mount(root) {
        root.dataset.ready = '1';
        root.innerHTML = `<div class="page" data-p="head"></div><form class="add-form"><input class="in-u" type="text" inputmode="url" aria-label="Link to save" autocomplete="off" placeholder="Paste a link to save it">
            <button type="submit" class="btn-p" aria-label="Save link" title="Save link">${UI.icon('plus')}</button></form><div class="tiles" data-p="list"></div>`;
        root.querySelector('form').addEventListener('submit', async (e) => {
            e.preventDefault();
            const input = root.querySelector('form input'), raw = input.value.trim();
            if (!raw) return input.focus();
            const url = /^https?:\/\//i.test(raw) ? raw : `https://${raw}`;
            const host = this.host(url), name = host.split('.')[0];
            const res = await apiClient.post('board/api/reading_list/', { name: UI.cap(name), url, icon: null, is_featured: false });
            if (res.status !== 'success') return showError(res.error);
            input.value = '';
            this.loadAll();
        });
    },

    showEditModal(id) { const item = this.items.find(i => String(i.id) === String(id)); if (item) this.showAddModal(item); },
    showAddModal(item = null) {
        document.getElementById('rlName').value = item ? item.name : '';
        document.getElementById('rlUrl').value = item ? item.url : '';
        document.getElementById('rlIcon').value = item ? (item.icon || '') : '';
        document.getElementById('rlFeatured').checked = item ? item.is_featured : true;
        document.getElementById('rlEditId').value = item ? item.id : '';
        document.getElementById('readingListModalTitle').textContent = item ? 'Edit bookmark' : 'Save a link';
        const del = document.getElementById('rlDeleteBtn');
        if (del) { del.style.display = item ? 'inline-flex' : 'none'; del.setAttribute('data-id', item ? item.id : ''); }
        new bootstrap.Modal(document.getElementById('readingListModal')).show();
    },
    _hide() { bootstrap.Modal.getInstance(document.getElementById('readingListModal'))?.hide(); },

    async save() {
        const name = document.getElementById('rlName').value.trim(), url = document.getElementById('rlUrl').value.trim();
        if (!name || !url) return showError('Name and URL are required');
        const body = { name, url, icon: document.getElementById('rlIcon').value.trim() || null, is_featured: document.getElementById('rlFeatured').checked };
        const id = document.getElementById('rlEditId').value;
        const res = id ? await apiClient.put(`board/api/reading_list/${id}/`, body) : await apiClient.post('board/api/reading_list/', body);
        if (res.status !== 'success') return showError(res.error);
        this._hide();
        this.loadAll();
    },
    async pin(id) {
        const item = this.items.find(i => String(i.id) === String(id));
        if (!item) return;
        const res = await apiClient.put(`board/api/reading_list/${id}/`, { name: item.name, url: item.url, icon: item.icon, is_featured: !item.is_featured });
        if (res.status !== 'success') return showError(res.error);
        this.loadAll();
    },
    async deleteSelected() {
        const id = document.getElementById('rlDeleteBtn').getAttribute('data-id');
        if (!id) return;
        this._hide();
        const res = await apiClient.delete(`board/api/reading_list/${id}/`);
        if (res.status !== 'success') return showError(res.error);
        this.loadAll();
    },
};

UI.on({
    'bookmark-view': (el) => { ReadingList.view = el.dataset.val; ReadingList.render(); },
    'bookmark-edit': (el) => ReadingList.showEditModal(el.dataset.id),
    'bookmark-pin': (el) => ReadingList.pin(el.dataset.id),
});
