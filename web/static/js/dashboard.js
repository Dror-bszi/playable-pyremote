/**
 * PlayAble Dashboard
 */

// ── State ────────────────────────────────────────────────────────────────────
let btScanInterval = null;
let ps5Connected = false;

// ── Init ─────────────────────────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
    initEventListeners();
    loadPS5Devices();
    loadPairedControllers();
    startStatusPolling();
    loadMappings();
    loadThresholds();
});

// ── Event listeners ──────────────────────────────────────────────────────────
function initEventListeners() {
    // PSN auth flow
    document.getElementById('btn-psn-login').addEventListener('click', startPSNLogin);
    document.getElementById('btn-copy-url').addEventListener('click', copyAuthUrl);
    document.getElementById('btn-submit-redirect').addEventListener('click', submitRedirect);
    document.getElementById('btn-submit-pin').addEventListener('click', submitPin);

    // Register New PS5 toggle
    document.getElementById('btn-add-ps5').addEventListener('click', () => {
        document.getElementById('new-ps5-section').classList.remove('hidden');
        document.getElementById('btn-add-ps5').classList.add('hidden');
    });

    // Bluetooth pairing
    document.getElementById('btn-bt-scan').addEventListener('click', startBTScan);
    document.getElementById('btn-bt-stop').addEventListener('click', stopBTScan);

    // Thresholds—+/- steppers, each press immediately POSTs
    document.getElementById('delta-minus').addEventListener('click', () => adjustThreshold('delta', -0.01));
    document.getElementById('delta-plus').addEventListener('click',  () => adjustThreshold('delta', +0.01));
    document.getElementById('raise-minus').addEventListener('click', () => adjustThreshold('raise', -0.05));
    document.getElementById('raise-plus').addEventListener('click',  () => adjustThreshold('raise', +0.05));

    // Mappings
    document.getElementById('btn-add-mapping').addEventListener('click', addMapping);
}

// ── PS5 Device List ───────────────────────────────────────────────────────────
async function loadPS5Devices() {
    try {
        const res = await fetch('/api/ps5/devices');
        const data = await res.json();

        const savedSection = document.getElementById('saved-devices-section');
        const newSection   = document.getElementById('new-ps5-section');
        const list         = document.getElementById('saved-devices-list');

        if (data.devices && data.devices.length > 0) {
            // Show saved devices
            list.innerHTML = '';
            data.devices.forEach(device => {
                const card = buildDeviceCard(device, data.username);
                list.appendChild(card);
            });
            savedSection.classList.remove('hidden');
            newSection.classList.add('hidden');
        } else {
            // No saved devices — show auth flow
            savedSection.classList.add('hidden');
            newSection.classList.remove('hidden');
        }
    } catch (err) {
        console.error('Failed to load PS5 devices:', err);
    }
}

function buildDeviceCard(device, username) {
    const card    = document.createElement('div');
    card.className  = 'device-card';
    card.dataset.mac = device.mac;

    // let so we can update after a save without stale-closure issues
    let currentIp = device.ip || '';
    const hasIp   = currentIp.length > 0;

    // Rows differ based on whether we already have a saved IP
    const ipRowHtml = hasIp
        ? `<span class="device-ip-static">${escHtml(currentIp)}</span>
           <a href="#" class="change-ip-link">Change IP</a>
           <input type="text" class="device-ip-input hidden" placeholder="192.168.0.33" value="${escHtml(currentIp)}">`
        : `<input type="text" class="device-ip-input" placeholder="192.168.0.33" value="">`;

    card.innerHTML = `
        <div class="device-info">
            <span class="device-name">${escHtml(device.nickname)}${username ? '<span class="device-username"> · ' + escHtml(username) + '</span>' : ''}</span>
            <span class="device-mac">${escHtml(device.mac)}</span>
        </div>
        <div class="device-connect-row">
            ${ipRowHtml}
            <button class="btn btn-success btn-sm btn-connect-device">Connect</button>
            <button class="btn btn-danger btn-sm btn-disconnect-device hidden">Disconnect</button>
            <span class="device-status-label"></span>
        </div>
    `;

    const ipInput      = card.querySelector('.device-ip-input');
    const ipStatic     = card.querySelector('.device-ip-static');
    const changeLink   = card.querySelector('.change-ip-link');
    const connectBtn   = card.querySelector('.btn-connect-device');
    const disconnectBtn = card.querySelector('.btn-disconnect-device');

    // Restore the static-IP display after editing
    function restoreStaticDisplay(ip) {
        if (ipStatic) {
            ipStatic.textContent   = ip;
            ipStatic.style.display = '';
        }
        if (changeLink) changeLink.style.display = '';
        ipInput.classList.add('hidden');
    }

    // Persist IP to server and update local reference
    function persistIp(ip) {
        const rawMac = device.mac.replace(/:/g, '');
        fetch(`/api/ps5/devices/${encodeURIComponent(rawMac)}/ip`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ ip }),
        }).catch(() => {});
        currentIp = ip;
    }

    if (changeLink) {
        changeLink.addEventListener('click', e => {
            e.preventDefault();
            // Show input for editing — button visibility is intentionally left unchanged
            // so Disconnect stays visible if a session is active.
            if (ipStatic) ipStatic.style.display = 'none';
            changeLink.style.display = 'none';
            ipInput.classList.remove('hidden');
            ipInput.focus();
            ipInput.select();
        });
    }

    connectBtn.addEventListener('click', () => {
        const ip = ipInput.value.trim();
        if (!ip) {
            showMessage('psn-message', 'Enter the PS5 IP address', 'error');
            return;
        }

        if (ip !== currentIp) persistIp(ip);

        // If a session is already active (Disconnect is visible), just save the IP
        // and restore the static display — do not attempt a second connection.
        if (!disconnectBtn.classList.contains('hidden')) {
            restoreStaticDisplay(ip);
            showMessage('psn-message', 'IP saved — takes effect on next connect', 'success');
            return;
        }

        connectToPS5(ip, card);
    });

    disconnectBtn.addEventListener('click', () => {
        disconnectPS5(card);
    });

    return card;
}

async function connectToPS5(ip, card) {
    const statusLabel   = card.querySelector('.device-status-label');
    const connectBtn    = card.querySelector('.btn-connect-device');
    const disconnectBtn = card.querySelector('.btn-disconnect-device');

    statusLabel.textContent = 'Connecting…';
    statusLabel.className   = 'device-status-label connecting';
    connectBtn.disabled     = true;

    try {
        const res  = await fetch('/api/remoteplay/connect', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ ps5_host: ip }),
        });
        const data = await res.json();

        if (data.success) {
            statusLabel.textContent = 'Connected';
            statusLabel.className   = 'device-status-label connected';
            connectBtn.classList.add('hidden');
            disconnectBtn.classList.remove('hidden');
            ps5Connected = true;
            showMessage('psn-message', `Connected to PS5 at ${ip}`, 'success');
        } else {
            statusLabel.textContent = 'Failed';
            statusLabel.className   = 'device-status-label failed';
            connectBtn.disabled     = false;
            showMessage('psn-message', `Error: ${data.error}`, 'error');
        }
    } catch (err) {
        statusLabel.textContent = 'Error';
        statusLabel.className   = 'device-status-label failed';
        connectBtn.disabled     = false;
        showMessage('psn-message', `Failed to connect: ${err.message}`, 'error');
    }
}

async function disconnectPS5(card) {
    const statusLabel   = card.querySelector('.device-status-label');
    const connectBtn    = card.querySelector('.btn-connect-device');
    const disconnectBtn = card.querySelector('.btn-disconnect-device');

    try {
        const res  = await fetch('/api/remoteplay/disconnect', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
        });
        const data = await res.json();

        if (data.success) {
            statusLabel.textContent = '';
            statusLabel.className   = 'device-status-label';
            connectBtn.disabled     = false;
            connectBtn.classList.remove('hidden');
            disconnectBtn.classList.add('hidden');
            ps5Connected = false;
            showMessage('psn-message', 'Disconnected from PS5', 'success');
        } else {
            showMessage('psn-message', `Error: ${data.error}`, 'error');
        }
    } catch (err) {
        showMessage('psn-message', `Failed to disconnect: ${err.message}`, 'error');
    }
}

// ── PSN Auth Flow ─────────────────────────────────────────────────────────────
async function startPSNLogin() {
    try {
        showMessage('psn-message', 'Starting PSN login…', 'info');
        const res  = await fetch('/api/psn/login', { method: 'POST', headers: { 'Content-Type': 'application/json' } });
        const data = await res.json();
        if (data.success) {
            document.getElementById('auth-url').value = data.authorization_url;
            document.getElementById('auth-url-section').classList.remove('hidden');
            document.getElementById('redirect-section').classList.remove('hidden');
            showMessage('psn-message', 'Visit the URL above, then paste the redirect URL', 'success');
        } else {
            showMessage('psn-message', `Error: ${data.error}`, 'error');
        }
    } catch (err) {
        showMessage('psn-message', `Failed: ${err.message}`, 'error');
    }
}

function copyAuthUrl() {
    document.getElementById('auth-url').select();
    document.execCommand('copy');
    showMessage('psn-message', 'URL copied!', 'success');
}

async function submitRedirect() {
    const redirectUrl = document.getElementById('redirect-url').value.trim();
    if (!redirectUrl) { showMessage('psn-message', 'Paste the redirect URL first', 'error'); return; }
    try {
        showMessage('psn-message', 'Processing authentication…', 'info');
        const res  = await fetch('/api/psn/callback', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ redirect_url: redirectUrl }),
        });
        const data = await res.json();
        if (data.success) {
            document.getElementById('redirect-section').classList.add('hidden');
            document.getElementById('pin-section').classList.remove('hidden');
            showMessage('psn-message', 'Authenticated! On PS5: Settings → Remote Play → Link Device → get PIN', 'success');
        } else {
            showMessage('psn-message', `Error: ${data.error}`, 'error');
        }
    } catch (err) {
        showMessage('psn-message', `Failed: ${err.message}`, 'error');
    }
}

async function submitPin() {
    const pin     = document.getElementById('pin-code').value.trim();
    const ps5Host = document.getElementById('ps5-host-pin').value.trim();
    if (!pin || pin.length !== 8) { showMessage('psn-message', 'Enter the 8-digit PIN', 'error'); return; }
    if (!ps5Host) { showMessage('psn-message', 'Enter the PS5 IP address', 'error'); return; }
    try {
        showMessage('psn-message', 'Registering device…', 'info');
        const res  = await fetch('/api/psn/pin', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ pin, ps5_host: ps5Host }),
        });
        const data = await res.json();
        if (data.success) {
            showMessage('psn-message', 'Registered! Reloading device list…', 'success');
            setTimeout(() => loadPS5Devices(), 800);
        } else {
            showMessage('psn-message', `Error: ${data.error}`, 'error');
        }
    } catch (err) {
        showMessage('psn-message', `Failed: ${err.message}`, 'error');
    }
}

// ── Paired Controllers ───────────────────────────────────────────────────
async function loadPairedControllers() {
    const list = document.getElementById('paired-controllers-list');
    try {
        const res  = await fetch('/api/bluetooth/paired');
        const data = await res.json();
        list.innerHTML = '';
        if (!data.devices || data.devices.length === 0) {
            list.innerHTML = '<p class="info-text">No paired DualSense controllers found.</p>';
            return;
        }
        data.devices.forEach(dev => list.appendChild(buildPairedControllerCard(dev)));
    } catch (err) {
        list.innerHTML = '<p class="info-text">Could not load paired devices.</p>';
        console.error('loadPairedControllers error:', err);
    }
}

function buildPairedControllerCard(dev) {
    const card = document.createElement('div');
    card.className = 'device-card paired-ctrl-card';
    card.dataset.mac = dev.mac;
    const nameEl = document.createElement('span');
    nameEl.className = 'device-name';
    nameEl.textContent = dev.name;
    const macEl = document.createElement('span');
    macEl.className = 'device-mac';
    macEl.textContent = dev.mac;
    const infoDiv = document.createElement('div');
    infoDiv.className = 'device-info';
    infoDiv.appendChild(nameEl);
    infoDiv.appendChild(macEl);
    const btn = document.createElement('button');
    btn.className = 'btn btn-success btn-sm btn-ctrl-connect' + (dev.connected ? ' hidden' : '');
    btn.textContent = 'Connect';
    const statusSpan = document.createElement('span');
    statusSpan.className = 'device-status-label' + (dev.connected ? ' connected' : '');
    statusSpan.textContent = dev.connected ? 'Connected' : '';
    const rowDiv = document.createElement('div');
    rowDiv.className = 'device-connect-row';
    rowDiv.appendChild(btn);
    rowDiv.appendChild(statusSpan);
    card.appendChild(infoDiv);
    card.appendChild(rowDiv);
    btn.addEventListener('click', () => connectPairedController(dev.mac, card));
    const grabBtn = document.createElement('button');
    grabBtn.className = 'btn btn-warning btn-sm btn-ctrl-grab' + (dev.connected ? ' hidden' : '');
    grabBtn.textContent = 'Grab';
    grabBtn.title = 'Click Grab, then press the PS button on the controller within 60 s';
    rowDiv.appendChild(grabBtn);
    grabBtn.addEventListener('click', () => grabController(dev.mac, card));
    return card;
}

async function connectPairedController(mac, card) {
    const btn    = card.querySelector('.btn-ctrl-connect');
    const status = card.querySelector('.device-status-label');
    btn.disabled       = true;
    status.textContent = 'Connecting…';
    status.className   = 'device-status-label connecting';
    try {
        const res  = await fetch('/api/bluetooth/connect', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ mac }),
        });
        const data = await res.json();
        if (data.success) {
            status.textContent = 'Connected';
            status.className   = 'device-status-label connected';
            btn.classList.add('hidden');
        } else {
            status.textContent = 'Failed';
            status.className   = 'device-status-label failed';
            btn.disabled       = false;
            showMessage('bt-message', 'Connect failed: ' + (data.error || 'unknown error'), 'error');
        }
    } catch (err) {
        status.textContent = 'Error';
        status.className   = 'device-status-label failed';
        btn.disabled       = false;
        showMessage('bt-message', 'Error: ' + err.message, 'error');
    }
}

async function grabController(mac, card) {
    const grabBtn = card.querySelector('.btn-ctrl-grab');
    const status  = card.querySelector('.device-status-label');
    grabBtn.disabled   = true;
    status.className   = 'device-status-label connecting';

    // Client-side attempt counter: ticks every 3s to match server delay
    const RETRY_DELAY = 3000;
    let attempt = 1;
    const TOTAL = 20;
    const updateLabel = () => {
        status.textContent = "Press PS on the controller\u2026 (" + attempt + "/" + TOTAL + ")";
    };
    updateLabel();
    const ticker = setInterval(() => {
        attempt = Math.min(attempt + 1, TOTAL);
        updateLabel();
    }, RETRY_DELAY);

    try {
        const res  = await fetch('/api/bluetooth/grab', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ mac }),
        });
        clearInterval(ticker);
        const data = await res.json();
        if (data.success) {
            status.textContent = 'Connected';
            status.className   = 'device-status-label connected';
            card.querySelector('.btn-ctrl-connect')?.classList.add('hidden');
            grabBtn.classList.add('hidden');
        } else {
            status.textContent = 'Grab failed';
            status.className   = 'device-status-label failed';
            grabBtn.disabled   = false;
            showMessage('bt-message', 'Grab failed: ' + (data.error || 'no connection') + '. Click Grab, then press the PS button on the controller within 60 s.', 'error');
        }
    } catch (err) {
        clearInterval(ticker);
        status.textContent = 'Error';
        status.className   = 'device-status-label failed';
        grabBtn.disabled   = false;
        showMessage('bt-message', 'Grab error: ' + err.message, 'error');
    }
}

// ── Bluetooth Pairing ────────────────────────────────────────────────────────
async function startBTScan() {
    document.getElementById('btn-bt-scan').classList.add('hidden');
    document.getElementById('btn-bt-stop').classList.remove('hidden');
    document.getElementById('bt-scan-spinner').classList.remove('hidden');
    document.getElementById('bt-scan-label').classList.remove('hidden');

    const devicesList = document.getElementById('bt-devices-list');
    devicesList.innerHTML = '';
    devicesList.classList.remove('hidden');

    try {
        await fetch('/api/bluetooth/scan/start', { method: 'POST' });
        // Poll for results every 1.5 seconds
        btScanInterval = setInterval(pollBTResults, 1500);
    } catch (err) {
        showMessage('bt-message', `Scan failed: ${err.message}`, 'error');
        resetBTScanUI();
    }
}

async function stopBTScan() {
    clearInterval(btScanInterval);
    btScanInterval = null;
    try {
        await fetch('/api/bluetooth/scan/stop', { method: 'POST' });
    } catch (_) {}
    resetBTScanUI();
    showMessage('bt-message', 'Scan stopped', 'info');
}

function resetBTScanUI() {
    document.getElementById('btn-bt-scan').classList.remove('hidden');
    document.getElementById('btn-bt-stop').classList.add('hidden');
    document.getElementById('bt-scan-spinner').classList.add('hidden');
    document.getElementById('bt-scan-label').classList.add('hidden');
}

async function pollBTResults() {
    try {
        const res  = await fetch('/api/bluetooth/scan/results');
        const data = await res.json();

        renderBTDevices(data.devices || []);

        if (!data.scanning) {
            // Scan ended naturally (15s timeout)
            clearInterval(btScanInterval);
            btScanInterval = null;
            resetBTScanUI();
            showMessage('bt-message',
                data.devices && data.devices.length > 0
                    ? `Found ${data.devices.length} device(s)`
                    : 'No devices found. Make sure the controller is in pairing mode.',
                data.devices && data.devices.length > 0 ? 'success' : 'info');
        }
    } catch (err) {
        console.error('BT poll error:', err);
    }
}

function renderBTDevices(devices) {
    const list = document.getElementById('bt-devices-list');
    // Track existing entries by MAC to avoid full re-render
    const existing = new Set(Array.from(list.querySelectorAll('.bt-device-row')).map(el => el.dataset.mac));

    devices.forEach(dev => {
        if (existing.has(dev.mac)) return; // already shown
        const row = document.createElement('div');
        row.className = 'bt-device-row';
        row.dataset.mac = dev.mac;
        row.innerHTML = `
            <div class="bt-device-info">
                <span class="bt-device-name">${escHtml(dev.name)}</span>
                <span class="bt-device-mac">${escHtml(dev.mac)}</span>
            </div>
            <button class="btn btn-primary btn-sm btn-bt-pair">Pair</button>
            <span class="bt-pair-status"></span>
        `;
        row.querySelector('.btn-bt-pair').addEventListener('click', () => pairBTDevice(dev.mac, row));
        list.appendChild(row);
    });
}

async function pairBTDevice(mac, row) {
    const btn        = row.querySelector('.btn-bt-pair');
    const statusSpan = row.querySelector('.bt-pair-status');

    btn.disabled         = true;
    statusSpan.textContent = 'Pairing…';
    statusSpan.className   = 'bt-pair-status pairing';

    // Stop scan first
    clearInterval(btScanInterval);
    btScanInterval = null;
    resetBTScanUI();

    try {
        const res  = await fetch('/api/bluetooth/pair', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ mac }),
        });
        const data = await res.json();

        if (data.success) {
            statusSpan.textContent = 'Paired!';
            statusSpan.className   = 'bt-pair-status paired';
            showMessage('bt-message', `${mac} paired. To connect it: click Grab, then press the PS button on the controller.`, 'success');
        } else {
            const detail = data.results
                ? Object.entries(data.results).map(([k, v]) => `${k}:${v ? '✓' : '✗'}`).join(' ')
                : data.error;
            statusSpan.textContent = 'Failed';
            statusSpan.className   = 'bt-pair-status failed';
            btn.disabled           = false;
            showMessage('bt-message', `Pairing failed — ${detail}`, 'error');
        }
    } catch (err) {
        statusSpan.textContent = 'Error';
        statusSpan.className   = 'bt-pair-status failed';
        btn.disabled           = false;
        showMessage('bt-message', `Error: ${err.message}`, 'error');
    }
}

// ── Status Polling ───────────────────────────────────────────────────────────
function startStatusPolling() {
    setInterval(updateStatus, 2000);
    updateStatus();
}

async function updateStatus() {
    try {
        const res    = await fetch('/api/status');
        const status = await res.json();

        setStatusIcon('status-psn-auth', status.psn_authenticated);
        setStatusIcon('status-ps5',      status.ps5_connected);
        setStatusIcon('status-camera',   status.camera_active);
        document.getElementById('status-fps').textContent = (status.fps || 0).toFixed(1);

        // Controller with name
        const ctrlEl = document.getElementById('status-controller');
        if (status.controller_connected) {
            ctrlEl.textContent = '✅';
            ctrlEl.title       = status.controller_name || 'Connected';
        } else {
            ctrlEl.textContent = '❌';
            ctrlEl.title       = '';
        }

        // Controller panel badge
        const badge = document.getElementById('controller-badge');
        const nameLabel = document.getElementById('controller-name-label');
        if (status.controller_connected) {
            badge.textContent = 'Connected';
            badge.className   = 'status-badge connected';
            nameLabel.textContent = status.controller_name || '';
        } else {
            badge.textContent = 'Not Connected';
            badge.className   = 'status-badge disconnected';
            nameLabel.textContent = '';
        }

        // Sync paired controller card badges with live OS connection state
        document.querySelectorAll('.paired-ctrl-card').forEach(card => {
            const btn    = card.querySelector('.btn-ctrl-connect');
            const slabel = card.querySelector('.device-status-label');
            // Only the card whose MAC is actually connected (was: every card
            // turned "Connected" when any controller was connected)
            const macs = status.controller_macs;
            const thisConnected = Array.isArray(macs)
                ? macs.includes((card.dataset.mac || '').toLowerCase())
                : status.controller_connected;
            if (thisConnected) {
                slabel.textContent = 'Connected';
                slabel.className   = 'device-status-label connected';
                if (btn) btn.classList.add('hidden');
            } else if (slabel.textContent === 'Connected') {
                slabel.textContent = '';
                slabel.className   = 'device-status-label';
                if (btn) { btn.classList.remove('hidden'); btn.disabled = false; }
            }
        });

        // Sync PS5 device card disconnect button visibility
        if (ps5Connected && !status.ps5_connected) {
            // Session dropped externally
            ps5Connected = false;
            document.querySelectorAll('.btn-disconnect-device').forEach(btn => {
                btn.classList.add('hidden');
            });
            document.querySelectorAll('.btn-connect-device').forEach(btn => {
                btn.classList.remove('hidden');
                btn.disabled = false;
            });
            document.querySelectorAll('.device-status-label').forEach(el => {
                el.textContent = 'Disconnected';
                el.className   = 'device-status-label failed';
            });
        }

    } catch (err) {
        console.error('Status poll error:', err);
    }
}

function setStatusIcon(id, active) {
    document.getElementById(id).textContent = active ? '✅' : '❌';
}

// ── Thresholds ───────────────────────────────────────────────────────────────
async function loadThresholds() {
    try {
        const res  = await fetch('/api/thresholds');
        const data = await res.json();
        if (data.delta_threshold !== undefined)
            document.getElementById('delta-value').textContent = data.delta_threshold.toFixed(2);
        if (data.raise_minimum !== undefined)
            document.getElementById('raise-value').textContent = data.raise_minimum.toFixed(2);
    } catch (err) {
        console.error('Failed to load thresholds:', err);
    }
}

async function adjustThreshold(which, step) {
    const DELTA_MIN = 0.01, DELTA_MAX = 0.20;
    const RAISE_MIN = 0.05, RAISE_MAX = 0.50;

    const deltaEl = document.getElementById('delta-value');
    const raiseEl = document.getElementById('raise-value');

    let curDelta = parseFloat(deltaEl.textContent);
    let curRaise = parseFloat(raiseEl.textContent);

    if (which === 'delta') {
        curDelta = Math.min(DELTA_MAX, Math.max(DELTA_MIN, Math.round((curDelta + step) * 100) / 100));
        deltaEl.textContent = curDelta.toFixed(2);
    } else {
        curRaise = Math.min(RAISE_MAX, Math.max(RAISE_MIN, Math.round((curRaise + step) * 100) / 100));
        raiseEl.textContent = curRaise.toFixed(2);
    }

    try {
        const res = await fetch('/api/thresholds', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ delta_threshold: curDelta, raise_minimum: curRaise }),
        });
        const data = await res.json();
        if (!data.success) showMessage('threshold-message', `Error: ${data.error}`, 'error');
    } catch (err) {
        showMessage('threshold-message', `Failed: ${err.message}`, 'error');
    }
}

// ── Gesture Mappings ──────────────────────────────────────────────────────────
async function loadMappings() {
    try {
        const res      = await fetch('/api/mappings');
        const mappings = await res.json();
        const list     = document.getElementById('mappings-list');
        list.innerHTML = '';

        if (Object.keys(mappings).length === 0) {
            list.innerHTML = '<li class="no-mappings">No active mappings</li>';
            return;
        }
        for (const [gesture, button] of Object.entries(mappings)) {
            const li = document.createElement('li');
            li.className = 'mapping-item';
            li.innerHTML = `
                <span class="mapping-text">${fmtGesture(gesture)} → ${escHtml(button)}</span>
                <button class="btn btn-small btn-danger" onclick="removeMapping('${escHtml(gesture)}')">Remove</button>
            `;
            list.appendChild(li);
        }
    } catch (err) {
        console.error('Failed to load mappings:', err);
    }
}

async function addMapping() {
    const gesture = document.getElementById('gesture-select').value;
    const button  = document.getElementById('button-select').value;
    try {
        showMessage('mapping-message', 'Adding mapping…', 'info');
        const res  = await fetch('/api/mappings', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ gesture_name: gesture, button }),
        });
        const data = await res.json();
        showMessage('mapping-message',
            data.success ? 'Mapping added!' : `Error: ${data.error}`,
            data.success ? 'success' : 'error');
        if (data.success) loadMappings();
    } catch (err) {
        showMessage('mapping-message', `Failed: ${err.message}`, 'error');
    }
}

async function removeMapping(gestureName) {
    try {
        showMessage('mapping-message', 'Removing…', 'info');
        const res  = await fetch('/api/mappings', {
            method: 'DELETE', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ gesture_name: gestureName }),
        });
        const data = await res.json();
        showMessage('mapping-message',
            data.success ? 'Mapping removed!' : `Error: ${data.error}`,
            data.success ? 'success' : 'error');
        if (data.success) loadMappings();
    } catch (err) {
        showMessage('mapping-message', `Failed: ${err.message}`, 'error');
    }
}

// ── Utilities ─────────────────────────────────────────────────────────────────
function showMessage(id, text, type) {
    const el = document.getElementById(id);
    el.textContent = text;
    el.className   = `message ${type}`;
    el.classList.remove('hidden');
    clearTimeout(el._hideTimer);
    el._hideTimer = setTimeout(() => el.classList.add('hidden'), 6000);
}

function fmtGesture(name) {
    return name.split('_').map(w => w.charAt(0).toUpperCase() + w.slice(1)).join(' ');
}

function escHtml(str) {
    return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
}

// ── System Restart ────────────────────────────────────────────────────────────
document.getElementById('btn-restart-system').addEventListener('click', async () => {
    if (!confirm('Restart PlayAble system?\n\nAll active sessions will be disconnected.')) return;

    const btn = document.getElementById('btn-restart-system');
    const msg = document.getElementById('restart-message');

    btn.disabled    = true;
    btn.textContent = 'Restarting…';
    msg.textContent = 'System is restarting — page will reload in 8 seconds…';
    msg.className   = 'message info';
    msg.classList.remove('hidden');

    try {
        await fetch('/api/system/restart', { method: 'POST' });
    } catch (_) {
        // Expected: server may die before the response arrives
    }

    setTimeout(() => location.reload(), 8000);
});

// ── QR Code Modal ────────────────────────────────────────────────────────────
(function () {
    const modal   = document.getElementById('qr-modal');
    const btnOpen = document.getElementById('btn-show-qr');
    const btnClose = document.getElementById('qr-modal-close');
    if (!modal || !btnOpen || !btnClose) return;

    // Use style.display directly — avoids conflict with .hidden { display:none !important }
    function openModal()  { modal.style.display = 'flex'; }
    function closeModal() { modal.style.display = 'none'; }

    btnOpen.addEventListener('click', openModal);
    btnClose.addEventListener('click', closeModal);

    // Click outside the modal box to dismiss
    modal.addEventListener('click', function (e) {
        if (e.target === modal) closeModal();
    });

    // Escape key to dismiss
    document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && modal.style.display !== 'none') closeModal();
    });
})();

// ── Network Status ────────────────────────────────────────────────────────────
(function () {
    async function updateNetworkStatus() {
        try {
            const r = await fetch('/api/network/status');
            const d = await r.json();
            const badge      = document.getElementById('network-badge');
            const ssidEl     = document.getElementById('network-ssid');
            const hotspotDiv = document.getElementById('network-hotspot-info');
            const wifiDiv    = document.getElementById('network-wifi-info');
            if (!badge) return;   // panel not present

            if (d.mode === 'hotspot') {
                badge.textContent = 'Hotspot';
                badge.className   = 'status-badge network-hotspot';
                if (ssidEl) ssidEl.textContent = d.ssid || '';
                const nameEl = document.getElementById('hotspot-ssid-name');
                if (nameEl) nameEl.textContent = d.ssid || '';
                if (hotspotDiv) hotspotDiv.classList.remove('hidden');
                if (wifiDiv)    wifiDiv.classList.add('hidden');
            } else if (d.mode === 'wifi') {
                badge.textContent = 'WiFi';
                badge.className   = 'status-badge network-wifi';
                if (ssidEl) ssidEl.textContent = d.ssid || '';
                if (hotspotDiv) hotspotDiv.classList.add('hidden');
                if (wifiDiv)    wifiDiv.classList.remove('hidden');
            } else {
                badge.textContent = 'Offline';
                badge.className   = 'status-badge disconnected';
                if (ssidEl) ssidEl.textContent = '';
                if (hotspotDiv) hotspotDiv.classList.add('hidden');
                if (wifiDiv)    wifiDiv.classList.add('hidden');
            }
        } catch (e) {
            // silently ignore — network panel is non-critical
        }
    }

    // Poll every 5 seconds (less aggressive than the main 2s status poll)
    setInterval(updateNetworkStatus, 5000);
    updateNetworkStatus();
})();

// ── USB Controller Detection ─────────────────────────────────────────────────
(function () {
    async function checkUSBStatus() {
        try {
            const r = await fetch('/api/bluetooth/usb_status');
            const d = await r.json();
            const row = document.getElementById('usb-badge-row');
            if (row) row.classList.toggle('hidden', !d.connected);
        } catch (e) { /* network error — ignore */ }
    }
    setInterval(checkUSBStatus, 5000);
    checkUSBStatus();
})();
