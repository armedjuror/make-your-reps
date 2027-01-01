/**
 * activity-poster.js — the workout / focus poster (PRD "Share poster and gamification").
 * Identical in the web app and the Chrome extension. Uses SharePoster.internal for drawing helpers.
 *
 *   ActivityPoster.open({
 *       kind: 'workout' | 'focus', label, title, icon, dateLabel?,
 *       stats: [{ key, label, value }],      // every stat the user may pick from
 *       defaults: ['duration', 'sets', ...],  // picked at first (max 4)
 *       big: 'duration',                      // the stat the "Big number" layout starts with
 *   })
 *
 * Rendered on a <canvas> at 1080 × 1350 (feed) or 1080 × 1920 (story) and exported as PNG.
 * A background photo is read on this device only and never uploaded.
 */
const ActivityPoster = (() => {
    const MAX_STATS = 4;
    const STICKER_SIZE = 230;
    const FOOTER_H = 120;
    const PREFS_KEY = 'mr_activity_poster_prefs';

    const FILTERS = {
        none: { label: 'None' },
        mono: { label: 'Mono' },
        warm: { label: 'Warm' },
        cool: { label: 'Cool' },
        contrast: { label: 'High contrast' },
        fade: { label: 'Fade' },
    };
    const LAYOUTS = { stacked: 'Stacked', corner: 'Corner card', big: 'Big number' };

    // Original MYR sticker artwork, 240 × 240. Keys match fitness/stickers.py.
    const STICKER_ART = {
        first_rep: `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 240"><circle cx="120" cy="120" r="112" fill="#ba8238" stroke="#fff" stroke-width="8"/><g fill="#fff"><rect x="58" y="96" width="20" height="48" rx="5"/><rect x="40" y="106" width="16" height="28" rx="4"/><rect x="162" y="96" width="20" height="48" rx="5"/><rect x="184" y="106" width="16" height="28" rx="4"/><rect x="76" y="113" width="88" height="14" rx="4"/></g><text x="120" y="186" text-anchor="middle" font-family="Arial Black, Arial, sans-serif" font-weight="900" font-size="26" fill="#fff">FIRST REP</text><text x="120" y="74" text-anchor="middle" font-family="Arial, sans-serif" font-weight="700" font-size="18" fill="#fff" opacity="0.85">MYR</text></svg>`,
        week_one: `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 240"><circle cx="120" cy="120" r="112" fill="#1f1a14" stroke="#f59e0b" stroke-width="8"/><path d="M120 40c10 30 46 44 46 90a46 46 0 0 1-92 0c0-22 12-34 22-44 2 16 10 24 18 26-6-26 0-50 6-72z" fill="#f97316"/><path d="M120 104c6 14 22 22 22 40a22 22 0 0 1-44 0c0-12 8-20 12-24 2 8 6 12 10 12-2-12-2-20 0-28z" fill="#fde047"/><text x="120" y="210" text-anchor="middle" font-family="Arial Black, Arial, sans-serif" font-weight="900" font-size="26" fill="#fde047">WEEK ONE</text></svg>`,
        band_upgrade: `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 240"><rect x="10" y="10" width="220" height="220" rx="44" fill="#16a34a" stroke="#fff" stroke-width="8"/><path d="M120 44l46 50h-28v44h-36V94H74z" fill="#fff"/><rect x="48" y="150" width="144" height="26" rx="13" fill="none" stroke="#fde047" stroke-width="10"/><text x="120" y="212" text-anchor="middle" font-family="Arial Black, Arial, sans-serif" font-weight="900" font-size="24" fill="#fff">BAND UP</text></svg>`,
        deep_work: `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 240"><circle cx="120" cy="120" r="112" fill="#312e81" stroke="#c4b5fd" stroke-width="8"/><circle cx="120" cy="104" r="62" fill="none" stroke="#c4b5fd" stroke-width="10"/><circle cx="120" cy="104" r="36" fill="none" stroke="#a78bfa" stroke-width="10"/><circle cx="120" cy="104" r="12" fill="#fde047"/><text x="120" y="204" text-anchor="middle" font-family="Arial Black, Arial, sans-serif" font-weight="900" font-size="25" fill="#fff">DEEP WORK</text></svg>`,
        early_bird: `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 240"><circle cx="120" cy="120" r="112" fill="#fef3c7" stroke="#f59e0b" stroke-width="8"/><g stroke="#f59e0b" stroke-width="10" stroke-linecap="round"><line x1="120" y1="40" x2="120" y2="62"/><line x1="64" y1="64" x2="80" y2="80"/><line x1="176" y1="64" x2="160" y2="80"/><line x1="40" y1="124" x2="62" y2="124"/><line x1="178" y1="124" x2="200" y2="124"/></g><path d="M68 140a52 52 0 0 1 104 0z" fill="#f97316"/><rect x="40" y="140" width="160" height="10" rx="5" fill="#92400e"/><text x="120" y="196" text-anchor="middle" font-family="Arial Black, Arial, sans-serif" font-weight="900" font-size="24" fill="#92400e">EARLY BIRD</text></svg>`,
        phase_cleared: `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 240"><path d="M120 12l92 34v62c0 60-40 100-92 120C68 208 28 168 28 108V46z" fill="#0f172a" stroke="#38bdf8" stroke-width="8"/><path d="M78 112l28 28 58-58" fill="none" stroke="#38bdf8" stroke-width="18" stroke-linecap="round" stroke-linejoin="round"/><text x="120" y="180" text-anchor="middle" font-family="Arial Black, Arial, sans-serif" font-weight="900" font-size="20" fill="#fff">PHASE</text><text x="120" y="204" text-anchor="middle" font-family="Arial Black, Arial, sans-serif" font-weight="900" font-size="20" fill="#fff">CLEARED</text></svg>`,
    };

    const S = () => SharePoster.internal;
    const loadPrefs = () => { try { return JSON.parse(localStorage.getItem(PREFS_KEY)) || {}; } catch (e) { return {}; } };
    const savePrefs = (p) => { try { localStorage.setItem(PREFS_KEY, JSON.stringify(p)); } catch (e) { /* unavailable */ } };
    const logoUrl = (theme) => (location.protocol === 'chrome-extension:' ? 'images/logo_128.png' : (window.ThemeLogo ? `/static/images/logo/${SharePoster.themes[theme] ? theme : 'ink'}.png` : '/static/images/logo.png'));

    const images = {};
    function img(src) {
        if (!images[src]) {
            images[src] = new Promise((resolve) => {
                const i = new Image();
                i.onload = () => resolve(i);
                i.onerror = () => resolve(null);
                i.src = src;
            });
        }
        return images[src];
    }
    const stickerImg = (key) => img('data:image/svg+xml;charset=utf-8,' + encodeURIComponent(STICKER_ART[key] || ''));

    // ───────────── filters (pixel ops, so they work where ctx.filter doesn't) ─────────────
    function applyFilter(ctx, W, H, name) {
        if (!name || name === 'none') return;
        const data = ctx.getImageData(0, 0, W, H);
        const p = data.data;
        const clamp = (v) => (v < 0 ? 0 : v > 255 ? 255 : v);
        for (let i = 0; i < p.length; i += 4) {
            let r = p[i], g = p[i + 1], b = p[i + 2];
            const l = 0.299 * r + 0.587 * g + 0.114 * b;
            switch (name) {
                case 'mono': r = g = b = l; break;
                case 'warm': r = r * 1.08 + 12; g = g * 1.02 + 4; b = b * 0.86; break;
                case 'cool': r = r * 0.88; g = g * 0.98 + 4; b = b * 1.1 + 14; break;
                case 'contrast': r = (r - 128) * 1.4 + 128; g = (g - 128) * 1.4 + 128; b = (b - 128) * 1.4 + 128; break;
                case 'fade': r = (r * 0.7 + l * 0.3) * 0.82 + 38; g = (g * 0.7 + l * 0.3) * 0.82 + 38; b = (b * 0.7 + l * 0.3) * 0.82 + 42; break;
            }
            p[i] = clamp(r); p[i + 1] = clamp(g); p[i + 2] = clamp(b);
        }
        ctx.putImageData(data, 0, 0);
    }

    // ───────────── layers ─────────────
    const baseCache = { key: null, canvas: null };

    function baseLayer(state, T, W, H) {
        const key = [state.theme, state.fmt, state.filter, state.photoId || 0].join('|');
        if (baseCache.key === key) return baseCache.canvas;
        const c = document.createElement('canvas');
        c.width = W; c.height = H;
        const ctx = c.getContext('2d');
        if (state.photo) {
            const ph = state.photo;
            const scale = Math.max(W / ph.width, H / ph.height);
            const w = ph.width * scale, h = ph.height * scale;
            ctx.drawImage(ph, (W - w) / 2, (H - h) / 2, w, h);
        } else {
            S().drawBackground(ctx, T, W, H);
        }
        applyFilter(ctx, W, H, state.filter);
        if (state.photo) {
            // Scrims keep text readable on any photo
            const top = ctx.createLinearGradient(0, 0, 0, H * 0.3);
            top.addColorStop(0, 'rgba(0,0,0,0.5)'); top.addColorStop(1, 'rgba(0,0,0,0)');
            ctx.fillStyle = top; ctx.fillRect(0, 0, W, H * 0.3);
            const bot = ctx.createLinearGradient(0, H * 0.45, 0, H);
            bot.addColorStop(0, 'rgba(0,0,0,0)'); bot.addColorStop(1, 'rgba(0,0,0,0.78)');
            ctx.fillStyle = bot; ctx.fillRect(0, H * 0.45, W, H * 0.55);
        } else {
            S().drawFrame(ctx, T, W, H);
        }
        baseCache.key = key; baseCache.canvas = c;
        return c;
    }

    function palette(state, T) {
        return state.photo
            ? { text: '#ffffff', sub: 'rgba(255,255,255,0.82)', accent: T.accent, accent2: T.accent2, onAccent: T.onAccent,
                tile: 'rgba(0,0,0,0.38)', tileLine: 'rgba(255,255,255,0.35)', shadow: true }
            : { text: T.text, sub: T.sub, accent: T.accent, accent2: T.label || T.accent2, onAccent: T.onAccent,
                tile: S().rgba(T.accent, 0.12), tileLine: S().rgba(T.accent, 0.5), shadow: false };
    }

    function chosenStats(spec, state) {
        return state.stats.map(k => spec.stats.find(s => s.key === k)).filter(Boolean);
    }

    function statTiles(ctx, P, fam, hw, stats, cx, top, maxW) {
        if (!stats.length) return top;
        const cols = stats.length === 1 ? 1 : 2;
        const gap = 22, tw = Math.min(420, (maxW - gap * (cols - 1)) / cols), th = 170;
        const rows = Math.ceil(stats.length / cols);
        stats.forEach((s, i) => {
            const r = Math.floor(i / cols), c = i % cols;
            const inRow = Math.min(cols, stats.length - r * cols);
            const rowW = inRow * tw + (inRow - 1) * gap;
            const x = cx - rowW / 2 + c * (tw + gap), y = top + r * (th + gap);
            ctx.fillStyle = P.tile; S().rr(ctx, x, y, tw, th, 26); ctx.fill();
            ctx.strokeStyle = P.tileLine; ctx.lineWidth = 2; ctx.stroke();
            ctx.textAlign = 'center';
            const v = S().fitBlock(ctx, String(s.value), fam, hw, tw - 40, 90, 84, 36, 1, 1);
            ctx.fillStyle = P.text; ctx.font = `${hw} ${v.f}px ${fam}`;
            ctx.fillText(v.lines[0], x + tw / 2, y + 96);
            ctx.fillStyle = P.sub; ctx.font = `600 28px ${fam}`;
            ctx.fillText(S().ellipsize(ctx, s.label.toUpperCase(), tw - 30), x + tw / 2, y + 142);
        });
        return top + rows * th + (rows - 1) * gap;
    }

    async function draw(canvas, spec, state) {
        const T = SharePoster.themes[state.theme] || SharePoster.themes.ink;
        const F = S().FORMATS[state.fmt] || S().FORMATS.post;
        const W = F.w, H = F.h, cx = W / 2;
        const icon = S().resolveIcon(spec.icon);
        await S().loadFonts(T.font, icon);
        const logo = await img(logoUrl(state.theme));
        const placed = await Promise.all(state.stickers.map(async s => ({ ...s, im: await stickerImg(s.key) })));

        canvas.width = W; canvas.height = H;
        const ctx = canvas.getContext('2d');
        ctx.drawImage(baseLayer(state, T, W, H), 0, 0);
        const P = palette(state, T);
        const fam = `"${T.font}", "Montserrat", system-ui, sans-serif`;
        const hw = T.hw;
        const spaced = (px) => { if ('letterSpacing' in ctx) ctx.letterSpacing = px + 'px'; };
        if (P.shadow) { ctx.shadowColor = 'rgba(0,0,0,0.45)'; ctx.shadowBlur = 12; }
        const stats = chosenStats(spec, state);
        const bottom = H - FOOTER_H - 40;
        const when = spec.dateLabel || new Date().toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
        ctx.textBaseline = 'alphabetic';

        if (state.layout === 'corner') {
            ctx.textAlign = 'left';
            ctx.fillStyle = P.accent; ctx.font = `700 30px ${fam}`; spaced(6);
            ctx.fillText(S().BRAND.toUpperCase(), 70, 110); spaced(0);
            // Card in the bottom-left corner
            const cw = Math.min(W - 120, 700), pad = 40;
            ctx.font = `${hw} 72px ${fam}`;
            const title = S().fitBlock(ctx, spec.title || '', fam, hw, cw - pad * 2, 170, 76, 44, 2, 1.1);
            const rowH = 64;
            const ch = pad + 44 + title.lines.length * title.f * 1.1 + 24 + stats.length * rowH + 40 + pad;
            const x = 60, y = bottom - ch;
            ctx.save(); ctx.shadowColor = 'transparent';
            ctx.fillStyle = state.photo ? 'rgba(0,0,0,0.55)' : S().rgba(T.bg[1], 0.85);
            S().rr(ctx, x, y, cw, ch, 32); ctx.fill();
            ctx.fillStyle = P.accent; ctx.fillRect(x, y + 34, 10, 60);
            ctx.restore();
            let ty = y + pad + 30;
            ctx.fillStyle = P.accent2; ctx.font = `700 30px ${fam}`; spaced(6);
            ctx.fillText(String(spec.label || '').toUpperCase(), x + pad, ty); spaced(0);
            ctx.fillStyle = P.text; ctx.font = `${hw} ${title.f}px ${fam}`;
            title.lines.forEach(l => { ty += title.f * 1.1; ctx.fillText(l, x + pad, ty); });
            ty += 24;
            stats.forEach(s => {
                ty += rowH;
                ctx.fillStyle = P.text; ctx.font = `${hw} 48px ${fam}`;
                ctx.fillText(String(s.value), x + pad, ty);
                const vw = ctx.measureText(String(s.value)).width;
                ctx.fillStyle = P.sub; ctx.font = `600 28px ${fam}`;
                ctx.fillText(s.label, x + pad + vw + 18, ty);
            });
            ctx.fillStyle = P.sub; ctx.font = `500 26px ${fam}`;
            ctx.fillText(when, x + pad, ty + 50);
        } else if (state.layout === 'big') {
            const big = stats[0] || spec.stats.find(s => s.key === spec.big) || spec.stats[0];
            const rest = stats.slice(1);
            ctx.textAlign = 'center';
            ctx.fillStyle = P.accent; ctx.font = `700 30px ${fam}`; spaced(7);
            ctx.fillText(S().BRAND.toUpperCase(), cx, 120);
            ctx.fillStyle = P.accent2; ctx.font = `700 34px ${fam}`; spaced(8);
            ctx.fillText(String(spec.label || '').toUpperCase(), cx, 190); spaced(0);
            const t = S().fitBlock(ctx, spec.title || '', fam, hw, 900, 150, 80, 44, 2, 1.1);
            ctx.fillStyle = P.text; ctx.font = `${hw} ${t.f}px ${fam}`;
            let ty = 200;
            t.lines.forEach(l => { ty += t.f * 1.1; ctx.fillText(l, cx, ty); });
            const mid = Math.max(ty + 60, (H - FOOTER_H) / 2 - 140);
            const bv = S().fitBlock(ctx, String(big ? big.value : ''), fam, hw, 960, 340, 340, 120, 1, 1);
            ctx.fillStyle = P.text; ctx.font = `${hw} ${bv.f}px ${fam}`;
            ctx.fillText(bv.lines[0], cx, mid + bv.f * 0.85);
            ctx.fillStyle = P.accent; ctx.font = `700 42px ${fam}`; spaced(6);
            ctx.fillText(big ? big.label.toUpperCase() : '', cx, mid + bv.f * 0.85 + 70); spaced(0);
            let chipsTop = mid + bv.f * 0.85 + 120;
            if (rest.length) {
                ctx.font = `600 30px ${fam}`;
                const texts = rest.map(s => `${s.value} ${s.label}`);
                const widths = texts.map(x => ctx.measureText(x).width + 56);
                const total = widths.reduce((a, b) => a + b, 0) + 16 * (texts.length - 1);
                let x = cx - Math.min(total, W - 80) / 2;
                texts.forEach((txt, i) => {
                    ctx.fillStyle = P.tile; S().rr(ctx, x, chipsTop, widths[i], 64, 32); ctx.fill();
                    ctx.strokeStyle = P.tileLine; ctx.lineWidth = 2; ctx.stroke();
                    ctx.fillStyle = P.text; ctx.textBaseline = 'middle'; ctx.fillText(txt, x + widths[i] / 2, chipsTop + 33);
                    ctx.textBaseline = 'alphabetic';
                    x += widths[i] + 16;
                });
                chipsTop += 64;
            }
            ctx.fillStyle = P.sub; ctx.font = `500 28px ${fam}`;
            ctx.fillText(when, cx, Math.min(bottom, chipsTop + 70));
        } else {
            // stacked
            ctx.textAlign = 'center';
            const oy = (H - 1350) / 2;
            ctx.fillStyle = P.accent; ctx.font = `700 30px ${fam}`; spaced(7);
            ctx.fillText(S().BRAND.toUpperCase(), cx, oy + 110); spaced(0);
            ctx.save(); ctx.shadowColor = 'transparent';
            S().drawBadge(ctx, T, cx, oy + 255, 92, icon, 88);
            ctx.restore();
            ctx.fillStyle = P.accent2; ctx.font = `700 32px ${fam}`; spaced(8);
            ctx.fillText(String(spec.label || '').toUpperCase(), cx, oy + 420); spaced(0);
            const t = S().fitBlock(ctx, spec.title || '', fam, hw, 900, 190, 110, 48, 2, 1.1);
            ctx.fillStyle = P.text; ctx.font = `${hw} ${t.f}px ${fam}`;
            let ty = oy + 430;
            t.lines.forEach(l => { ty += t.f * 1.1; ctx.fillText(l, cx, ty - t.f * 0.15); });
            const end = statTiles(ctx, P, fam, hw, stats, cx, ty + 40, 900);
            ctx.textAlign = 'center';
            ctx.fillStyle = P.sub; ctx.font = `500 28px ${fam}`;
            ctx.fillText(when, cx, Math.min(bottom, end + 70));
        }
        ctx.shadowColor = 'transparent'; ctx.shadowBlur = 0;

        // Stickers (draggable)
        placed.forEach(s => { if (s.im) ctx.drawImage(s.im, s.x - STICKER_SIZE / 2, s.y - STICKER_SIZE / 2, STICKER_SIZE, STICKER_SIZE); });

        // Fixed footer: MYR logo + site, always drawn
        const fy = H - FOOTER_H;
        ctx.fillStyle = state.photo ? 'rgba(0,0,0,0.6)' : S().rgba(T.bg[1], 0.92);
        ctx.fillRect(0, fy, W, FOOTER_H);
        ctx.fillStyle = P.accent; ctx.fillRect(0, fy, W, 4);
        ctx.font = `${hw} 40px ${fam}`;
        const siteW = ctx.measureText(S().SITE).width;
        const lw = logo ? 64 : 0, gap = logo ? 18 : 0;
        const sx = cx - (lw + gap + siteW) / 2;
        if (logo) ctx.drawImage(logo, sx, fy + (FOOTER_H - 64) / 2 + 2, 64, 64);
        ctx.textAlign = 'left'; ctx.textBaseline = 'middle';
        ctx.fillStyle = state.photo ? '#ffffff' : T.text;
        ctx.fillText(S().SITE, sx + lw + gap, fy + FOOTER_H / 2 + 2);
        ctx.textBaseline = 'alphabetic';
    }

    // ───────────── stickers from the server ─────────────
    let stickerList = null;
    async function loadStickers() {
        if (stickerList) return stickerList;
        try {
            const res = await apiClient.get('board/api/fitness/stickers/', { silent: true });
            stickerList = res.status === 'success' ? res.data : [];
        } catch (e) { stickerList = []; }
        return stickerList;
    }

    // ───────────── sheet ─────────────
    function open(spec) {
        const I = S();
        if (I.isOpen()) return;
        I.setOpen(true);
        const el = I.el;
        const prefs = loadPrefs();
        if (prefs.theme === 'gym') prefs.theme = 'forge';
        const current = (typeof Theme !== 'undefined' && Theme.current) ? Theme.current() : 'ink';
        const statKeys = spec.stats.map(s => s.key);
        const state = {
            theme: SharePoster.themes[prefs.theme] ? prefs.theme : (SharePoster.themes[current] ? current : 'ink'),
            fmt: I.FORMATS[prefs.fmt] ? prefs.fmt : 'story',
            filter: FILTERS[prefs.filter] ? prefs.filter : 'none',
            layout: LAYOUTS[prefs.layout] ? prefs.layout : 'stacked',
            stats: (spec.defaults || statKeys).filter(k => statKeys.includes(k)).slice(0, MAX_STATS),
            photo: null, photoId: 0, stickers: [],
        };

        const overlay = el('div', 'sp-overlay');
        overlay.setAttribute('role', 'dialog'); overlay.setAttribute('aria-modal', 'true');
        overlay.setAttribute('aria-label', 'Make a poster');
        const sheet = el('div', 'sp-sheet ap-sheet');
        const close = el('button', 'sp-close', '×'); close.type = 'button'; close.setAttribute('aria-label', 'Close');
        const preview = el('div', 'sp-preview');
        const canvas = el('canvas', 'sp-canvas ap-canvas');
        const loading = el('div', 'sp-loading', 'Making your poster…');
        preview.append(canvas, loading);
        const hint = el('div', 'ap-hint', 'Drag stickers to move them. Double-click one to remove it.');

        const controls = el('div', 'sp-controls');
        controls.append(el('div', 'sp-heading', spec.kind === 'focus' ? 'Share your focus session' : 'Share your workout'));

        // Background: theme swatches + your photo
        const bgRow = el('div', 'sp-row sp-themes');
        const themeBtns = {};
        Object.entries(SharePoster.themes).forEach(([key, T]) => {
            const b = el('button', 'sp-theme'); b.type = 'button'; b.title = T.name; b.setAttribute('aria-label', T.name + ' background');
            b.style.background = `linear-gradient(135deg, ${T.bg[0]} 0 55%, ${T.accent} 55% 100%)`;
            b.addEventListener('click', () => { state.theme = key; state.photo = null; sync(); });
            themeBtns[key] = b; bgRow.append(b);
        });
        const photoBtn = el('button', 'btn btn-paper btn-sm ap-photo'); photoBtn.type = 'button';
        photoBtn.innerHTML = '<i class="fas fa-camera"></i> Your photo';
        const file = el('input'); file.type = 'file'; file.accept = 'image/*'; file.hidden = true;
        photoBtn.addEventListener('click', () => file.click());
        file.addEventListener('change', () => {
            const f = file.files && file.files[0];
            if (!f) return;
            const url = URL.createObjectURL(f);         // stays on this device
            const im = new Image();
            im.onload = () => { state.photo = im; state.photoId++; sync(); };
            im.onerror = () => say('That image could not be opened.');
            im.src = url;
        });
        bgRow.append(photoBtn, file);

        const seg = (label, options, key) => {
            const wrap = el('div', 'ap-field');
            wrap.append(el('div', 'ap-label', label));
            const g = el('div', 'sp-seg ap-seg');
            const btns = {};
            Object.entries(options).forEach(([k, v]) => {
                const b = el('button', '', typeof v === 'string' ? v : v.label); b.type = 'button';
                b.addEventListener('click', () => { state[key] = k; sync(); });
                btns[k] = b; g.append(b);
            });
            wrap.append(g);
            return { wrap, btns };
        };
        const fmtSeg = seg('Format', Object.fromEntries(Object.entries(I.FORMATS).map(([k, F]) => [k, F.label])), 'fmt');
        const layoutSeg = seg('Layout', LAYOUTS, 'layout');
        const filterSeg = seg('Filter', FILTERS, 'filter');

        // Stats: pick up to 4
        const statWrap = el('div', 'ap-field');
        statWrap.append(el('div', 'ap-label', `Stats (up to ${MAX_STATS})`));
        const statRow = el('div', 'ap-chips');
        const statBoxes = {};
        spec.stats.forEach(s => {
            const lab = el('label', 'ap-chip');
            const box = el('input'); box.type = 'checkbox';
            box.addEventListener('change', () => {
                if (box.checked && state.stats.length >= MAX_STATS) { box.checked = false; return say(`Pick up to ${MAX_STATS} stats.`); }
                state.stats = box.checked ? [...state.stats, s.key] : state.stats.filter(k => k !== s.key);
                sync();
            });
            lab.append(box, document.createTextNode(` ${s.label}`));
            statBoxes[s.key] = box; statRow.append(lab);
        });
        statWrap.append(statRow);

        // Stickers
        const stickWrap = el('div', 'ap-field');
        stickWrap.append(el('div', 'ap-label', 'Stickers'));
        const stickRow = el('div', 'ap-stickers');
        stickWrap.append(stickRow);
        loadStickers().then(list => {
            if (!list.length) { stickRow.append(el('span', 'ap-muted', 'Finish workouts to unlock stickers.')); return; }
            list.forEach(st => {
                const b = el('button', 'ap-sticker' + (st.unlocked ? '' : ' locked')); b.type = 'button';
                b.title = st.unlocked ? `Add “${st.name}”` : `${st.name}: ${st.how}`;
                b.setAttribute('aria-label', b.title);
                const pic = el('img'); pic.alt = ''; pic.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(STICKER_ART[st.key] || '');
                b.append(pic);
                if (!st.unlocked) { const lock = el('i', 'fas fa-lock'); b.append(lock); }
                b.addEventListener('click', () => {
                    if (!st.unlocked) return say(`Locked. ${st.how}.`);
                    const F = I.FORMATS[state.fmt];
                    state.stickers.push({ key: st.key, x: F.w - 190 - (state.stickers.length % 3) * 60, y: 300 + (state.stickers.length % 3) * 80 });
                    sync();
                });
                stickRow.append(b);
            });
        });

        const actions = el('div', 'sp-row sp-actions');
        const btnShare = el('button', 'btn btn-paper btn-primary sp-btn', 'Share'); btnShare.type = 'button';
        const btnDown = el('button', 'btn btn-paper sp-btn', 'Download'); btnDown.type = 'button';
        const btnCopy = el('button', 'btn btn-paper sp-btn', 'Copy image'); btnCopy.type = 'button';
        if (!navigator.share) btnShare.style.display = 'none';
        actions.append(btnShare, btnDown, btnCopy);
        const note = el('div', 'sp-note', 'Your photo never leaves this device.');
        const toast = el('div', 'sp-toast'); toast.setAttribute('role', 'status');

        controls.append(bgRow, fmtSeg.wrap, layoutSeg.wrap, filterSeg.wrap, statWrap, stickWrap, actions, note, toast);
        const left = el('div', 'ap-left'); left.append(preview, hint);
        sheet.append(close, left, controls);
        overlay.append(sheet);
        document.body.append(overlay);
        document.body.classList.add('sp-lock');

        let token = 0, toastTimer = null, raf = 0;
        function say(msg) {
            toast.textContent = msg; toast.classList.add('on');
            clearTimeout(toastTimer); toastTimer = setTimeout(() => toast.classList.remove('on'), 3200);
        }
        const fileName = () => `makeyourreps-${spec.kind || 'workout'}-${state.layout}-${state.fmt}.png`;
        const blobOf = () => new Promise(res => canvas.toBlob(res, 'image/png'));

        async function render() {
            const my = ++token;
            try { await draw(canvas, spec, state); } catch (e) { say('Could not draw the poster.'); }
            if (my === token) loading.style.display = 'none';
        }
        function sync() {
            Object.entries(themeBtns).forEach(([k, b]) => { const on = !state.photo && k === state.theme; b.classList.toggle('on', on); b.setAttribute('aria-pressed', on); });
            photoBtn.classList.toggle('active', !!state.photo);
            Object.entries(fmtSeg.btns).forEach(([k, b]) => b.classList.toggle('on', k === state.fmt));
            Object.entries(layoutSeg.btns).forEach(([k, b]) => b.classList.toggle('on', k === state.layout));
            Object.entries(filterSeg.btns).forEach(([k, b]) => b.classList.toggle('on', k === state.filter));
            Object.entries(statBoxes).forEach(([k, box]) => { box.checked = state.stats.includes(k); });
            canvas.classList.toggle('story', state.fmt === 'story');
            hint.style.display = state.stickers.length ? '' : 'none';
            savePrefs({ theme: state.theme, fmt: state.fmt, filter: state.filter, layout: state.layout });
            loading.style.display = 'flex';
            render();
        }

        // Dragging stickers on the canvas
        const toCanvas = (e) => {
            const r = canvas.getBoundingClientRect();
            return { x: (e.clientX - r.left) * canvas.width / r.width, y: (e.clientY - r.top) * canvas.height / r.height };
        };
        const hit = (pt) => {
            for (let i = state.stickers.length - 1; i >= 0; i--) {
                const s = state.stickers[i];
                if (Math.abs(pt.x - s.x) <= STICKER_SIZE / 2 && Math.abs(pt.y - s.y) <= STICKER_SIZE / 2) return i;
            }
            return -1;
        };
        let drag = null;
        canvas.addEventListener('pointerdown', (e) => {
            const pt = toCanvas(e), i = hit(pt);
            if (i < 0) return;
            const s = state.stickers.splice(i, 1)[0];
            state.stickers.push(s);                    // bring to front
            drag = { s, dx: pt.x - s.x, dy: pt.y - s.y };
            canvas.setPointerCapture(e.pointerId);
            e.preventDefault();
        });
        canvas.addEventListener('pointermove', (e) => {
            if (!drag) { canvas.style.cursor = hit(toCanvas(e)) >= 0 ? 'grab' : ''; return; }
            const pt = toCanvas(e);
            drag.s.x = Math.max(0, Math.min(canvas.width, pt.x - drag.dx));
            drag.s.y = Math.max(0, Math.min(canvas.height - FOOTER_H, pt.y - drag.dy));
            if (!raf) raf = requestAnimationFrame(() => { raf = 0; render(); });
        });
        const endDrag = () => { drag = null; };
        canvas.addEventListener('pointerup', endDrag);
        canvas.addEventListener('pointercancel', endDrag);
        canvas.addEventListener('dblclick', (e) => {
            const i = hit(toCanvas(e));
            if (i >= 0) { state.stickers.splice(i, 1); sync(); }
        });

        btnDown.addEventListener('click', async () => {
            const blob = await blobOf();
            const a = document.createElement('a');
            a.href = URL.createObjectURL(blob); a.download = fileName();
            document.body.append(a); a.click(); a.remove();
            setTimeout(() => URL.revokeObjectURL(a.href), 4000);
            say('Poster saved.');
        });
        btnCopy.addEventListener('click', async () => {
            try {
                const blob = await blobOf();
                await navigator.clipboard.write([new ClipboardItem({ 'image/png': blob })]);
                say('Poster copied. Paste it into your post.');
            } catch (e) { say('Copy isn’t supported here. Use Download instead.'); }
        });
        btnShare.addEventListener('click', async () => {
            const blob = await blobOf();
            const f = new File([blob], fileName(), { type: 'image/png' });
            const url = SharePoster.buildUrl({ kind: spec.kind }, state.theme);
            const data = { files: [f], title: I.BRAND, text: `${spec.shareText || spec.title} ${url}` };
            try {
                if (navigator.canShare && navigator.canShare(data)) await navigator.share(data);
                else { btnDown.click(); await navigator.share({ title: I.BRAND, text: spec.shareText || spec.title, url }); }
            } catch (e) { if (e && e.name !== 'AbortError') say('Sharing didn’t work. Use Download or Copy instead.'); }
        });

        function onKey(e) { if (e.key === 'Escape') shut(); }
        function shut() {
            token++;
            document.removeEventListener('keydown', onKey);
            overlay.remove();
            document.body.classList.remove('sp-lock');
            baseCache.key = null; baseCache.canvas = null;
            I.setOpen(false);
        }
        close.addEventListener('click', shut);
        overlay.addEventListener('mousedown', (e) => { if (e.target === overlay) shut(); });
        document.addEventListener('keydown', onKey);
        sync();
        close.focus();
    }

    // ───────────── specs from the player's end screens ─────────────
    function fmtTime(sec) {
        sec = Math.max(0, Math.round(sec || 0));
        const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
        return h ? `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}` : `${m}:${String(s).padStart(2, '0')}`;
    }
    function userStats() {
        const u = (typeof AppConfig !== 'undefined' && AppConfig.userDetail) || {};
        return { streak: u.current_streak || 0, level: u.level || 1 };
    }

    function workoutSpec(s) {
        const sm = s.summary || {}, u = userStats();
        const streak = sm.streak || u.streak;
        return {
            kind: 'workout', label: s.status === 'completed' ? 'Workout done' : 'Workout saved', icon: 'fas fa-dumbbell',
            title: s.name || 'Workout', big: 'duration',
            dateLabel: new Date(s.started_at || Date.now()).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' }),
            shareText: `Made my reps count: ${s.name || 'workout'} on Make Your Reps`,
            stats: [
                { key: 'duration', label: 'Time', value: fmtTime(sm.duration_seconds) },
                { key: 'reps', label: 'Total reps', value: String(sm.total_reps || 0) },
                { key: 'sets', label: 'Sets', value: `${sm.sets_done || 0}/${sm.sets_planned || 0}` },
                { key: 'kcal', label: 'kcal (est.)', value: `~${s.est_kcal || 0}` },
                { key: 'exercises', label: 'Exercises', value: String((sm.exercises || []).length) },
                { key: 'streak', label: 'Day streak', value: String(streak) },
                { key: 'level', label: 'Level', value: String((s.level && s.level.level) || u.level) },
                { key: 'xp', label: 'XP earned', value: `+${s.xp || 0}` },
            ],
            defaults: ['duration', 'reps', 'sets', 'kcal'],
        };
    }

    function focusSpec(s) {
        const u = userStats();
        return {
            kind: 'focus', label: 'Focus session', icon: 'fas fa-brain', title: s.title || 'Deep work', big: 'focus',
            shareText: `${s.focus_minutes} focused minutes on Make Your Reps`,
            stats: [
                { key: 'focus', label: 'Focused min', value: String(s.focus_minutes || 0) },
                { key: 'cycles', label: 'Cycles', value: String(s.completed_cycles || 0) },
                { key: 'streak', label: 'Day streak', value: String(u.streak) },
                { key: 'level', label: 'Level', value: String(u.level) },
            ],
            defaults: ['focus', 'cycles'],
        };
    }

    const stickerName = (key) => ({ first_rep: 'First rep', week_one: 'Week one', band_upgrade: 'Band upgrade',
        deep_work: 'Deep work', early_bird: 'Early bird', phase_cleared: 'Phase cleared' }[key] || key);

    return {
        open, workoutSpec, focusSpec, stickerName, art: STICKER_ART,
        openWorkout: (s) => { stickerList = null; open(workoutSpec(s)); },
        openFocus: (s) => { stickerList = null; open(focusSpec(s)); },
    };
})();
