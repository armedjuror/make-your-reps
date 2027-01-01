/**
 * default-pane.js — Home pane logic
 * Search and what Today loads first. Identical in the web app and the extension
 */

const DefaultPane = {
    searchEngines: [],
    currentEngine: 'google',
    init() {
        this.currentEngine = AppConfig.userDetail?.default_search_engine || 'google';
        Greeting.init();
        General.startClock();
        General.loadProductivityScore();
        this.loadSearchEngines();
        document.getElementById('search-engine-dropdown')?.addEventListener('click', (e) => {
            const opt = e.target.closest('[data-action="select-engine"]');
            if (opt) this.selectEngine(opt.dataset.key);
        });
    },
    async loadSearchEngines() {
        const res = await apiClient.get('board/api/search_engines/');
        if (res.status === 'success') {
            this.searchEngines = res.data;
            this.updateSearchIcon();
            this.buildSearchDropdown();
        }
    },
    updateSearchIcon() {
        const engine = this.searchEngines.find(e => e.key === this.currentEngine);
        const iconEl = document.getElementById('search-engine-icon');
        if (engine && iconEl) {
            iconEl.className = engine.icon;
        }
    },
    buildSearchDropdown() {
        const dropdown = document.getElementById('search-engine-dropdown');
        if (!dropdown) return;
        dropdown.innerHTML = this.searchEngines.map(e => `
            <div class="search-engine-option ${e.key === this.currentEngine ? 'active' : ''}"
                 data-action="select-engine" data-key="${e.key}">
                <i class="${e.icon}"></i>
                <span>${e.name}</span>
            </div>
        `).join('');
    },

    selectEngine(key) {
        this.currentEngine = key;
        this.updateSearchIcon();
        this.buildSearchDropdown();
        document.getElementById('search-engine-dropdown').classList.remove('show');
        document.getElementById('search-input').focus();
    },

    doSearch() {
        const query = document.getElementById('search-input').value.trim();
        if (!query) return;

        if (query.toLowerCase() === '/private') {
            document.getElementById('search-input').value = '';
            Resilient.privateCommand();
            return;
        }

        if (query.toLowerCase().startsWith('/ai ')) {
            const prompt = query.slice(4).trim();
            document.getElementById('search-input').value = '';
            AIAssistant.open(prompt);
            return;
        }

        const engine = this.searchEngines.find(e => e.key === this.currentEngine);
        if (engine) {
            document.getElementById('search-input').value = ''
            const url = engine.url_template.replace('{query}', encodeURIComponent(query));
            // The new tab page is already the tab to search from; the web app keeps itself open
            if (location.protocol === 'chrome-extension:') window.location.href = url; else window.open(url, '_blank');
        }
    }
};

function toggleSearchEngineDropdown() {
    document.getElementById('search-engine-dropdown').classList.toggle('show');
}

// Close dropdown when clicking outside
document.addEventListener('click', function (e) {
    if (!e.target.closest('.search-bar')) {
        const dd = document.getElementById('search-engine-dropdown');
        if (dd) dd.classList.remove('show');
    }
});

function initHomePane() {
    DefaultPane.init();
    Timeline.init();
    ReadingList.loadFeatured();
    if (typeof FocusPlayer !== 'undefined') FocusPlayer.loadFocusedToday();
    Habits.init();
    Gamification.load();
    UI.refreshCounts();
}