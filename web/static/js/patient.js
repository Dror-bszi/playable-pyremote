// Patient dashboard panel: my movements, button per movement, start / end my session.
// Loaded only when a patient is signed in (dashboard.html). API: web/patient_api.py.
(function () {
    const $ = id => document.getElementById(id);
    const fmt = s => { s = Math.max(0, Math.round(s)); return String(Math.floor(s / 60)).padStart(2, '0') + ':' + String(s % 60).padStart(2, '0'); };
    let builtFor = null;   // movement list the cards were built for
    let mapping = {};      // movement -> button, last confirmed by the server

    function message(text, kind) {
        const el = $('my-session-message');
        el.textContent = text || '';
        el.className = 'message' + (text ? ' ' + (kind || 'success') : ' hidden');
    }

    // Build the movement cards once per movement list, so polling never resets a
    // button the patient is choosing.
    function build(me) {
        const ms = Object.keys(me.movements);
        builtFor = ms.join(',');
        if (!ms.length) {
            $('my-movements').textContent = 'Your therapist has not chosen your movements yet.';
            return;
        }
        $('my-movements').innerHTML = ms.map(m => {
            const opts = me.buttons.map(b => `<option value="${b}">${b}</option>`).join('');
            return `<div class="my-move" id="mm-${m}"><div class="name">${me.labels[m]}</div>` +
                   `<div class="count">–</div>` +
                   `<div>Button <select data-m="${m}">${opts}</select></div><div class="saved"></div></div>`;
        }).join('');
        document.querySelectorAll('#my-movements select').forEach(sel =>
            sel.onchange = () => choose(sel.dataset.m, sel.value));
    }

    // Pick a button; if another movement already uses it, the two swap.
    async function choose(m, button) {
        const next = Object.assign({}, mapping);
        const other = Object.keys(next).find(k => k !== m && next[k] === button);
        if (other) next[other] = mapping[m];
        next[m] = button;
        let ok = false;
        try {
            const r = await fetch('/api/patient/buttons', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                                           body: JSON.stringify({movements: next})});
            ok = r.ok;
            if (ok) mapping = (await r.json()).movements;
        } catch (e) {}
        Object.keys(mapping).forEach(k => {
            const card = $('mm-' + k);
            if (!card) return;
            card.querySelector('select').value = mapping[k];
            card.querySelector('.saved').textContent = (k === m || k === other) ? (ok ? 'Saved ✓' : 'Could not change, try again') : '';
        });
    }

    async function poll() {
        let me;
        try {
            const r = await fetch('/api/patient/me');
            if (!r.ok) return;
            me = await r.json();
        } catch (e) { return; }
        if (builtFor !== Object.keys(me.movements).join(',')) build(me);
        mapping = Object.assign({}, me.movements);
        const s = me.session;
        Object.keys(me.movements).forEach(m => {
            const card = $('mm-' + m);
            if (!card) return;
            card.querySelector('.count').textContent = s.active ? (s.counts[m] || 0) : '–';
            const sel = card.querySelector('select');
            if (document.activeElement !== sel) sel.value = me.movements[m];
        });
        const hasMoves = Object.keys(me.movements).length > 0;
        $('btn-my-start').classList.toggle('hidden', s.active);
        $('btn-my-start').disabled = !hasMoves || me.other_session_running;
        $('btn-my-end').classList.toggle('hidden', !s.active);
        if (s.active) {
            $('my-session-status').innerHTML = `Session running — time left <b>${fmt(s.remaining_seconds)}</b> · ` +
                `<b>${s.total}</b> movement${s.total === 1 ? '' : 's'}${s.paused ? ' · paused' : ''}`;
        } else if (me.other_session_running) {
            $('my-session-status').textContent = "Another patient's session is running on this device.";
        } else {
            $('my-session-status').textContent = '';
        }
    }

    $('btn-my-start').onclick = async () => {
        message('');
        const r = await fetch('/api/patient/session/start', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'});
        const d = await r.json().catch(() => ({}));
        if (!r.ok) message(d.error || 'Could not start the session.', 'error');
        else message('Session started. Good luck!');
        poll();
    };

    $('btn-my-end').onclick = async () => {
        if (!confirm('End the session now?')) return;
        const r = await fetch('/api/patient/session/end', {method: 'POST'});
        const d = await r.json().catch(() => ({}));
        if (r.ok && d.summary) {
            const parts = Object.keys(d.summary.movements).map(m => `${d.summary.labels[m]}: ${d.summary.movements[m].reps}`);
            message(`Well done! You did ${d.summary.total_reps} movements (${parts.join(', ')}). Saved for your therapist.`);
        } else if (!r.ok) {
            message(d.error || 'Could not end the session.', 'error');
        }
        poll();
    };

    poll();
    setInterval(poll, 1000);
})();
