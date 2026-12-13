// Patient dashboard panel: my movements, button per movement, start / end my session.
// Loaded only when a patient is signed in (dashboard.html). API: web/patient_api.py.
(function () {
    const $ = id => document.getElementById(id);
    const fmt = s => { s = Math.max(0, Math.round(s)); return String(Math.floor(s / 60)).padStart(2, '0') + ':' + String(s % 60).padStart(2, '0'); };
    let builtFor = null;   // movement list the cards were built for
    let mapping = {};      // movement -> button, last confirmed by the server
    let lastMe = null;     // last /api/patient/me answer
    let lastStatus = null; // last /api/status answer (PS5, camera, controller)

    function step(id, ok, note, todo) {
        const li = $(id);
        if (!li) return;
        li.className = ok ? 'ok' : (todo ? 'todo' : '');
        if (note !== undefined) li.querySelector('.step-note').textContent = note;
    }

    // "Getting ready" steps + the reminder to start a session
    function showReady() {
        const st = lastStatus || {}, me = lastMe;
        step('step-ps5', !!st.ps5_connected, st.ps5_connected ? 'Connected' : 'Connect to the PS5 below', !st.ps5_connected);
        step('step-camera', !!st.camera_active, st.camera_active ? 'Working' : 'Not working – ask the staff');
        step('step-controller', !!st.controller_connected, st.controller_connected ? 'Connected' : 'optional');
        if (!me) return;
        const active = me.session && me.session.active;
        const hasMoves = Object.keys(me.movements).length > 0 &&
            (!me.enabled || Object.values(me.enabled).some(Boolean));
        step('step-session', active, active ? 'Running – your movements are counted' :
             (hasMoves ? 'Press “Start session” below' :
              (Object.keys(me.movements).length ? 'Turn on at least one movement below' : 'Your therapist has not chosen your movements yet')),
             !active && hasMoves);
        $('no-session-banner').classList.toggle('hidden',
            !(st.ps5_connected && !active && hasMoves && !me.other_session_running));
    }

    async function pollStatus() {
        try {
            const r = await fetch('/api/status');
            if (r.ok) { lastStatus = await r.json(); showReady(); }
        } catch (e) {}
    }

    async function loadHistory() {
        let d;
        try {
            const r = await fetch('/api/patient/sessions');
            if (!r.ok) return;
            d = await r.json();
        } catch (e) { return; }
        const el = $('my-history');
        if (!d.sessions.length) { el.textContent = 'No sessions yet. Your finished sessions will show up here.'; return; }
        const rows = d.sessions.map(s => {
            const when = new Date(s.started_at).toLocaleString([], {dateStyle: 'medium', timeStyle: 'short'});
            const parts = Object.keys(s.reps).map(m => `${m}: <b>${s.reps[m]}</b>`).join(' · ');
            return `<tr><td>${when}</td><td class="num">${fmt(s.active_seconds)}</td>` +
                   `<td class="num">${s.total_reps}</td><td>${parts}</td></tr>`;
        }).join('');
        el.innerHTML = `<table><thead><tr><th>When</th><th>Time</th><th>Movements</th><th>Per movement</th></tr></thead><tbody>${rows}</tbody></table>`;
    }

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
                   `<label class="mv-toggle"><input type="checkbox" data-on="${m}"> Use this movement</label>` +
                   `<div class="count">–</div>` +
                   `<div>Button <select data-m="${m}">${opts}</select></div><div class="saved"></div></div>`;
        }).join('');
        document.querySelectorAll('#my-movements select').forEach(sel =>
            sel.onchange = () => choose(sel.dataset.m, sel.value));
        document.querySelectorAll('#my-movements input[data-on]').forEach(box =>
            box.onchange = () => setOn(box.dataset.on, box.checked));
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

    // Turn one movement on/off (remembered; during a session it changes the game input now)
    async function setOn(m, on) {
        const card = $('mm-' + m);
        let ok = false;
        try {
            const r = await fetch('/api/patient/movement', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                                            body: JSON.stringify({movement: m, enabled: on})});
            ok = r.ok;
        } catch (e) {}
        if (card) card.querySelector('.saved').textContent = ok ? (on ? 'On ✓' : 'Off – this movement is not used') : 'Could not change, try again';
        poll();
    }

    // ── After a session: how hard was it / did it hurt (0-10). Skipped ones are not asked again.
    const answers = {effort: null, pain: null};
    let feedbackFor = null;
    document.querySelectorAll('.fb-scale').forEach(row => {
        row.innerHTML = Array.from({length: 11}, (_, i) => `<button type="button" data-v="${i}">${i}</button>`).join('');
        row.querySelectorAll('button').forEach(b => b.onclick = () => {
            answers[row.dataset.q] = Number(b.dataset.v);
            row.querySelectorAll('button').forEach(x => x.classList.toggle('on', x === b));
            $('fb-send').disabled = false;
        });
    });
    function showFeedback(due) {
        const skipped = sessionStorage.getItem('fb-skipped');
        const want = due && due.session_id !== skipped ? due.session_id : null;
        if (want === feedbackFor) return;
        feedbackFor = want;
        answers.effort = answers.pain = null;
        document.querySelectorAll('.fb-scale button').forEach(x => x.classList.remove('on'));
        $('fb-send').disabled = true;
        $('feedback-card').classList.toggle('hidden', !want);
    }
    $('fb-skip').onclick = () => { sessionStorage.setItem('fb-skipped', feedbackFor); showFeedback(null); };
    $('fb-send').onclick = async () => {
        const r = await fetch('/api/patient/session/feedback', {method: 'POST', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({session_id: feedbackFor, effort: answers.effort, pain: answers.pain})});
        if (r.ok) { showFeedback(null); message('Thank you! Your answers were sent to your therapist.'); }
        else message('Could not send your answers, please try again.', 'error');
    };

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
            const on = !me.enabled || me.enabled[m] !== false;
            card.querySelector('input[data-on]').checked = on;
            card.classList.toggle('off', !on);
        });
        const hasMoves = Object.keys(me.movements).length > 0;
        const anyOn = !me.enabled || Object.values(me.enabled).some(Boolean);
        lastMe = me;
        showReady();
        showFeedback(me.feedback_due);
        const c = me.cloud || {};
        $('cloud-note').textContent = !c.enabled ? '' :
            (c.online === false ? 'Offline right now – your sessions are saved here and sent to your therapist later.' : '');
        $('btn-my-start').classList.toggle('hidden', s.active);
        $('btn-my-start').disabled = !hasMoves || !anyOn || me.other_session_running;
        $('btn-my-end').classList.toggle('hidden', !s.active);
        if (s.active) {
            $('my-session-status').innerHTML = `Session running — time left <b>${fmt(s.remaining_seconds)}</b> · ` +
                `<b>${s.total}</b> movement${s.total === 1 ? '' : 's'}${s.paused ? ' · paused' : ''}`;
        } else if (hasMoves && !anyOn) {
            $('my-session-status').textContent = 'All your movements are off. Turn on at least one to start a session – you can still play with the controller.';
        } else if (me.other_session_running) {
            $('my-session-status').textContent = "Another patient's session is running on this device.";
        } else {
            $('my-session-status').textContent = '';
        }
    }

    $('btn-banner-start').onclick = () => $('btn-my-start').click();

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
            loadHistory();
        } else if (!r.ok) {
            message(d.error || 'Could not end the session.', 'error');
        }
        poll();
    };

    poll();
    setInterval(poll, 1000);
    pollStatus();
    setInterval(pollStatus, 2000);
    loadHistory();
})();
