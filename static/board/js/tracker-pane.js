/**
 * tracker-pane.js — The routine editor and the sleep entry dialog. Their pages are in
 * pages.js and trackers.js. Identical in the web app and the extension.
 */

let currentRoutineType = 'workday';
let currentHabitData = {};

// ── Routine Editor ──

const RoutineEditor = {
    /** One editor row; `entry` carries id, time, title, tier, fixed_time, duration_min when editing. */
    addRow(entry = {}) {
        const container = document.getElementById('routineEntries');
        const row = document.createElement('div');
        row.className = 'routine-entry-row d-flex gap-2 mb-2 align-items-center flex-wrap';
        if (entry.id) row.dataset.id = entry.id;
        const tier = entry.tier || 'flexible';
        row.innerHTML = `
            <input type="time" class="form-control routine-time" style="width:130px;" value="${esc((entry.time || '').substring(0, 5))}">
            <input type="text" class="form-control routine-title" style="flex:1;min-width:140px" placeholder="Activity name" value="${esc(entry.title || '')}">
            <select class="form-control routine-tier" style="width:120px;" title="Essential stays on every day. Anchor stays on Light days. Flexible only on Normal days.">
                <option value="essential" ${tier === 'essential' ? 'selected' : ''}>Essential</option>
                <option value="anchor" ${tier === 'anchor' ? 'selected' : ''}>Anchor</option>
                <option value="flexible" ${tier === 'flexible' ? 'selected' : ''}>Flexible</option>
            </select>
            <label class="small d-flex align-items-center gap-1 mb-0" title="Fixed blocks do not move when you run late"><input type="checkbox" class="routine-fixed" ${entry.fixed_time ? 'checked' : ''}> Fixed</label>
            <input type="number" min="1" max="720" class="form-control routine-duration" style="width:90px;" placeholder="min" title="Duration in minutes" value="${esc(entry.duration_min || '')}">
            <button type="button" class="btn btn-paper btn-danger btn-sm routine-remove"><i class="fas fa-times"></i></button>
        `;
        row.querySelector('.routine-remove').addEventListener('click', () => row.remove());
        container.appendChild(row);
    },

    save() {
        const rows = document.querySelectorAll('#routineEntries .routine-entry-row');
        const entries = [];
        rows.forEach(row => {
            const time = row.querySelector('.routine-time').value;
            const title = row.querySelector('.routine-title').value.trim();
            if (time && title) {
                const item = {
                    time, title,
                    tier: row.querySelector('.routine-tier').value,
                    fixed_time: row.querySelector('.routine-fixed').checked,
                    duration_min: row.querySelector('.routine-duration').value
                        ? Number(row.querySelector('.routine-duration').value) : null,
                };
                if (row.dataset.id) item.id = Number(row.dataset.id);
                entries.push(item);
            }
        });

        apiClient.post('board/api/routine_entries/bulk_create/', {
            routine_type: currentRoutineType,
            entries
        }).then(res => {
            if (res.status === 'success') {
                bootstrap.Modal.getInstance(document.getElementById('routineModal')).hide();
                RoutinePage.type = currentRoutineType;
                RoutinePage.load();
                // The timeline is built from the routine, so show the new blocks right away
                if (typeof Resilient !== 'undefined') Resilient._refresh();
                showSuccess(res.message || 'Routine saved!');
            } else {
                showError(res.error);
            }
        });
    }
};

function editRoutine() {
    // Load current entries into modal
    return apiClient.get(`board/api/routine_entries/?type=${currentRoutineType}`).then(res => {
        const container = document.getElementById('routineEntries');
        container.innerHTML = '';

        if (res.status === 'success' && res.data.length > 0) {
            res.data.forEach(entry => RoutineEditor.addRow(entry));
        } else {
            // Add a blank row
            RoutineEditor.addRow();
        }

        new bootstrap.Modal(document.getElementById('routineModal')).show();
    });
}

// ── Sleep ──

function openSleepModal() {
    document.getElementById('sleepDate').value = getDate(new Date());
    document.getElementById('sleepHours').value = '';
    new bootstrap.Modal(document.getElementById('sleepModal')).show();
}

function saveSleepEntry() {
    const dateStr = document.getElementById('sleepDate').value;
    const hours = parseFloat(document.getElementById('sleepHours').value);

    if (!dateStr || isNaN(hours) || hours < 0 || hours > 24) {
        showError('Please enter a valid date and hours (0-24)');
        return;
    }

    apiClient.put(`board/api/daily_data/${dateStr}/`, { sleep_hours: hours }).then(res => {
        if (res.status === 'success') {
            bootstrap.Modal.getInstance(document.getElementById('sleepModal')).hide();
            showSuccess('Sleep entry saved!');
            General.loadProductivityScore();
            if (typeof Resilient !== 'undefined') { Resilient.loadMetrics(); Resilient.refreshSoon(); }
        } else {
            showError(res.error || 'Failed to save sleep entry');
        }
    });
}