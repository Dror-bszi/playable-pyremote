// PlayAble therapist app (decided by Ido, 2026-12-13).
// Static site + Supabase. What a therapist may see/do is enforced by the database
// (supabase/migrations/20261213000000_therapist_app.sql), not by this file.
import { createClient } from 'https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2/+esm';
import { SUPABASE_URL, SUPABASE_KEY } from './config.js';

const sb = createClient(SUPABASE_URL, SUPABASE_KEY);
const app = document.getElementById('app');

// Movement names = core/gestures.py on the Pi
const MOVEMENTS = {
    right_elbow_raise: 'Right elbow raise', left_elbow_raise: 'Left elbow raise',
    right_shoulder_shrug: 'Right shoulder shrug', left_shoulder_shrug: 'Left shoulder shrug',
    right_arm_forward: 'Right arm forward', left_arm_forward: 'Left arm forward',
    mouth_open: 'Mouth open',
};
const END_REASONS = { time_up: 'time up', patient_finished: 'ended by patient',
    therapist_ended: 'ended by therapist', crash: 'device restarted' };
const SERIES = ['var(--series-1)', 'var(--series-2)', 'var(--series-3)'];
const MIN_PATIENT_PASSWORD = 6;

let me = null;  // signed-in therapist row

// ------------------------------------------------------------ helpers
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const $ = sel => app.querySelector(sel);
const fmtDate = iso => new Date(iso).toLocaleString([], {dateStyle: 'medium', timeStyle: 'short'});
const fmtDay = iso => new Date(iso).toLocaleDateString([], {day: 'numeric', month: 'short'});
const fmtDur = s => { s = Math.round(Number(s) || 0); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; };
const label = m => MOVEMENTS[m] || m;

function toast(text) {
    const t = document.getElementById('toast');
    t.textContent = text; t.classList.add('on');
    clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove('on'), 2600);
}

function friendly(err) {
    const m = (err && (err.message || err.error_description || err.msg)) || String(err);
    if (err && err.code === '23505' || /duplicate key.*username/.test(m)) return 'That username is already taken. Choose another one.';
    if (/username_check|patients_username/.test(m)) return 'Username: 3–32 characters, lower-case letters, digits, dot, dash or underscore.';
    if (/full_name_check/.test(m)) return 'Please type the patient’s full name.';
    if (/no therapist with that email/.test(m)) return 'There is no therapist with that email in PlayAble. Ask them to create an account first.';
    if (/already own/.test(m)) return 'You already own this patient.';
    if (/Invalid login credentials/.test(m)) return 'Wrong email or password.';
    if (/User already registered/.test(m)) return 'An account with this email already exists. Sign in instead.';
    if (/Failed to fetch|NetworkError/.test(m)) return 'No connection to the server. Check the internet and try again.';
    return m;
}

function showError(sel, err) {
    const el = $(sel);
    el.textContent = friendly(err); el.className = 'msg error';
}

// Patient passwords use the format the Pi checks offline (core/storage.py):
// pbkdf2_sha256$200000$<salt hex>$<sha256 digest hex>
const PBKDF2_ITERATIONS = 200000;
const hex = bytes => Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('');
async function hashPassword(password, saltBytes) {
    const salt = saltBytes || crypto.getRandomValues(new Uint8Array(16));
    const key = await crypto.subtle.importKey('raw', new TextEncoder().encode(password), 'PBKDF2', false, ['deriveBits']);
    const bits = await crypto.subtle.deriveBits({name: 'PBKDF2', hash: 'SHA-256', salt, iterations: PBKDF2_ITERATIONS}, key, 256);
    return `pbkdf2_sha256$${PBKDF2_ITERATIONS}$${hex(salt)}$${hex(new Uint8Array(bits))}`;
}
window.__playableHash = hashPassword;  // used by the compatibility test

// Easy to read out: no 0/o, 1/l/i
function newPassword(n = 8) {
    const a = 'abcdefghjkmnpqrstuvwxyz23456789';
    return Array.from(crypto.getRandomValues(new Uint8Array(n)), b => a[b % a.length]).join('');
}

function suggestUsername(fullName) {
    const s = fullName.toLowerCase().normalize('NFKD').replace(/[^\x00-\x7f]/g, '')
        .trim().replace(/\s+/g, '.').replace(/[^a-z0-9._-]/g, '').replace(/\.+/g, '.').replace(/^\.|\.$/g, '');
    return s.length >= 3 ? s.slice(0, 32) : '';
}
const USERNAME_RE = /^[a-z0-9._-]{3,32}$/;

// ------------------------------------------------------------ routing
async function route() {
    const { data: { session } } = await sb.auth.getSession();
    const hash = location.hash || '#/patients';
    if (!session) { renderUserbar(); return viewAuth(hash.startsWith('#/signup') ? 'signup' : 'signin'); }
    if (!me || me.id !== session.user.id) {
        const { data } = await sb.from('therapists').select('id,email,display_name').eq('id', session.user.id).maybeSingle();
        me = data || { id: session.user.id, email: session.user.email, display_name: session.user.email };
    }
    renderUserbar();
    const parts = hash.slice(2).split('/');
    try {
        if (parts[0] === 'patients' && parts[1] === 'new') return await viewNewPatient();
        if (parts[0] === 'patient' && parts[1]) return await viewPatient(parts[1]);
        if (parts[0] === 'session' && parts[1]) return await viewSession(parts[1]);
        return await viewPatients();
    } catch (e) {
        app.innerHTML = `<div class="card"><div class="msg error">${esc(friendly(e))}</div>
            <p><a href="#/patients">Back to my patients</a></p></div>`;
    }
}
window.addEventListener('hashchange', route);
sb.auth.onAuthStateChange((event) => { if (event === 'SIGNED_IN' || event === 'SIGNED_OUT') route(); });

function renderUserbar() {
    const bar = document.getElementById('userbar');
    if (!me) { bar.innerHTML = ''; return; }
    bar.innerHTML = `<span class="muted">${esc(me.display_name)}</span>
        <button class="btn secondary small" id="btn-signout">Sign out</button>`;
    bar.querySelector('#btn-signout').onclick = async () => { await sb.auth.signOut(); me = null; location.hash = '#/patients'; route(); };
}

// ------------------------------------------------------------ sign in / sign up
function viewAuth(mode) {
    me = null;
    app.innerHTML = `<div class="auth card">
        <div class="tabs"><button data-m="signin" class="${mode === 'signin' ? 'on' : ''}">Sign in</button>
            <button data-m="signup" class="${mode === 'signup' ? 'on' : ''}">Create account</button></div>
        <form id="auth-form">
            ${mode === 'signup' ? `<label for="name">Your name</label><input type="text" id="name" required autocomplete="name">` : ''}
            <label for="email">Email</label><input type="email" id="email" required autocomplete="email">
            <label for="pw">Password</label>
            <input type="password" id="pw" required minlength="${mode === 'signup' ? 8 : 1}" autocomplete="${mode === 'signup' ? 'new-password' : 'current-password'}">
            ${mode === 'signup' ? '<div class="hint">At least 8 characters.</div>' : ''}
            <div id="auth-msg" class="hidden"></div>
            <p><button class="btn" type="submit">${mode === 'signup' ? 'Create my account' : 'Sign in'}</button></p>
        </form>
        <p class="muted small">PlayAble therapist app – manage your patients, their movements and their sessions.</p>
    </div>`;
    app.querySelectorAll('.tabs button').forEach(b => b.onclick = () => { location.hash = b.dataset.m === 'signup' ? '#/signup' : '#/patients'; viewAuth(b.dataset.m); });
    $('#auth-form').onsubmit = async ev => {
        ev.preventDefault();
        const btn = ev.submitter; btn.disabled = true;
        const email = $('#email').value.trim(), password = $('#pw').value;
        const res = mode === 'signup'
            ? await sb.auth.signUp({ email, password, options: { data: { display_name: $('#name').value.trim() } } })
            : await sb.auth.signInWithPassword({ email, password });
        btn.disabled = false;
        if (res.error) return showError('#auth-msg', res.error);
        if (mode === 'signup' && !res.data.session) {
            const m = $('#auth-msg'); m.className = 'msg ok';
            m.textContent = 'Account created. Check your email to confirm it, then sign in.';
            return;
        }
        location.hash = '#/patients';
    };
}

// ------------------------------------------------------------ my patients
async function viewPatients() {
    app.innerHTML = '<p class="muted">Loading your patients…</p>';
    const [pr, sr] = await Promise.all([
        sb.from('patients').select('id,full_name,username,owner_id,must_change_password,created_at').order('full_name'),
        sb.from('sessions').select('patient_id,started_at'),
    ]);
    if (pr.error) throw pr.error;
    const stats = {};
    for (const s of sr.data || []) {
        const st = stats[s.patient_id] ||= { n: 0, last: null };
        st.n++; if (!st.last || s.started_at > st.last) st.last = s.started_at;
    }
    const patients = pr.data;
    app.innerHTML = `<div class="row spread"><h1>My patients</h1>
            <a class="btn" href="#/patients/new">+ New patient</a></div>
        <div class="card">
            <input type="search" id="q" placeholder="Search by name or username" aria-label="Search patients">
            <ul class="plist" id="plist"></ul>
            <p id="empty" class="muted hidden"></p>
        </div>`;
    const draw = () => {
        const q = $('#q').value.trim().toLowerCase();
        const rows = patients.filter(p => !q || p.full_name.toLowerCase().includes(q) || p.username.includes(q));
        $('#plist').innerHTML = rows.map(p => {
            const st = stats[p.id] || { n: 0, last: null };
            return `<li><a href="#/patient/${p.id}">
                <span class="name">${esc(p.full_name)}${p.owner_id !== me.id ? '<span class="tag shared">shared with me</span>' : ''}
                    ${p.must_change_password ? '<span class="tag wait">new password not set yet</span>' : ''}</span>
                <span class="meta">${st.n} session${st.n === 1 ? '' : 's'}</span>
                <span class="meta">@${esc(p.username)}</span>
                <span class="meta">${st.last ? 'last ' + fmtDay(st.last) : 'no sessions yet'}</span></a></li>`;
        }).join('');
        const empty = $('#empty');
        empty.classList.toggle('hidden', rows.length > 0);
        empty.textContent = patients.length ? 'No patient matches your search.' : 'No patients yet. Add your first patient with “New patient”.';
    };
    $('#q').oninput = draw;
    draw();
}

// ------------------------------------------------------------ new patient
function movementChecks(selected = []) {
    return `<div class="checks">${Object.entries(MOVEMENTS).map(([m, l]) =>
        `<label><input type="checkbox" name="mv" value="${m}" ${selected.includes(m) ? 'checked' : ''}> ${l}</label>`).join('')}</div>`;
}

async function viewNewPatient() {
    app.innerHTML = `<p><a href="#/patients">← My patients</a></p><h1>New patient</h1>
    <form class="card" id="np" autocomplete="off">
        <label for="fn">Full name</label><input type="text" id="fn" required maxlength="100">
        <label for="un">Username <span class="muted small">(the patient types it to sign in on the PlayAble device)</span></label>
        <input type="text" id="un" required autocapitalize="none" spellcheck="false" maxlength="32">
        <div class="hint">3–32 characters: lower-case English letters, digits, dot, dash, underscore.</div>
        <label for="pw">First password</label>
        <div class="row"><input type="text" id="pw" required minlength="${MIN_PATIENT_PASSWORD}" style="flex:1" spellcheck="false">
            <button type="button" class="btn secondary" id="gen">Make one</button></div>
        <div class="hint">The patient chooses a new password the first time they sign in.</div>
        <label>Movements</label>${movementChecks()}
        <div id="np-msg" class="hidden"></div>
        <p><button class="btn" type="submit">Add patient</button></p>
    </form>`;
    let touched = false;
    $('#un').oninput = () => { touched = true; };
    $('#fn').oninput = () => { if (!touched) $('#un').value = suggestUsername($('#fn').value); };
    $('#gen').onclick = () => { $('#pw').value = newPassword(); };
    $('#pw').value = newPassword();
    $('#np').onsubmit = async ev => {
        ev.preventDefault();
        const fullName = $('#fn').value.trim(), username = $('#un').value.trim().toLowerCase(), pw = $('#pw').value;
        const moves = [...app.querySelectorAll('input[name=mv]:checked')].map(i => i.value);
        if (!USERNAME_RE.test(username)) return showError('#np-msg', { message: 'username_check' });
        if (pw.length < MIN_PATIENT_PASSWORD) return showError('#np-msg', { message: `The password needs at least ${MIN_PATIENT_PASSWORD} characters.` });
        if (!moves.length) return showError('#np-msg', { message: 'Choose at least one movement.' });
        ev.submitter.disabled = true;
        const { data: id, error } = await sb.rpc('create_patient', {
            p_full_name: fullName, p_username: username, p_hash: await hashPassword(pw), p_movements: moves });
        ev.submitter.disabled = false;
        if (error) return showError('#np-msg', error);
        app.innerHTML = `<h1>Patient added</h1><div class="card">
            <p><b>${esc(fullName)}</b> can now sign in on the PlayAble device in the clinic.
               Give them these details (shown only now):</p>
            <div class="creds"><div>Username</div><div class="big" id="cred-user">${esc(username)}</div>
                <div style="margin-top:10px">Password</div><div class="big" id="cred-pw">${esc(pw)}</div></div>
            <p class="muted small">The device picks up new patients within about a minute. The patient chooses their own password on the first sign-in.</p>
            <p class="row"><a class="btn" href="#/patient/${id}">Open patient</a><a class="btn secondary" href="#/patients">My patients</a></p></div>`;
    };
}

// ------------------------------------------------------------ patient page
async function viewPatient(id) {
    app.innerHTML = '<p class="muted">Loading…</p>';
    const [pr, mr, br, sr, tr] = await Promise.all([
        sb.from('patients').select('*').eq('id', id).maybeSingle(),
        sb.from('patient_movements').select('movement').eq('patient_id', id),
        sb.from('patient_buttons').select('movement,button,updated_at').eq('patient_id', id),
        sb.from('sessions').select('id,started_at,ended_at,active_seconds,moving_seconds,planned_minutes,end_reason,effort,pain,session_counts(movement,button,reps,hold_median_s,rom_median,rom_max,rom_unit)')
            .eq('patient_id', id).order('started_at'),
        sb.rpc('patient_team', { p_patient: id }),
    ]);
    for (const r of [pr, mr, br, sr, tr]) if (r.error) throw r.error;
    const p = pr.data;
    if (!p) { app.innerHTML = '<div class="card">This patient does not exist or is not shared with you. <a href="#/patients">My patients</a></div>'; return; }
    const owner = p.owner_id === me.id;
    const moves = mr.data.map(r => r.movement);
    const buttons = Object.fromEntries(br.data.map(b => [b.movement, b.button]));
    const sessions = sr.data;

    app.innerHTML = `<p><a href="#/patients">← My patients</a></p>
    <div class="row spread"><h1>${esc(p.full_name)}${owner ? '' : '<span class="tag shared">shared with me</span>'}</h1></div>

    <div class="card"><h2>Progress</h2><div id="trends"></div></div>
    <div class="card"><h2>Sessions</h2><div id="stable"></div></div>

    <div class="grid2">
        <form class="card" id="f-details"><h2>Details</h2>
            <label for="d-fn">Full name</label><input type="text" id="d-fn" value="${esc(p.full_name)}" required maxlength="100">
            <label for="d-un">Username</label><input type="text" id="d-un" value="${esc(p.username)}" required autocapitalize="none" spellcheck="false" maxlength="32">
            <div class="hint">If you change it, tell the patient.</div>
            <div id="d-msg" class="hidden"></div>
            <p><button class="btn" type="submit">Save details</button></p></form>

        <div class="card"><h2>Password</h2>
            <p id="pw-state">${p.must_change_password
                ? '<span class="tag wait">waiting</span> The patient has not chosen their own password yet.'
                : '✓ The patient chose their own password' + (p.password_changed_at ? ' on ' + fmtDate(p.password_changed_at) : '') + '.'}</p>
            <p class="muted small">Forgot it? Give the patient a new first password. They choose their own again when they sign in.</p>
            <button class="btn secondary" id="pw-reset">Reset password</button>
            <div id="pw-out" class="hidden"></div></div>
    </div>

    <form class="card" id="f-moves"><h2>Movements</h2>
        <p class="muted small">The patient picks which game button each movement presses${Object.keys(buttons).length ? '' : ' on the device'}.</p>
        ${movementChecks(moves)}
        <p class="small" id="btns">${moves.map(m => `${label(m)} → <b>${esc(buttons[m] || 'not chosen yet')}</b>`).join(' · ')}</p>
        <div id="m-msg" class="hidden"></div>
        <p><button class="btn" type="submit">Save movements</button></p></form>

    <div class="card"><h2>Sharing</h2>
        <table class="data"><tbody id="team"></tbody></table>
        ${owner ? `<form id="f-share" class="row" style="margin-top:12px">
            <input type="email" id="share-email" placeholder="Therapist's email" required style="flex:1;min-width:220px">
            <button class="btn secondary" type="submit">Share</button></form>
            <p class="muted small">A therapist you share with can see and edit this patient and their sessions, but can’t delete them.</p>` : ''}
        <div id="s-msg" class="hidden"></div></div>

    ${owner ? `<div class="card"><h2>Delete patient</h2>
        <p class="muted small">Deletes ${esc(p.full_name)} and all their sessions, for you and everyone it is shared with. This can’t be undone.</p>
        <button class="btn danger" id="del">Delete patient…</button><div id="del-confirm"></div></div>` : ''}`;

    drawSessions(sessions, moves, owner, () => viewPatient(id));

    // details
    $('#f-details').onsubmit = async ev => {
        ev.preventDefault();
        const un = $('#d-un').value.trim().toLowerCase();
        if (!USERNAME_RE.test(un)) return showError('#d-msg', { message: 'username_check' });
        const { error } = await sb.from('patients').update({ full_name: $('#d-fn').value.trim(), username: un }).eq('id', id);
        if (error) return showError('#d-msg', error);
        toast('Details saved'); viewPatient(id);
    };

    // password reset
    $('#pw-reset').onclick = async () => {
        const pw = newPassword();
        const { error } = await sb.rpc('set_patient_password', { p_patient: id, p_hash: await hashPassword(pw) });
        const out = $('#pw-out');
        if (error) { out.className = 'msg error'; out.textContent = friendly(error); return; }
        out.className = 'creds'; out.style.marginTop = '12px';
        out.innerHTML = `<div>New first password for <b>@${esc(p.username)}</b> (shown only now)</div><div class="big" id="new-pw">${esc(pw)}</div>`;
        $('#pw-state').innerHTML = '<span class="tag wait">waiting</span> The patient has not chosen their own password yet.';
    };

    // movements
    $('#f-moves').onsubmit = async ev => {
        ev.preventDefault();
        const want = [...app.querySelectorAll('#f-moves input[name=mv]:checked')].map(i => i.value);
        if (!want.length) return showError('#m-msg', { message: 'Choose at least one movement.' });
        const add = want.filter(m => !moves.includes(m)), drop = moves.filter(m => !want.includes(m));
        if (add.length) {
            const { error } = await sb.from('patient_movements').insert(add.map(m => ({ patient_id: id, movement: m })));
            if (error) return showError('#m-msg', error);
        }
        if (drop.length) {
            const { error } = await sb.from('patient_movements').delete().eq('patient_id', id).in('movement', drop);
            if (error) return showError('#m-msg', error);
        }
        toast('Movements saved'); viewPatient(id);
    };

    // sharing
    $('#team').innerHTML = tr.data.map(t => `<tr><td>${esc(t.display_name)}<div class="muted small">${esc(t.email)}</div></td>
        <td>${t.is_owner ? 'owner' : 'shared'}</td>
        <td class="num">${!t.is_owner && (owner || t.therapist_id === me.id)
            ? `<button class="btn link small" data-unshare="${t.therapist_id}">${t.therapist_id === me.id ? 'Leave' : 'Remove'}</button>` : ''}</td></tr>`).join('');
    app.querySelectorAll('[data-unshare]').forEach(b => b.onclick = async () => {
        const tid = b.dataset.unshare;
        const { error } = await sb.from('patient_shares').delete().eq('patient_id', id).eq('therapist_id', tid);
        if (error) return showError('#s-msg', error);
        if (tid === me.id) { toast('You left this patient'); location.hash = '#/patients'; return; }
        toast('Sharing removed'); viewPatient(id);
    });
    if (owner) $('#f-share').onsubmit = async ev => {
        ev.preventDefault();
        const { error } = await sb.rpc('share_patient', { p_patient: id, p_email: $('#share-email').value.trim() });
        if (error) return showError('#s-msg', error);
        toast('Shared'); viewPatient(id);
    };

    // delete (in-page confirmation)
    if (owner) $('#del').onclick = () => {
        $('#del-confirm').innerHTML = `<div class="confirm">Type the patient's full name to confirm:
            <input type="text" id="del-name" style="margin:8px 0"><div class="row">
            <button class="btn danger" id="del-yes">Delete for good</button><button class="btn secondary" id="del-no">Cancel</button></div></div>`;
        $('#del-no').onclick = () => { $('#del-confirm').innerHTML = ''; };
        $('#del-yes').onclick = async () => {
            if ($('#del-name').value.trim() !== p.full_name) { toast('The name does not match'); return; }
            const { error } = await sb.from('patients').delete().eq('id', id);
            if (error) { toast(friendly(error)); return; }
            toast(`${p.full_name} was deleted`); location.hash = '#/patients';
        };
    };
}

// ------------------------------------------------------------ sessions: trends + table
const UNIT = { deg: '°', '% face': '% of face height', '% shoulders': '% of shoulder width' };
const romText = (v, unit) => v == null ? '–' : (unit === 'deg' ? `${Math.round(v)}°` : `${Number(v).toFixed(1)}%`);
const count = (s, m) => s.session_counts.find(c => c.movement === m) || null;
const perActiveMin = (reps, moving) => moving >= 30 ? (reps / (moving / 60)).toFixed(1) : '–';

function drawSessions(sessions, currentMoves, owner, reload) {
    if (!sessions.length) {
        $('#trends').innerHTML = '<p class="muted">No sessions yet. They appear here after the patient ends a session on the device.</p>';
        $('#stable').innerHTML = '';
        return;
    }
    const moves = [...new Set([...currentMoves, ...sessions.flatMap(s => s.session_counts.map(c => c.movement))])];
    const practised = moves.filter(m => sessions.some(s => count(s, m)));
    // color follows the movement (same color in every chart on the page); validated palette: 3 series
    const color = Object.fromEntries(practised.slice(0, 3).map((m, k) => [m, SERIES[k]]));
    const shown = practised.slice(0, 3);
    const series = (get) => shown.map(m => ({ name: label(m), color: color[m], get: s => { const c = count(s, m); return c ? get(c, s) : null; } }));

    let html = '';
    html += lineChart('reps', 'Repetitions per session', sessions, series(c => c.reps), { fmt: v => `${v}` });
    html += lineChart('hold', 'Hold time per repetition (median, seconds)', sessions,
        series(c => c.hold_median_s), { fmt: v => `${Number(v).toFixed(2)} s` });
    const romMoves = shown.filter(m => sessions.some(s => (count(s, m) || {}).rom_median != null));
    if (romMoves.length) {
        html += '<h3 class="subhead">Range of motion (median of each session; tooltip shows the best repetition)</h3><div class="multiples">';
        for (const m of romMoves) {
            const unit = sessions.map(s => (count(s, m) || {}).rom_unit).find(Boolean);
            html += lineChart('rom-' + m, `${label(m)} · ${UNIT[unit] || unit || ''}`, sessions,
                [{ name: label(m), color: color[m], get: s => (count(s, m) || {}).rom_median ?? null,
                   extra: s => { const c = count(s, m); return c && c.rom_max != null ? `best ${romText(c.rom_max, unit)}` : ''; } }],
                { fmt: v => romText(v, unit), small: true });
        }
        html += '</div><p class="muted small">Measured from the camera image (2-D), so it is an estimate – compare with a goniometer before relying on it.</p>';
    }
    if (sessions.some(s => s.effort != null || s.pain != null)) {
        html += lineChart('fb', 'How hard was it / pain (patient’s answers, 0–10)', sessions, [
            { name: 'How hard (effort)', color: 'var(--series-7)', get: s => s.effort },
            { name: 'Pain', color: 'var(--series-8)', get: s => s.pain }], { fmt: v => `${v}`, max: 10 });
    }
    if (practised.length > 3) html += '<p class="muted small">The charts show three movements; the table shows all.</p>';
    $('#trends').innerHTML = html;
    attachHovers();

    const rows = [...sessions].reverse().map(s => {
        const total = s.session_counts.reduce((a, c) => a + c.reps, 0);
        return `<tr><td><a href="#/session/${s.id}">${fmtDate(s.started_at)}</a></td>
        <td class="num">${fmtDur(s.active_seconds)}</td>
        ${moves.map(m => { const c = count(s, m); return `<td class="num">${c ? c.reps : '–'}</td>`; }).join('')}
        <td class="num">${total}</td>
        <td class="num">${s.effort ?? '–'}</td><td class="num">${s.pain ?? '–'}</td>
        <td class="num">${owner ? `<button class="btn link small" data-del="${s.id}">Delete</button>` : ''}</td></tr>`;
    }).join('');
    $('#stable').innerHTML = `<table class="data"><thead><tr><th>Session</th><th class="num">Time</th>
        ${moves.map(m => `<th class="num">${label(m)}</th>`).join('')}<th class="num">Total reps</th>
        <th class="num">Effort</th><th class="num">Pain</th><th></th></tr></thead><tbody>${rows}</tbody></table>`;
    app.querySelectorAll('[data-del]').forEach(b => b.onclick = () => confirmDeleteSession(b, b.dataset.del, reload));
}

function confirmDeleteSession(btn, sid, after) {
    const cell = btn.parentElement;
    cell.innerHTML = `<span class="small">Delete?</span> <button class="btn danger small" data-yes>Yes</button>
        <button class="btn link small" data-no>No</button>`;
    cell.querySelector('[data-no]').onclick = after;
    cell.querySelector('[data-yes]').onclick = async () => {
        const { error } = await sb.from('sessions').delete().eq('id', sid);
        if (error) { toast(friendly(error)); return; }
        toast('Session deleted'); after();
    };
}

// One measure over sessions, one line per series. 2px lines, 8px markers, recessive grid,
// one y-axis, legend for 2+ series + end labels, crosshair tooltip. null = not measured (gap).
const charts = {};
function lineChart(id, title, sessions, series, opts = {}) {
    const W = 720, H = opts.small ? 170 : 220, L = 40, R = opts.small ? 70 : 140, T = 10, B = 26;
    const vals = sessions.flatMap(s => series.map(se => se.get(s))).filter(v => v != null).map(Number);
    if (!vals.length) return '';
    const n = sessions.length;
    const lo = opts.max === 10 ? 0 : Math.min(0, ...vals);
    const top0 = opts.max ?? Math.max(...vals);
    const step = niceStep(Math.max(top0 - lo, 1e-9)), top = Math.max(step, Math.ceil(top0 / step) * step);
    const x = i => L + (n === 1 ? (W - L - R) / 2 : i * (W - L - R) / (n - 1));
    const y = v => T + (H - T - B) * (1 - (v - lo) / (top - lo));
    let g = '';
    for (let v = lo; v <= top + 1e-9; v += step)
        g += `<line class="gridline" x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/><text class="axis-label" x="${L - 8}" y="${y(v) + 4}" text-anchor="end">${+v.toFixed(2)}</text>`;
    const oneDay = new Set(sessions.map(s => fmtDay(s.started_at))).size === 1;
    const tick = iso => oneDay ? new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : fmtDay(iso);
    const every = Math.max(1, Math.ceil(n / 8));
    sessions.forEach((s, i) => { if (i % every === 0 || i === n - 1)
        g += `<text class="axis-label" x="${x(i)}" y="${H - 6}" text-anchor="middle">${tick(s.started_at)}</text>`; });
    const ends = [];
    series.forEach(se => {
        const pts = sessions.map((s, i) => { const v = se.get(s); return v == null ? null : [x(i), y(Number(v))]; });
        let run = [];
        const flush = () => { if (run.length > 1) g += `<polyline fill="none" stroke="${se.color}" stroke-width="2" stroke-linejoin="round" points="${run.map(p => p.join(',')).join(' ')}"/>`; run = []; };
        pts.forEach(p => { if (p) run.push(p); else flush(); }); flush();
        pts.forEach(p => { if (p) g += `<circle cx="${p[0]}" cy="${p[1]}" r="4" fill="${se.color}" stroke="#fff" stroke-width="2"/>`; });
        const last = [...pts].reverse().find(Boolean);
        if (last && series.length > 1) ends.push({ name: se.name, y: last[1] });
    });
    ends.sort((a, b) => a.y - b.y);
    for (let i = 1; i < ends.length; i++) if (ends[i].y - ends[i - 1].y < 14) ends[i].y = ends[i - 1].y + 14;
    ends.forEach(e => { g += `<text class="end-label" x="${x(n - 1) + 10}" y="${e.y + 4}">${esc(e.name)}</text>`; });
    g += `<rect class="hz" x="${L}" y="${T}" width="${W - L - R}" height="${H - T - B}" fill="transparent"/>
          <line class="xh hidden" y1="${T}" y2="${H - B}" stroke="#9a9db0" stroke-width="1"/>`;
    charts[id] = { sessions, series, fmt: opts.fmt || (v => v), W, L, R, n };
    const legend = series.length > 1 ? `<div class="legend">${series.map(se => `<span><i style="background:${se.color}"></i>${esc(se.name)}</span>`).join('')}</div>` : '';
    return `<div class="chart-block${opts.small ? ' small' : ''}"><p class="chart-title">${esc(title)}</p>${legend}
        <div class="viz-root" data-chart="${id}"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(title)}">${g}</svg>
        <div class="tip hidden"></div></div></div>`;
}

function niceStep(span) {
    const raw = span / 4, p = Math.pow(10, Math.floor(Math.log10(raw)));
    return [1, 2, 5, 10].map(k => k * p).find(s => s >= raw) || p * 10;
}

function attachHovers() {
    app.querySelectorAll('.viz-root[data-chart]').forEach(root => {
        const c = charts[root.dataset.chart]; if (!c) return;
        const svg = root.querySelector('svg'), zone = svg.querySelector('.hz'), tip = root.querySelector('.tip'), xh = svg.querySelector('.xh');
        const x = i => c.L + (c.n === 1 ? (c.W - c.L - c.R) / 2 : i * (c.W - c.L - c.R) / (c.n - 1));
        zone.addEventListener('mousemove', ev => {
            const box = svg.getBoundingClientRect(), sx = (ev.clientX - box.left) * c.W / box.width;
            let i = c.n === 1 ? 0 : Math.round((sx - c.L) / ((c.W - c.L - c.R) / (c.n - 1)));
            i = Math.max(0, Math.min(c.n - 1, i));
            const s = c.sessions[i];
            xh.setAttribute('x1', x(i)); xh.setAttribute('x2', x(i)); xh.classList.remove('hidden');
            tip.innerHTML = `${fmtDate(s.started_at)}<br>${c.series.map(se => {
                const v = se.get(s); const ex = se.extra ? se.extra(s) : '';
                return `${esc(se.name)}: <b>${v == null ? '–' : esc(c.fmt(v))}</b>${ex ? ` (${esc(ex)})` : ''}`; }).join('<br>')}`;
            tip.style.left = `${x(i) * box.width / c.W}px`; tip.style.top = `${ev.clientY - box.top}px`;
            tip.classList.remove('hidden');
        });
        zone.addEventListener('mouseleave', () => { tip.classList.add('hidden'); xh.classList.add('hidden'); });
    });
}

// ------------------------------------------------------------ one session (summary)
async function viewSession(sid) {
    const { data: s, error } = await sb.from('sessions')
        .select('*, session_counts(movement,button,reps,hold_median_s,rom_median,rom_max,rom_unit), patients(id,full_name,owner_id)')
        .eq('id', sid).maybeSingle();
    if (error) throw error;
    if (!s) { app.innerHTML = '<div class="card">Session not found. <a href="#/patients">My patients</a></div>'; return; }
    const owner = s.patients.owner_id === me.id;
    const total = s.session_counts.reduce((a, c) => a + c.reps, 0);
    const moving = Number(s.moving_seconds);
    const answer = v => v == null ? '<span class="muted">not answered</span>' : `<b>${v}</b> / 10`;
    app.innerHTML = `<p><a href="#/patient/${s.patients.id}">← ${esc(s.patients.full_name)}</a></p>
    <h1>Session · ${fmtDate(s.started_at)}</h1>
    <div class="tiles">
        <div class="tile"><div class="tile-v">${total}</div><div class="tile-l">repetitions</div></div>
        <div class="tile"><div class="tile-v">${fmtDur(s.active_seconds)}</div><div class="tile-l">session time${s.planned_minutes ? ` (of ${Number(s.planned_minutes)} min)` : ''}</div></div>
        <div class="tile"><div class="tile-v">${s.moving_seconds != null ? fmtDur(moving) : '–'}</div><div class="tile-l">moving time (breaks over 30 s left out)</div></div>
        <div class="tile"><div class="tile-v">${s.moving_seconds != null ? perActiveMin(total, moving) : '–'}</div><div class="tile-l">reps per active minute</div></div>
    </div>
    <div class="card"><h2>Per movement</h2><table class="data"><thead><tr><th>Movement</th><th>Button</th>
        <th class="num">Reps</th><th class="num">Reps / active min</th><th class="num">Hold (median)</th>
        <th class="num">Range of motion (median)</th><th class="num">Best repetition</th></tr></thead><tbody>
        ${s.session_counts.map(c => `<tr><td>${esc(label(c.movement))}</td><td>${esc(c.button || '–')}</td>
            <td class="num">${c.reps}</td><td class="num">${s.moving_seconds != null ? perActiveMin(c.reps, moving) : '–'}</td>
            <td class="num">${c.hold_median_s != null ? Number(c.hold_median_s).toFixed(2) + ' s' : '–'}</td>
            <td class="num">${romText(c.rom_median, c.rom_unit)}</td><td class="num">${romText(c.rom_max, c.rom_unit)}</td></tr>`).join('')}
    </tbody></table>
    <p class="muted small">Range of motion: elbow raise = shoulder angle between arm and body; mouth open = % of face height; shoulder shrug = % of shoulder width. Camera estimate (2-D).</p></div>
    <div class="card"><h2>The patient’s answers after the session</h2>
        <table class="data"><tbody><tr><th>How hard was it? (Borg CR10)</th><td>${answer(s.effort)}</td></tr>
        <tr><th>Pain</th><td>${answer(s.pain)}</td></tr></tbody></table></div>
    <div class="card"><table class="data"><tbody>
        <tr><th>Ended</th><td>${s.ended_at ? fmtDate(s.ended_at) : '–'}${s.end_reason ? ` (${esc(END_REASONS[s.end_reason] || s.end_reason)})` : ''}</td></tr></tbody></table>
        ${owner ? `<p><button class="btn danger" id="sdel">Delete this session</button><span id="sdel-c"></span></p>` : ''}</div>`;
    if (owner) $('#sdel').onclick = () => {
        $('#sdel-c').innerHTML = ` <span class="small">Sure? This can’t be undone.</span> <button class="btn danger small" id="sdel-yes">Yes, delete</button>`;
        $('#sdel-yes').onclick = async () => {
            const { error: e } = await sb.from('sessions').delete().eq('id', sid);
            if (e) { toast(friendly(e)); return; }
            toast('Session deleted'); location.hash = `#/patient/${s.patients.id}`;
        };
    };
}

route();
