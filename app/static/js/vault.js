/**
 * Vault Manager JavaScript
 * Security:  vault passwords are NEVER stored in JS variables longer than needed.
 *            Values are wiped from the DOM when the vault is locked.
 */

'use strict';

// ── State ─────────────────────────────────────────────────────────────────────
let _currentVault   = null;   // name of currently selected vault
let _vaultPassword  = null;   // in-memory password (cleared on lock)
let _entries        = [];     // [{key, value, type, description}] — in memory only
let _dirty          = false;  // unsaved changes flag
let _deleteTarget   = null;
let _chpwTarget     = null;

const SECRET_TYPES = ['password', 'text', 'token', 'json', 'key'];

// ── Bootstrap ─────────────────────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
    loadVaults();
});

// Auto-lock vault page when the global session expires (30 min inactivity)
document.addEventListener('vault:timeout', () => {
    if (_currentVault) {
        _lockVaultState();
        _currentVault = null;
        _highlightVault(null);
        _showWelcome();
        loadVaults();
    }
    showToast('Vault session expired — all vaults locked', 'warning');
});

// ── Vault list ────────────────────────────────────────────────────────────────
async function loadVaults() {
    try {
        const vaults = await _fetch('/api/vault/');
        _renderVaultList(vaults);
    } catch (e) {
        showToast('Failed to load vaults', 'error');
    }
}

function _renderVaultList(vaults) {
    const list  = document.getElementById('vault-list');
    const empty = document.getElementById('vault-list-empty');

    if (!vaults.length) {
        list.innerHTML = '';
        empty.classList.remove('d-none');
        return;
    }
    empty.classList.add('d-none');

    list.innerHTML = vaults.map(v => `
        <div class="vault-item ${v.name === _currentVault ? 'active' : ''}"
             id="vi-${_esc(v.name)}"
             onclick="selectVault(${JSON.stringify(v.name)})"
             ondblclick="selectVault(${JSON.stringify(v.name)})">
            <div class="vault-item-info">
                <div class="vault-item-icon"><i class="bi bi-safe2"></i></div>
                <div>
                    <div class="vault-item-name">${_esc(v.name)}</div>
                    <div class="vault-item-meta">${_humanSize(v.size)}</div>
                </div>
            </div>
            <div class="vault-item-menu dropdown">
                <button class="btn btn-sm btn-icon" data-bs-toggle="dropdown"
                        onclick="event.stopPropagation()" title="Options">
                    <i class="bi bi-three-dots-vertical"></i>
                </button>
                <ul class="dropdown-menu dropdown-menu-end">
                    <li><a class="dropdown-item" href="#"
                           onclick="event.preventDefault(); event.stopPropagation(); selectVault(${JSON.stringify(v.name)})">
                        <i class="bi bi-unlock me-2"></i>Open
                    </a></li>
                    <li><a class="dropdown-item" href="#"
                           onclick="event.preventDefault(); event.stopPropagation(); openChangePassword(${JSON.stringify(v.name)})">
                        <i class="bi bi-key me-2"></i>Change Password
                    </a></li>
                    <li><hr class="dropdown-divider"></li>
                    <li><a class="dropdown-item text-danger" href="#"
                           onclick="event.preventDefault(); event.stopPropagation(); openDeleteModal(${JSON.stringify(v.name)})">
                        <i class="bi bi-trash me-2"></i>Delete
                    </a></li>
                </ul>
            </div>
        </div>
    `).join('');
}

// ── Select / Unlock ───────────────────────────────────────────────────────────

/** Single-click or double-click: unlock via global modal and show secrets. */
async function selectVault(name) {
    // If same vault is already unlocked, just re-show secrets panel
    if (name === _currentVault && _vaultPassword) {
        _showSecrets();
        return;
    }

    // If there are unsaved changes, warn
    if (_dirty && _currentVault && !confirm('You have unsaved changes. Discard and switch vault?')) {
        return;
    }

    _lockVaultState();
    _currentVault = name;
    _highlightVault(name);

    // Check if already cached in session (e.g. just created)
    const cached = window.vaultGetCachedData ? window.vaultGetCachedData(name) : null;
    const cachedPw = window.vaultGetSessionPassword ? window.vaultGetSessionPassword(name) : null;
    if (cached && cachedPw) {
        _vaultPassword = cachedPw;
        _entries       = cached.entries || [];
        _dirty         = false;
        document.getElementById('vault-notes').value = cached.notes || '';
        _showSecrets();
        return;
    }

    // Prompt unlock via global modal
    try {
        const pw = await window.vaultPromptUnlock(name);
        _vaultPassword = pw;

        // The global modal already fetched & cached the vault data
        const data = window.vaultGetCachedData ? window.vaultGetCachedData(name) : null;
        if (data) {
            _entries = data.entries || [];
            document.getElementById('vault-notes').value = data.notes || '';
        } else {
            // Fallback: fetch manually
            const resp = await _fetch(`/api/vault/${encodeURIComponent(name)}/open`, {
                method:  'POST',
                headers: {'Content-Type': 'application/json'},
                body:    JSON.stringify({password: pw}),
            });
            _entries = resp.entries || [];
            document.getElementById('vault-notes').value = resp.notes || '';
        }
        _dirty = false;
        _showSecrets();
    } catch (e) {
        // User cancelled the modal — go back to welcome
        _currentVault = null;
        _highlightVault(null);
        _showWelcome();
    }
}

// unlockVault() and _showUnlockError() removed — unlock now handled by
// the global vaultPromptUnlock() modal in vault-session.js

// ── Secrets panel ─────────────────────────────────────────────────────────────
function _showSecrets() {
    document.getElementById('vault-welcome').classList.add('d-none');
    document.getElementById('vault-secrets').classList.remove('d-none');
    document.getElementById('secrets-vault-name').textContent = _currentVault;
    // Clear any stale save messages
    document.getElementById('save-error').classList.add('d-none');
    document.getElementById('save-success').classList.add('d-none');
    _renderEntries();
}

function _renderEntries() {
    const tbody = document.getElementById('secrets-tbody');
    const empty = document.getElementById('secrets-empty');

    if (!_entries.length) {
        tbody.innerHTML = '';
        empty.classList.remove('d-none');
        return;
    }
    empty.classList.add('d-none');

    tbody.innerHTML = _entries.map((e, i) => _entryRowHTML(e, i)).join('');
}

function _entryRowHTML(e, i) {
    const isMasked = (e.type === 'password' || e.type === 'key' || e.type === 'token');
    const displayVal = isMasked ? '••••••••' : _esc(e.value);
    return `
    <tr id="entry-row-${i}">
        <td class="fw-medium small">${_esc(e.key)}</td>
        <td><span class="type-badge ${_esc(e.type)}">${_esc(e.type)}</span></td>
        <td class="secret-value-cell">
            <div class="secret-value-display ${isMasked ? 'masked' : ''}" id="val-display-${i}">
                <span class="secret-text" id="val-text-${i}">${displayVal}</span>
                <button class="btn-toggle-vis" onclick="toggleEntryVis(${i})" title="Toggle visibility">
                    <i class="bi bi-eye${isMasked ? '' : '-slash'}" id="val-eye-${i}"></i>
                </button>
            </div>
        </td>
        <td class="small text-muted">${_esc(e.description)}</td>
        <td class="text-center">
            <button class="btn btn-xs btn-outline-secondary me-1" onclick="editEntry(${i})" title="Edit">
                <i class="bi bi-pencil"></i>
            </button>
            <button class="btn btn-xs btn-outline-danger" onclick="deleteEntry(${i})" title="Delete">
                <i class="bi bi-trash"></i>
            </button>
        </td>
    </tr>`;
}

// Toggle single value visibility
function toggleEntryVis(i) {
    const e    = _entries[i];
    const disp = document.getElementById(`val-display-${i}`);
    const txt  = document.getElementById(`val-text-${i}`);
    const eye  = document.getElementById(`val-eye-${i}`);

    if (disp.classList.contains('masked')) {
        disp.classList.remove('masked');
        txt.textContent = e.value;
        eye.className   = 'bi bi-eye-slash';
    } else {
        disp.classList.add('masked');
        txt.textContent = '••••••••';
        eye.className   = 'bi bi-eye';
    }
}

// ── Add / Edit / Delete entries ───────────────────────────────────────────────
function addEntry() {
    _entries.push({key: '', value: '', type: 'password', description: ''});
    _dirty = true;
    _renderEntries();
    // Open inline edit for the new row
    editEntry(_entries.length - 1);
}

function editEntry(i) {
    const e    = _entries[i];
    const row  = document.getElementById(`entry-row-${i}`);
    if (!row) return;

    const isLargeType = (e.type === 'json' || e.type === 'key');

    row.outerHTML = `
    <tr id="entry-row-${i}" class="entry-edit-row">
        <td>
            <input type="text" class="form-control form-control-sm" id="edit-key-${i}"
                   value="${_esc(e.key)}" placeholder="Key name">
        </td>
        <td>
            <select class="form-select form-select-sm" id="edit-type-${i}"
                    onchange="onEditTypeChange(${i})">
                ${SECRET_TYPES.map(t =>
                    `<option value="${t}" ${e.type===t?'selected':''}>${t}</option>`
                ).join('')}
            </select>
        </td>
        <td colspan="2">
            <div id="edit-value-wrap-${i}">
                ${_valueInputHTML(i, e.type, e.value)}
            </div>
            <input type="text" class="form-control form-control-sm mt-2" id="edit-desc-${i}"
                   value="${_esc(e.description)}" placeholder="Description (optional)">
        </td>
        <td class="text-center">
            <button class="btn btn-xs btn-success me-1" onclick="saveEntry(${i})" title="Save row">
                <i class="bi bi-check-lg"></i>
            </button>
            <button class="btn btn-xs btn-outline-secondary" onclick="_renderEntries()" title="Cancel">
                <i class="bi bi-x-lg"></i>
            </button>
        </td>
    </tr>`;
}

function _valueInputHTML(i, type, value) {
    if (type === 'json' || type === 'key') {
        return `<textarea class="form-control form-control-sm font-monospace" id="edit-val-${i}"
                          rows="3" placeholder="${type === 'json' ? 'JSON value' : 'Private key (PEM)'}">${_esc(value)}</textarea>`;
    }
    const inputType = (type === 'password' || type === 'token') ? 'password' : 'text';
    return `<div class="input-group input-group-sm">
        <input type="${inputType}" class="form-control font-monospace" id="edit-val-${i}"
               value="${_esc(value)}" placeholder="Secret value" autocomplete="off">
        <button class="btn btn-outline-secondary" onclick="togglePwVis('edit-val-${i}', this)" type="button">
            <i class="bi bi-eye${inputType==='password'?'':'-slash'}"></i>
        </button>
    </div>`;
}

function onEditTypeChange(i) {
    const type = document.getElementById(`edit-type-${i}`).value;
    const cur  = document.getElementById(`edit-val-${i}`)?.value || '';
    document.getElementById(`edit-value-wrap-${i}`).innerHTML = _valueInputHTML(i, type, cur);
}

function saveEntry(i) {
    const key   = document.getElementById(`edit-key-${i}`)?.value.trim();
    const type  = document.getElementById(`edit-type-${i}`)?.value;
    const val   = document.getElementById(`edit-val-${i}`)?.value;
    const desc  = document.getElementById(`edit-desc-${i}`)?.value.trim() || '';

    if (!key) { showToast('Key name is required', 'warning'); return; }
    // Check for duplicate keys (excluding current index)
    if (_entries.some((e, idx) => idx !== i && e.key === key)) {
        showToast(`Duplicate key: "${key}"`, 'warning');
        return;
    }

    _entries[i] = {key, value: val, type, description: desc};
    _dirty = true;
    _renderEntries();
}

function deleteEntry(i) {
    _entries.splice(i, 1);
    _dirty = true;
    _renderEntries();
}

// ── Save vault ────────────────────────────────────────────────────────────────
async function saveVault() {
    const btn     = document.getElementById('save-vault-btn');
    const errEl   = document.getElementById('save-error');
    const okEl    = document.getElementById('save-success');
    errEl.classList.add('d-none');
    okEl.classList.add('d-none');

    // Validate: no empty keys
    for (const e of _entries) {
        if (!e.key) { _showSaveError('One or more entries have an empty key'); return; }
    }

    btn.disabled = true;
    btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Saving…';

    try {
        await _fetch(`/api/vault/${encodeURIComponent(_currentVault)}/save`, {
            method:  'POST',
            headers: {'Content-Type': 'application/json'},
            body:    JSON.stringify({
                password: _vaultPassword,
                entries:  _entries,
                notes:    document.getElementById('vault-notes').value,
            }),
        });
        _dirty = false;
        okEl.classList.remove('d-none');
        setTimeout(() => okEl.classList.add('d-none'), 3000);
        await loadVaults();
    } catch (e) {
        _showSaveError(e.message || 'Save failed');
    } finally {
        btn.disabled = false;
        btn.innerHTML = '<i class="bi bi-floppy me-1"></i>Save';
    }
}

function _showSaveError(msg) {
    const el = document.getElementById('save-error');
    el.textContent = msg;
    el.classList.remove('d-none');
}

// ── Lock vault ────────────────────────────────────────────────────────────────
function lockVault() {
    if (_dirty && !confirm('You have unsaved changes. Lock anyway?')) return;
    // Clear from session cache so next open re-prompts
    if (_currentVault && typeof window.vaultClearSession === 'function') {
        window.vaultClearSession(_currentVault);
    }
    _lockVaultState();
    _currentVault = null;
    _highlightVault(null);
    _showWelcome();
    showToast('Vault locked', 'info');
}

function _lockVaultState() {
    _vaultPassword = null;
    _entries       = [];
    _dirty         = false;
}

function _showWelcome() {
    document.getElementById('vault-welcome').classList.remove('d-none');
    document.getElementById('vault-secrets').classList.add('d-none');
    // Clear stale messages
    document.getElementById('save-error').classList.add('d-none');
    document.getElementById('save-success').classList.add('d-none');
}

// ── Create vault ──────────────────────────────────────────────────────────────
function openCreateModal() {
    document.getElementById('create-vault-name').value    = '';
    document.getElementById('create-vault-password').value= '';
    document.getElementById('create-vault-confirm').value = '';
    document.getElementById('create-vault-notes').value   = '';
    document.getElementById('create-vault-error').classList.add('d-none');
    genVaultPassword();   // auto-fill a strong password
    new bootstrap.Modal(document.getElementById('createVaultModal')).show();
}

async function genVaultPassword() {
    try {
        const data = await _fetch('/api/vault/generate-password');
        document.getElementById('create-vault-password').value = data.password;
        // Show it so the user can copy it before dismissing
        const el = document.getElementById('create-vault-password');
        el.type = 'text';
    } catch {}
}

async function createVault() {
    const name    = document.getElementById('create-vault-name').value.trim();
    const pw      = document.getElementById('create-vault-password').value;
    const confirm = document.getElementById('create-vault-confirm').value;
    const notes   = document.getElementById('create-vault-notes').value;
    const errEl   = document.getElementById('create-vault-error');
    errEl.classList.add('d-none');

    if (!name)         { _showCreateError('Vault name is required'); return; }
    if (!pw)           { _showCreateError('Password is required'); return; }
    if (pw !== confirm){ _showCreateError('Passwords do not match'); return; }

    const btn = document.getElementById('create-vault-btn');
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Creating…';

    try {
        await _fetch('/api/vault/create', {
            method:  'POST',
            headers: {'Content-Type': 'application/json'},
            body:    JSON.stringify({name, password: pw, notes}),
        });
        // Pre-populate session so selectVault opens directly to secrets (no re-prompt)
        if (typeof window.vaultSetSessionPassword === 'function') window.vaultSetSessionPassword(name, pw);
        if (typeof window.vaultSetCachedData === 'function') window.vaultSetCachedData(name, {entries: [], notes});
        bootstrap.Modal.getInstance(document.getElementById('createVaultModal')).hide();
        showToast(`Vault "${name}" created`, 'success');
        await loadVaults();
        selectVault(name);
    } catch (e) {
        _showCreateError(e.message || 'Create failed');
    } finally {
        btn.disabled = false;
        btn.innerHTML = '<i class="bi bi-safe2 me-1"></i>Create Vault';
    }
}

function _showCreateError(msg) {
    const el = document.getElementById('create-vault-error');
    el.textContent = msg;
    el.classList.remove('d-none');
}

// ── Change password ───────────────────────────────────────────────────────────
function openChangePassword(name) {
    _chpwTarget = name;
    document.getElementById('chpw-vault-name').textContent = name;
    document.getElementById('chpw-old').value     = '';
    document.getElementById('chpw-new').value     = '';
    document.getElementById('chpw-confirm').value = '';
    document.getElementById('chpw-error').classList.add('d-none');
    new bootstrap.Modal(document.getElementById('changePasswordModal')).show();
}

async function genPasswordInto(id) {
    try {
        const data = await _fetch('/api/vault/generate-password');
        const el   = document.getElementById(id);
        el.value   = data.password;
        el.type    = 'text';
    } catch {}
}

async function changeVaultPassword() {
    const old     = document.getElementById('chpw-old').value;
    const nw      = document.getElementById('chpw-new').value;
    const confirm = document.getElementById('chpw-confirm').value;
    const errEl   = document.getElementById('chpw-error');
    errEl.classList.add('d-none');

    if (!old)         { _showChpwError('Enter current password'); return; }
    if (!nw)          { _showChpwError('Enter new password'); return; }
    if (nw !== confirm){ _showChpwError('Passwords do not match'); return; }

    try {
        await _fetch(`/api/vault/${encodeURIComponent(_chpwTarget)}/change-password`, {
            method:  'POST',
            headers: {'Content-Type': 'application/json'},
            body:    JSON.stringify({old_password: old, new_password: nw}),
        });
        // Clear session cache so next open uses new password
        if (typeof window.vaultClearSession === 'function') {
            window.vaultClearSession(_chpwTarget);
        }
        if (_chpwTarget === _currentVault) {
            _lockVaultState();
            _currentVault = null;
            _highlightVault(null);
            _showWelcome();
        }
        bootstrap.Modal.getInstance(document.getElementById('changePasswordModal')).hide();
        showToast('Password changed — please re-unlock the vault', 'success');
    } catch (e) {
        _showChpwError(e.message || 'Failed to change password');
    }
}

function _showChpwError(msg) {
    const el = document.getElementById('chpw-error');
    el.textContent = msg;
    el.classList.remove('d-none');
}

// ── Delete vault ──────────────────────────────────────────────────────────────
function openDeleteModal(name) {
    _deleteTarget = name;
    document.getElementById('del-vault-name').textContent = name;
    document.getElementById('del-vault-error').classList.add('d-none');
    new bootstrap.Modal(document.getElementById('deleteVaultModal')).show();
}

async function deleteVault() {
    try {
        await _fetch(`/api/vault/${encodeURIComponent(_deleteTarget)}`, {method: 'DELETE'});
        bootstrap.Modal.getInstance(document.getElementById('deleteVaultModal')).hide();
        showToast(`Vault "${_deleteTarget}" deleted`, 'success');
        if (_deleteTarget === _currentVault) {
            _currentVault = null;
            _lockVaultState();
            _showWelcome();
        }
        await loadVaults();
    } catch (e) {
        const errEl = document.getElementById('del-vault-error');
        errEl.textContent = e.message || 'Delete failed';
        errEl.classList.remove('d-none');
    }
}

// ── Utility ───────────────────────────────────────────────────────────────────
function togglePwVis(inputId, btn) {
    const el = document.getElementById(inputId);
    if (!el) return;
    if (el.type === 'password') {
        el.type = 'text';
        btn.querySelector('i').className = 'bi bi-eye-slash';
    } else {
        el.type = 'password';
        btn.querySelector('i').className = 'bi bi-eye';
    }
}

function _highlightVault(name) {
    document.querySelectorAll('.vault-item').forEach(el => el.classList.remove('active'));
    if (name) {
        const item = document.getElementById(`vi-${name}`);
        if (item) item.classList.add('active');
    }
}

function _esc(s) {
    return String(s ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function _humanSize(b) {
    if (b < 1024)    return b + ' B';
    if (b < 1048576) return (b/1024).toFixed(1) + ' KB';
    return (b/1048576).toFixed(1) + ' MB';
}

async function _fetch(url, opts = {}) {
    const r = await fetch(url, opts);
    const ct = r.headers.get('content-type') || '';
    if (!r.ok) {
        let msg = `HTTP ${r.status}`;
        try {
            const j = await r.json();
            msg = j.detail || msg;
        } catch {}
        throw new Error(msg);
    }
    if (ct.includes('application/json')) return r.json();
    return r.text();
}

// ─────────────────────────────────────────────────────────────────────────────
// Exposed helpers for playbook page vault-field integration
// ─────────────────────────────────────────────────────────────────────────────

/**
 * Fetch key metadata (no values) for vault selector on playbook page.
 * Returns [{key, type, description}] or throws.
 */
window.vaultListKeys = async function(vaultName, password) {
    return await _fetch(`/api/vault/${encodeURIComponent(vaultName)}/keys`, {
        method:  'POST',
        headers: {'Content-Type': 'application/json'},
        body:    JSON.stringify({password}),
    });
};

/**
 * Fetch single key value from a vault (used by executor for SSH injection).
 */
window.vaultGetKey = async function(vaultName, password, key) {
    const data = await _fetch(`/api/vault/${encodeURIComponent(vaultName)}/get-variable`, {
        method:  'POST',
        headers: {'Content-Type': 'application/json'},
        body:    JSON.stringify({password, variable: key}),
    });
    return data.value;
};
