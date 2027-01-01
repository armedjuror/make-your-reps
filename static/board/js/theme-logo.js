/**
 * theme-logo.js — keeps the logo (tab icon, home-screen icon and every
 * <img data-logo>) in the active theme's colours. Follows data-theme changes.
 */
(function () {
    const base = document.currentScript.src.replace(/board\/js\/theme-logo\.js.*$/, 'images/logo/');
    const all = ['forge', 'ink', 'terminal', 'tech', 'aurora', 'coach', 'garden', 'orbit', 'quest'];
    const legacy = { gym: 'forge', dark: 'ink', light: 'aurora', paper: 'aurora', plain: 'aurora', sensei: 'garden' };

    function theme() {
        let t = (document.body && document.body.getAttribute('data-theme'))
            || document.documentElement.getAttribute('data-theme');
        if (!t) { try { t = localStorage.getItem('mr_theme'); } catch (e) { /* storage unavailable */ } }
        t = legacy[t] || t;
        return all.indexOf(t) < 0 ? 'ink' : t;
    }

    const url = () => `${base}${theme()}.png`;

    function sync() {
        const src = url();
        document.querySelectorAll('link[rel="icon"], link[rel="apple-touch-icon"]').forEach((l) => {
            if (l.rel === 'icon') l.type = 'image/png';
            if (l.href !== src) l.href = src;
        });
        document.querySelectorAll('img[data-logo]').forEach((i) => { if (i.src !== src) i.src = src; });
    }

    window.ThemeLogo = { url };

    function start() {
        sync();
        const watch = new MutationObserver(sync);
        [document.documentElement, document.body].forEach((el) =>
            watch.observe(el, { attributes: true, attributeFilter: ['data-theme'] }));
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
    else start();
})();
