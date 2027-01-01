/**
 * busy.js — says something is happening. Whatever the user asked for that takes
 * more than a moment shows a bar at the top and a spinner on what they pressed.
 * Identical in the web app and the extension.
 */
(function () {
    let pressed = null, again = null, at = 0, running = 0, timer = null, marked = null;

    const press = (e) => { const el = e.target.closest && e.target.closest('button, a, [role="button"], [data-ui]'); if (el) { pressed = el; again = finder(el); at = Date.now(); } };
    /** A screen that redraws replaces what was pressed: remember how to find it again. */
    const finder = (el) => {
        if (el.id) return `#${CSS.escape(el.id)}`;
        const a = ['data-ui', 'data-id', 'data-val', 'data-kind', 'data-date', 'data-habit'].filter(n => el.hasAttribute(n));
        return a.length ? a.map(n => `[${n}="${CSS.escape(el.getAttribute(n))}"]`).join('') : null;
    };
    document.addEventListener('click', press, true);
    document.addEventListener('keydown', (e) => { if (e.key === 'Enter') at = Date.now(); }, true);

    function show() {
        document.body.classList.add('busy');
        const el = pressed && (pressed.isConnected ? pressed : again && document.querySelector(again));
        if (!el || !(el instanceof HTMLElement) || marked) return;
        marked = el;
        if (getComputedStyle(el).position === 'static') el.style.position = 'relative';
        el.classList.add('is-busy');
        el.setAttribute('aria-busy', 'true');
        el.appendChild(Object.assign(document.createElement('span'), { className: 'busy-spin' }));
    }

    function done() {
        at = Date.now();                       // a reload that follows is part of the same action
        if (--running > 0) return;
        clearTimeout(timer);
        timer = setTimeout(() => {
            if (running) return;
            timer = null;
            document.body.classList.remove('busy');
            if (!marked) return;
            marked.querySelector(':scope > .busy-spin')?.remove();
            marked.classList.remove('is-busy');
            marked.removeAttribute('aria-busy');
            marked = null;
        }, 80);
    }

    for (const m of ['get', 'post', 'put', 'patch', 'delete']) {
        const send = apiClient[m].bind(apiClient);
        apiClient[m] = async (url, ...rest) => {
            const asked = !url.includes('streak_events') && Date.now() - at < 600;
            if (!asked) return send(url, ...rest);
            if (running++ === 0) { clearTimeout(timer); timer = setTimeout(show, 180); }
            try { return await send(url, ...rest); } finally { done(); }
        };
    }
})();
