/**
 * misc.js — Misc pane: Friends management
 */

const MiscPane = {
    initFriends() {
        document.getElementById('send-friend-request-btn').addEventListener('click', () => this.sendRequest());
        document.getElementById('friend-request-email').addEventListener('keydown', (e) => {
            if (e.key === 'Enter') this.sendRequest();
        });
        document.getElementById('friends-list').addEventListener('click', (e) => {
            const btn = e.target.closest('[data-action="remove-friend"]');
            if (btn) this.removeFriend(+btn.dataset.id);
        });
        document.getElementById('friend-received-list').addEventListener('click', (e) => {
            const btn = e.target.closest('[data-action]');
            if (!btn) return;
            if (btn.dataset.action === 'accept-request') this.acceptRequest(+btn.dataset.id);
            else if (btn.dataset.action === 'decline-request') this.declineRequest(+btn.dataset.id);
        });
        document.getElementById('friend-sent-list').addEventListener('click', (e) => {
            const btn = e.target.closest('[data-action="withdraw-request"]');
            if (btn) this.withdrawRequest(+btn.dataset.id);
        });
        this.load();
    },

    load() {
        this.loadFriends();
        this.loadRequests();
    },

    async loadFriends() {
        const el = document.getElementById('friends-list');
        const res = await apiClient.get('board/api/friends/');
        if (res.status !== 'success') { el.innerHTML = '<li class="sq-none">Could not load friends.</li>'; return; }
        this.renderFriends(res.data);
    },

    renderFriends(friends) {
        const el = document.getElementById('friends-list');
        const e = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
        const count = document.getElementById('friends-count');
        if (count) count.textContent = friends.length || '';
        if (friends.length === 0) {
            el.innerHTML = '<li class="sq-none">No friends yet. Add someone by email.</li>';
            return;
        }
        el.innerHTML = friends.map(f => `
            <li>
                <span class="sq-ring">${e((f.friend_name || f.friend_username || '?')[0].toUpperCase())}</span>
                <span class="grow"><span class="title">${e(f.friend_name)}</span><small class="sub">${e(f.friend_email)}</small></span>
                <button class="sq-act" data-action="remove-friend" data-id="${f.id}" title="Remove friend" aria-label="Remove friend"><i class="fas fa-user-minus"></i></button>
            </li>`).join('');
    },

    async loadRequests() {
        const receivedEl = document.getElementById('friend-received-list');
        const sentEl = document.getElementById('friend-sent-list');
        const res = await apiClient.get('board/api/friends/requests/');
        if (res.status !== 'success') {
            receivedEl.innerHTML = '';
            sentEl.innerHTML = '';
            return;
        }
        this.renderReceived(res.data.received);
        this.renderSent(res.data.sent);
    },

    renderReceived(requests) {
        const el = document.getElementById('friend-received-list');
        const e = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
        const wrap = document.getElementById('friend-received-wrap');
        if (wrap) wrap.hidden = requests.length === 0;
        el.innerHTML = requests.map(r => `
            <li class="sq-request">
                <span class="sq-ring">${e((r.from_user_name || '?')[0].toUpperCase())}</span>
                <span class="grow"><span class="title">${e(r.from_user_name)}</span><small class="sub">wants to be friends</small></span>
                <button class="btn btn-paper btn-sm btn-primary" data-action="accept-request" data-id="${r.id}">Accept</button>
                <button class="sq-act" data-action="decline-request" data-id="${r.id}" title="Decline" aria-label="Decline"><i class="fas fa-xmark"></i></button>
            </li>`).join('');
    },

    renderSent(requests) {
        // Accepted requests already show under friends; list only the ones still waiting
        const el = document.getElementById('friend-sent-list');
        const e = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
        const pending = requests.filter(r => r.status !== 'accepted');
        const wrap = document.getElementById('friend-sent-wrap');
        if (wrap) wrap.hidden = pending.length === 0;
        const count = document.getElementById('friend-sent-count');
        if (count) count.textContent = pending.length || '';
        el.innerHTML = pending.map(r => `
            <li>
                <span class="grow"><span class="title">${e(r.to_user_name)}</span><small class="sub text-capitalize">${e(r.status)}</small></span>
                <button class="sq-act" data-action="withdraw-request" data-id="${r.id}" title="Withdraw request" aria-label="Withdraw request"><i class="fas fa-xmark"></i></button>
            </li>`).join('');
    },

    async sendRequest() {
        const input = document.getElementById('friend-request-email');
        const msgEl = document.getElementById('friend-request-msg');
        const email = input.value.trim();

        if (!email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
            msgEl.innerHTML = '<small class="text-danger">Enter a valid email.</small>';
            return;
        }

        const res = await apiClient.post('board/api/friends/send_request/', { email });
        if (res.status === 'success') {
            input.value = '';
            msgEl.innerHTML = `<small class="text-success"><i class="fas fa-check me-1"></i>${res.message}</small>`;
            this.loadRequests();
            this.loadFriends();
            setTimeout(() => { msgEl.innerHTML = ''; }, 4000);
        } else {
            msgEl.innerHTML = `<small class="text-danger">${res.error || 'Failed to send request.'}</small>`;
        }
    },

    async withdrawRequest(requestId) {
        const res = await apiClient.delete(`board/api/friend_requests/${requestId}/withdraw/`);
        if (res.status === 'success') {
            this.loadRequests();
        } else {
            showError(res.error || 'Failed to withdraw request.');
        }
    },

    async removeFriend(friendId) {
        const res = await apiClient.delete(`board/api/friends/${friendId}/`);
        if (res.status === 'success') {
            this.loadFriends();
        } else {
            showError(res.error || 'Failed to remove friend.');
        }
    },

    async acceptRequest(requestId) {
        const res = await apiClient.post(`board/api/friend_requests/${requestId}/accept/`);
        if (res.status === 'success') {
            this.load();
        } else {
            showError(res.error || 'Failed to accept request.');
        }
    },

    async declineRequest(requestId) {
        const res = await apiClient.post(`board/api/friend_requests/${requestId}/decline/`);
        if (res.status === 'success') {
            this.loadRequests();
        } else {
            showError(res.error || 'Failed to decline request.');
        }
    },
};

const Help = {
    async submitFeedback() {
        const type = document.getElementById('feedbackType').value;
        const subject = document.getElementById('feedbackSubject').value.trim();
        const message = document.getElementById('feedbackMessage').value.trim();
        const msgEl = document.getElementById('feedback-msg');

        if (!subject || !message) {
            msgEl.innerHTML = '<small class="text-danger">Subject and message are required.</small>';
            return;
        }

        const res = await apiClient.post('board/api/feedback/', { type, subject, message });
        if (res.status === 'success') {
            document.getElementById('feedbackSubject').value = '';
            document.getElementById('feedbackMessage').value = '';
            msgEl.innerHTML = '<small class="text-success"><i class="fas fa-check me-1"></i>Feedback sent! Thank you.</small>';
            setTimeout(() => { msgEl.innerHTML = ''; }, 4000);
        } else {
            msgEl.innerHTML = `<small class="text-danger">${res.error || 'Failed to send feedback.'}</small>`;
        }
    }
};
