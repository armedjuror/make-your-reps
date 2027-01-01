/**
 * theme.js — Theme switching.
 *
 * The active theme lives on <html data-theme="...">. CSS variables for each
 * theme are defined in style.css. The last-used theme is cached in
 * localStorage so the inline script in <head> can apply it before first paint.
 * Must be loaded before config.js.
 */

const Theme = {
    storageKey: 'mr_theme',
    fallback: 'ink',
    all: ['gym', 'ink', 'terminal', 'tech', 'aurora', 'coach', 'garden', 'orbit', 'quest'],
    about: {
        gym: ['Gym', 'Race yourself'], ink: ['Ink', 'A warm notebook'], terminal: ['Terminal', 'A log of your day'], tech: ['Tech', 'A control panel'],
        aurora: ['Aurora', 'Light and glass'], coach: ['Coach', 'Someone pushing you'], garden: ['Garden', 'Soft and calm'],
        orbit: ['Orbit', 'Mission control'], quest: ['Quest', 'Your day as a game'],
    },
    // Background, text and accent of each theme's card in the picker
    swatch: {
        gym: ['#262938', '#fff', '#b4f22a'], ink: ['radial-gradient(circle at 50% 40%, #403c37, #14110e)', '#e8e3d3', '#ba8238'], terminal: ['#050806', '#c8e6c9', '#4ade80'],
        tech: ['linear-gradient(#0c1d44, #071231)', '#dbeafe', '#38bdf8'], aurora: ['linear-gradient(135deg, #ece7ff, #e6f4ff)', '#1e1b4b', '#6d5ef0'],
        coach: ['repeating-linear-gradient(135deg, #1b1a10 0 14px, #0b0b0b 14px 28px)', '#f5f5f4', '#facc15'], garden: ['linear-gradient(#fbfdf6, #dcead0)', '#2a3826', '#4f8a4e'],
        orbit: ['radial-gradient(circle at 50% 110%, #3a2370, #0a0618 70%)', '#ece8ff', '#b794ff'], quest: ['linear-gradient(#6ec5ff 82%, #6fc24f 82%)', '#1a1a2e', '#e4372c'],
    },
    // Each theme ships with a font that suits it. Picking a theme applies that
    // font; the user can still pick another one afterwards in Settings.
    fonts: {
        gym: 'Figtree', ink: 'Montserrat', terminal: 'JetBrains Mono', tech: 'Space Grotesk', aurora: 'Plus Jakarta Sans',
        coach: 'Barlow Condensed', garden: 'Nunito', orbit: 'Space Mono', quest: 'DotGothic16',
    },
    // Small bits of wording that change with the theme's personality.
    copy: {
        _: { now: 'NOW', next: (u) => `NEXT · IN ${u}`, overdue: 'Overdue' },
        terminal: { now: 'NOW', next: (u) => `NEXT · T+${u}`, overdue: 'Errors' },
        tech: { now: 'NOW', next: (u) => `QUEUED · ${u}`, overdue: 'Overdue' },
        coach: { now: 'NOW', next: (u) => `UP NEXT · ${u}`, overdue: 'Missed reps' },
        garden: { now: 'now', next: (u) => `next · in ${u}`, overdue: 'Needs water' },
        orbit: { now: 'T-0', next: (u) => `T-MINUS ${u}`, overdue: 'Anomalies' },
        quest: { now: 'YOU ARE HERE', next: (u) => `NEXT QUEST · ${u}`, overdue: 'Unfinished quests' },
    },
    // Older theme names, mapped to the closest current one.
    legacy: { dark: 'ink', light: 'aurora', paper: 'aurora', plain: 'aurora', sensei: 'garden' },

    normalize(theme) {
        const t = this.legacy[theme] || theme;
        return this.all.includes(t) ? t : this.fallback;
    },

    text(key, ...args) {
        const c = this.copy[this.current()] || {};
        const v = (key in c) ? c[key] : this.copy._[key];
        return typeof v === 'function' ? v(...args) : v;
    },

    current() {
        return document.documentElement.getAttribute('data-theme') || this.fallback;
    },

    /** Apply a theme to the page and remember it locally. Does not save to the server. */
    apply(theme) {
        const t = this.normalize(theme);
        document.documentElement.setAttribute('data-theme', t);
        try { localStorage.setItem(this.storageKey, t); } catch (e) { /* storage unavailable */ }
        this.syncPicker();
        this.syncEdges();
        this.syncIcon();
        return t;
    },

    /** The browser bar and the PWA's top and bottom edges take the theme's background. */
    syncEdges() {
        const m = document.querySelector('meta[name="theme-color"]');
        const c = getComputedStyle(document.documentElement).getPropertyValue('--paper-bg-end').trim();
        if (m && c) m.setAttribute('content', c);
    },

    /** The tab icon is the logo in the theme's colours. */
    syncIcon() {
        if (typeof UI === 'undefined' || !UI.LOGO) return;
        const css = getComputedStyle(document.documentElement), v = (n) => css.getPropertyValue(n).trim();
        const legs = v('--ink-black'), tick = v('--ink-brown'), bg = v('--u-solid');
        if (!legs || !tick || !bg) return;
        const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="-14 -14 128 128"><rect x="-14" y="-14" width="128" height="128" rx="30" fill="${bg}"/>`
            + `<g fill="none" stroke-width="16" stroke-linecap="round" stroke-linejoin="round"><path stroke="${legs}" d="${UI.LOGO.legs}"/><path stroke="${tick}" d="${UI.LOGO.tick}"/></g></svg>`;
        let link = document.querySelector('link[rel="icon"]');
        if (!link) { link = document.head.appendChild(document.createElement('link')); link.rel = 'icon'; }
        link.type = 'image/svg+xml';
        link.href = `data:image/svg+xml,${encodeURIComponent(svg)}`;
    },

    /** Apply a theme and save it to the user's account. */
    set(theme) {
        const t = this.apply(theme);
        const font = this.fonts[t];
        if (typeof AppConfig !== 'undefined' && AppConfig.userDetail) {
            AppConfig.userDetail.default_theme = t;
            if (font) AppConfig.userDetail.font_family = font;
        }
        // The theme's own font comes with it; Settings > Font can still override it.
        if (font && typeof applyFont === 'function') {
            applyFont(font);
            const sel = document.getElementById('fontSelect');
            if (sel) sel.value = font;
        }
        apiClient.put('board/api/user_details/', font ? { default_theme: t, font_family: font } : { default_theme: t }, { silent: true });
        if (typeof Greeting !== 'undefined') Greeting.schedule();
        if (typeof Timeline !== 'undefined' && Timeline.events && Timeline.events.length) Timeline.render();
        return t;
    },

    // ── Completion effect: each theme celebrates in its own way ──
    fx: {
        terminal: { cls: 'mr-fx-term', html: () => '[ ok ]', ms: 900 },
        tech: { cls: 'mr-fx-tech', html: () => '', ms: 900 },
        aurora: { cls: 'mr-fx-aurora', html: () => '✦', ms: 1100 },
        gym: { cls: 'mr-fx-gym', html: () => '+1', ms: 900 },
        coach: { cls: 'mr-fx-coach', html: () => '+1 REP', ms: 900, shake: true },
        garden: { cls: 'mr-fx-garden', html: () => '🌸', ms: 1500 },
        orbit: { cls: 'mr-fx-orbit', html: () => '<span>NOMINAL</span>', ms: 1200 },
        quest: { cls: 'mr-fx-quest', html: (pts) => `+${pts || 10} XP`, ms: 1100 },
    },

    celebrate(points) {
        const fx = this.fx[this.current()];
        if (!fx) return;
        try {
            if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
            const el = document.createElement('div');
            el.className = `mr-fx ${fx.cls}`;
            el.setAttribute('aria-hidden', 'true');
            el.innerHTML = fx.html(points);
            document.body.appendChild(el);
            if (fx.shake) {
                document.body.classList.add('mr-shake');
                setTimeout(() => document.body.classList.remove('mr-shake'), 350);
            }
            setTimeout(() => el.remove(), fx.ms + 100);
        } catch (e) { /* purely decorative */ }
    },

    /** Reflect the active theme in the settings picker. */
    syncPicker() {
        const active = this.current();
        document.querySelectorAll('.theme-swatch[data-theme-value]').forEach(btn => {
            const on = btn.dataset.themeValue === active;
            btn.setAttribute('aria-pressed', on ? 'true' : 'false');
            btn.classList.toggle('active', on);
        });
    },

    pickerHtml() {
        return this.all.map(t => {
            const [name, hint] = this.about[t], [bg, fg, accent] = this.swatch[t];
            return `<button type="button" class="theme-swatch" data-theme-value="${t}" aria-pressed="false" style="--tb:${bg};--tf:${fg};--ta:${accent}"><b>${name}</b><small>${hint}</small></button>`;
        }).join('');
    },

    bindPicker() {
        const box = document.querySelector('.theme-swatches');
        if (box && !box.children.length) box.innerHTML = this.pickerHtml();
        document.querySelectorAll('.theme-swatch[data-theme-value]').forEach(btn => {
            btn.addEventListener('click', () => this.set(btn.dataset.themeValue));
        });
        this.syncPicker();
    },

    /** Open Settings on its Themes tab (theme, font, clock). */
    openAppearance() {
        switchPane('settings');
        Settings.openTab('sp-appearance');
        window.scrollTo({ top: 0 });
    },
};
