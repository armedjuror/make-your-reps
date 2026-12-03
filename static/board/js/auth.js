/**
 * auth.js — email-code sign-in on the sign-in page.
 *
 * The same file ships in the web app (static/board/js/auth.js) and the
 * extension (js/auth.js). Keep the two copies identical.
 *
 *   AuthForm.init({
 *       base:   '' on the web, 'https://makeyourreps.com' in the extension,
 *       client: 'web' | 'extension',
 *       next:   where the web app goes after sign-in,
 *       focus:  true to put the cursor in the email box,
 *       onSignedIn(data): called with the verify response's data,
 *   });
 *   AuthForm.status(msg, type)   type: '' | 'waiting' | 'success' | 'error'
 */
const AuthForm = (function () {
    const $ = (id) => document.getElementById(id);
    const RESEND_AFTER = 30;   // seconds; the server refuses a new code sooner
    let opts = {};
    let email = '';
    let verifying = false;
    let resendTimer = null;

    function status(msg, type) {
        const el = $('status-msg');
        if (!el) return;
        el.className = 'auth-status' + (msg ? '' : ' hidden') + (type ? ' ' + type : '');
        $('status-text').textContent = msg || '';
        $('spinner').classList.toggle('active', type === 'waiting');
    }

    async function post(path, body) {
        let r;
        try {
            r = await fetch(opts.base + path, {
                method: 'POST',
                credentials: 'include',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(body),
            });
        } catch (e) {
            return { status: 'failed', error: "Couldn't reach Make Your Reps. Check your connection." };
        }
        try {
            return await r.json();
        } catch (e) {
            return { status: 'failed', error: 'Something went wrong (' + r.status + '). Try again.' };
        }
    }

    function showStep(step) {
        $('auth-step-start').hidden = step !== 'start';
        $('code-form').hidden = step !== 'code';
        const sub = $('auth-sub');
        if (sub) sub.textContent = step === 'code' ? 'Check your inbox' : sub.dataset.default;
    }

    function startResendTimer() {
        const btn = $('resend-btn');
        let left = RESEND_AFTER;
        clearInterval(resendTimer);
        const tick = () => {
            if (left <= 0) {
                clearInterval(resendTimer);
                btn.disabled = false;
                btn.textContent = 'Send a new code';
                return;
            }
            btn.disabled = true;
            btn.textContent = 'Send a new code in ' + left + 's';
            left -= 1;
        };
        tick();
        resendTimer = setInterval(tick, 1000);
    }

    async function sendCode(btn) {
        const label = btn.textContent;
        btn.disabled = true;
        btn.textContent = 'Sending…';
        status('');
        const res = await post('/auth/otp/request/', { email: email });
        btn.disabled = false;
        btn.textContent = label;
        if (res.status !== 'success') {
            status(res.error || 'Could not send the code.', 'error');
            return;
        }
        email = (res.data && res.data.email) || email;
        $('sent-to').textContent = email;
        showStep('code');
        startResendTimer();
        const code = $('code-input');
        code.value = '';
        code.focus();
    }

    async function verify() {
        if (verifying) return;
        const input = $('code-input');
        const code = input.value.replace(/\D/g, '');
        if (code.length !== 6) {
            status('Enter the 6-digit code from the email.', 'error');
            return;
        }
        verifying = true;
        const btn = $('code-btn');
        btn.disabled = true;
        btn.textContent = 'Checking…';
        status('');
        const res = await post('/auth/otp/verify/', {
            email: email, code: code, next: opts.next, client_type: opts.client,
        });
        if (res.status !== 'success') {
            verifying = false;
            btn.disabled = false;
            btn.textContent = 'Log in';
            status(res.error || 'Wrong code.', 'error');
            input.select();
            return;
        }
        status(res.data.created ? 'Account created! Loading your board…' : 'Signed in! Loading your board…', 'success');
        try {
            await opts.onSignedIn(res.data);
        } catch (e) {
            verifying = false;
            btn.disabled = false;
            btn.textContent = 'Log in';
            status(e.message || 'Could not finish signing in. Try again.', 'error');
        }
    }

    function init(options) {
        opts = Object.assign({ base: '', client: 'web', next: '/board/', focus: false, onSignedIn: () => {} }, options);
        const sub = $('auth-sub');
        if (sub) sub.dataset.default = sub.textContent;

        const emailInput = $('email-input');
        $('email-form').addEventListener('submit', (e) => {
            e.preventDefault();
            email = emailInput.value.trim();
            if (!email || !emailInput.checkValidity()) {
                status('Enter a valid email address.', 'error');
                emailInput.focus();
                return;
            }
            sendCode($('email-btn'));
        });

        $('code-form').addEventListener('submit', (e) => { e.preventDefault(); verify(); });

        // Typing or pasting all six digits signs in straight away
        $('code-input').addEventListener('input', (e) => {
            const digits = e.target.value.replace(/\D/g, '').slice(0, 6);
            if (digits !== e.target.value) e.target.value = digits;
            if (digits.length === 6) verify();
        });

        $('resend-btn').addEventListener('click', () => sendCode($('resend-btn')));

        $('change-email').addEventListener('click', () => {
            clearInterval(resendTimer);
            status('');
            showStep('start');
            emailInput.focus();
            emailInput.select();
        });

        if (opts.focus) emailInput.focus();
    }

    return { init: init, status: status };
})();

// Cursor glow in the theme's accent (re-reads the accent, so a theme change shows at once)
(function () {
    const glow = document.getElementById('auth-glow');
    if (!glow) return;
    if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    let mx = window.innerWidth / 2, my = window.innerHeight / 3;
    let cx = mx, cy = my, cx2 = mx, cy2 = my, rgb = '', n = 0;
    document.addEventListener('mousemove', (e) => { mx = e.clientX; my = e.clientY; }, { passive: true });
    (function frame() {
        if (n++ % 30 === 0) rgb = getComputedStyle(document.documentElement).getPropertyValue('--accent-rgb').trim() || '186, 130, 56';
        cx += (mx - cx) * 0.07;   cy += (my - cy) * 0.07;
        cx2 += (mx - cx2) * 0.025; cy2 += (my - cy2) * 0.025;
        glow.style.background =
            `radial-gradient(520px at ${cx}px ${cy}px, rgba(${rgb}, 0.11), transparent 70%),` +
            `radial-gradient(900px at ${cx2}px ${cy2}px, rgba(${rgb}, 0.055), transparent 70%)`;
        requestAnimationFrame(frame);
    })();
})();
