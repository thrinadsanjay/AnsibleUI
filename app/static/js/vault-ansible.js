/**
 * Ansible Vault Manager JavaScript
 * 
 * Native ansible-vault format support:
 * - Vaults are standard YAML files encrypted with ansible-vault
 * - Same files can be edited with: ansible-vault edit <file> --ask-vault-pass
 * - Full CLI/UI interoperability
 */

'use strict';

// ── State ─────────────────────────────────────────────────────────────────────
let _currentVault   = null;   // name of currently selected vault
let _vaultPassword  = null;   // in-memory password (cleared on lock)
let _vaultContent   = '';     // YAML content
let _dirty          = false;  // unsaved changes flag
let _deleteTarget   = null;
let _chpwTarget     = null;
let _currentView    = 'table'; // 'table' or 'raw'
let _secrets        = [];     // parsed key-value pairs
let _comments       = [];     // preserved comment lines

// ── Bootstrap ─────────────────────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
    loadVaults();
    
    // Set up content change detection for raw editor
    const editor = document.getElementById('vault-content-editor');
    if (editor) {
        editor.addEventListener('input', () => {
            _markDirty();
            // Sync to table when switching views
            _vaultContent = editor.value;
        });
    }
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
             onclick="selectVault('${_esc(v.name)}')"
             ondblclick="selectVault('${_esc(v.name)}')">
            <div class="vault-item-info">
                <div class="vault-item-icon">
                    <i class="bi bi-file-earmark-lock2"></i>
                </div>
                <div>
                    <div class="vault-item-name">${_esc(v.name)}</div>
                    <div class="vault-item-meta">
                        ${_humanSize(v.size)}
                        ${v.location === 'remote' ? '<span class="badge bg-info bg-opacity-25 text-info ms-1">remote</span>' : ''}
                    </div>
                </div>
            </div>
            <div class="vault-item-menu dropdown">
                <button class="btn btn-sm btn-icon" data-bs-toggle="dropdown"
                        onclick="event.stopPropagation()" title="Options">
                    <i class="bi bi-three-dots-vertical"></i>
                </button>
                <ul class="dropdown-menu dropdown-menu-end">
                    <li><a class="dropdown-item" href="#"
                           onclick="event.preventDefault(); event.stopPropagation(); selectVault('${_esc(v.name)}')">
                        <i class="bi bi-unlock me-2"></i>Open
                    </a></li>
                    <li><a class="dropdown-item" href="#"
                           onclick="event.preventDefault(); event.stopPropagation(); openChangePassword('${_esc(v.name)}')">
                        <i class="bi bi-key me-2"></i>Change Password
                    </a></li>
                    <li><hr class="dropdown-divider"></li>
                    <li><a class="dropdown-item text-danger" href="#"
                           onclick="event.preventDefault(); event.stopPropagation(); openDeleteModal('${_esc(v.name)}')">
                        <i class="bi bi-trash me-2"></i>Delete
                    </a></li>
                </ul>
            </div>
        </div>
    `).join('');
}

// ── Select / Unlock ───────────────────────────────────────────────────────────

let _pendingUnlockVault = null;

async function selectVault(name) {
    // If same vault is already unlocked, just re-show
    if (name === _currentVault && _vaultPassword) {
        _showEditor();
        return;
    }

    // If there are unsaved changes, warn
    if (_dirty && _currentVault && !confirm('You have unsaved changes. Discard and switch vault?')) {
        return;
    }

    _lockVaultState();
    _currentVault = name;
    _highlightVault(name);

    // Show unlock modal instead of prompt
    _pendingUnlockVault = name;
    document.getElementById('unlock-vault-name').textContent = name;
    document.getElementById('unlock-vault-password').value = '';
    document.getElementById('unlock-vault-error').classList.add('d-none');
    
    const modal = new bootstrap.Modal(document.getElementById('unlockVaultModal'));
    modal.show();
    
    // Focus password input when modal opens
    document.getElementById('unlockVaultModal').addEventListener('shown.bs.modal', function handler() {
        document.getElementById('unlock-vault-password').focus();
        this.removeEventListener('shown.bs.modal', handler);
    });
    
    // Handle Enter key in password field
    document.getElementById('unlock-vault-password').onkeydown = (e) => {
        if (e.key === 'Enter') {
            e.preventDefault();
            unlockVaultWithPassword();
        }
    };
    
    // Handle modal dismiss (cancel)
    document.getElementById('unlockVaultModal').addEventListener('hidden.bs.modal', function handler() {
        if (_pendingUnlockVault && !_vaultPassword) {
            _currentVault = null;
            _highlightVault(null);
            _showWelcome();
            _pendingUnlockVault = null;
        }
        this.removeEventListener('hidden.bs.modal', handler);
    });
}

async function unlockVaultWithPassword() {
    const name = _pendingUnlockVault;
    const pw = document.getElementById('unlock-vault-password').value;
    const errEl = document.getElementById('unlock-vault-error');
    
    if (!pw) {
        errEl.textContent = 'Password is required';
        errEl.classList.remove('d-none');
        return;
    }

    // Disable button while loading
    const btn = document.getElementById('unlock-vault-btn');
    const originalText = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Unlocking...';

    try {
        const resp = await _fetch(`/api/vault/${encodeURIComponent(name)}/open`, {
            method:  'POST',
            headers: {'Content-Type': 'application/json'},
            body:    JSON.stringify({password: pw}),
        });
        
        _vaultPassword = pw;
        _vaultContent = resp.content || '';
        _dirty = false;
        _pendingUnlockVault = null;
        
        // Close modal
        bootstrap.Modal.getInstance(document.getElementById('unlockVaultModal')).hide();
        
        _showEditor();
        showToast(`Vault "${name}" unlocked`, 'success');
    } catch (e) {
        if (e.message.includes('403') || e.message.includes('password')) {
            errEl.textContent = 'Invalid vault password';
        } else {
            errEl.textContent = `Failed to open vault: ${e.message}`;
        }
        errEl.classList.remove('d-none');
    } finally {
        btn.disabled = false;
        btn.innerHTML = originalText;
    }
}

function _showEditor() {
    document.getElementById('vault-welcome').classList.add('d-none');
    document.getElementById('vault-editor-panel').classList.remove('d-none');
    document.getElementById('editor-vault-name').textContent = _currentVault;
    document.getElementById('vault-content-editor').value = _vaultContent;
    
    // Parse YAML into table
    _parseYamlToTable(_vaultContent);
    _renderSecretsTable();
    
    // Show table view by default
    _currentView = 'table';
    _updateViewTabs();
    
    // Reset save button state
    const saveBtn = document.getElementById('save-vault-btn');
    saveBtn.classList.remove('btn-warning');
    saveBtn.classList.add('btn-success');
    
    // Clear messages
    document.getElementById('save-error').classList.add('d-none');
    document.getElementById('save-success').classList.add('d-none');
}

function _showWelcome() {
    document.getElementById('vault-welcome').classList.remove('d-none');
    document.getElementById('vault-editor-panel').classList.add('d-none');
}

function _highlightVault(name) {
    document.querySelectorAll('.vault-item').forEach(el => {
        el.classList.toggle('active', el.id === `vi-${name}`);
    });
}

function _lockVaultState() {
    _vaultPassword = null;
    _vaultContent = '';
    _dirty = false;
    _secrets = [];
    _comments = [];
}

function lockVault() {
    if (_dirty && !confirm('You have unsaved changes. Lock anyway?')) {
        return;
    }
    _lockVaultState();
    _currentVault = null;
    _highlightVault(null);
    _showWelcome();
    showToast('Vault locked', 'info');
}

// ── View Switching ────────────────────────────────────────────────────────────

function switchView(view) {
    if (view === _currentView) return;
    
    // Sync data between views
    if (_currentView === 'table' && view === 'raw') {
        // Table → Raw: rebuild YAML from table
        _syncTableToYaml();
        document.getElementById('vault-content-editor').value = _vaultContent;
    } else if (_currentView === 'raw' && view === 'table') {
        // Raw → Table: parse YAML into table
        _vaultContent = document.getElementById('vault-content-editor').value;
        _parseYamlToTable(_vaultContent);
        _renderSecretsTable();
    }
    
    _currentView = view;
    _updateViewTabs();
}

function _updateViewTabs() {
    // Update tab active states
    document.getElementById('tab-table').classList.toggle('active', _currentView === 'table');
    document.getElementById('tab-raw').classList.toggle('active', _currentView === 'raw');
    
    // Show/hide views
    document.getElementById('view-table').classList.toggle('d-none', _currentView !== 'table');
    document.getElementById('view-raw').classList.toggle('d-none', _currentView !== 'raw');
}

// ── YAML ↔ Table Parsing ──────────────────────────────────────────────────────

function _parseYamlToTable(yaml) {
    _secrets = [];
    _comments = [];
    
    const lines = yaml.split('\n');
    for (const line of lines) {
        const trimmed = line.trim();
        
        // Skip empty lines and document markers
        if (!trimmed || trimmed === '---' || trimmed === '...') {
            _comments.push(line);
            continue;
        }
        
        // Check if it's a comment
        if (trimmed.startsWith('#')) {
            _comments.push(line);
            continue;
        }
        
        // Try to parse as key: value
        const match = line.match(/^(\s*)([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$/);
        if (match) {
            const indent = match[1];
            const key = match[2];
            let value = match[3];
            
            // Handle quoted values
            if ((value.startsWith('"') && value.endsWith('"')) ||
                (value.startsWith("'") && value.endsWith("'"))) {
                value = value.slice(1, -1);
            }
            
            // Skip nested structures (multiline, lists, dicts) - keep in comments
            if (value === '|' || value === '>' || value === '|-' || value === '>-' || 
                value.startsWith('[') || value.startsWith('{')) {
                _comments.push(line);
                continue;
            }
            
            _secrets.push({ key, value, indent });
        } else {
            // Keep other lines (like multiline continuation) in comments
            _comments.push(line);
        }
    }
}

function _syncTableToYaml() {
    // Rebuild YAML: comments first, then secrets
    let yaml = '';
    
    // Add document start if not in comments
    const hasDocStart = _comments.some(c => c.trim() === '---');
    if (!hasDocStart) {
        yaml = '---\n';
    }
    
    // Add preserved comments
    for (const comment of _comments) {
        yaml += comment + '\n';
    }
    
    // Add secrets
    for (const secret of _secrets) {
        if (!secret.key || !secret.key.trim()) continue;
        
        const key = secret.key.trim();
        let value = secret.value || '';
        
        // Quote values that need it
        if (value.includes(':') || value.includes('#') || 
            value.includes('\n') || value.includes("'") ||
            value.startsWith(' ') || value.endsWith(' ') ||
            value === '' || /^[0-9.]+$/.test(value) ||
            ['true', 'false', 'yes', 'no', 'null', 'on', 'off'].includes(value.toLowerCase())) {
            // Use double quotes and escape internal quotes
            value = '"' + value.replace(/"/g, '\\"') + '"';
        }
        
        yaml += `${key}: ${value}\n`;
    }
    
    _vaultContent = yaml;
}

function _renderSecretsTable() {
    const tbody = document.getElementById('secrets-table-body');
    const noSecretsMsg = document.getElementById('no-secrets-msg');
    
    if (_secrets.length === 0) {
        tbody.innerHTML = '';
        noSecretsMsg.classList.remove('d-none');
        return;
    }
    
    noSecretsMsg.classList.add('d-none');
    
    tbody.innerHTML = _secrets.map((s, idx) => `
        <tr data-idx="${idx}">
            <td>
                <input type="text" class="secret-key-input" value="${_esc(s.key)}"
                       onchange="updateSecret(${idx}, 'key', this.value)"
                       oninput="_markDirty()"
                       placeholder="variable_name">
            </td>
            <td>
                <div class="input-group input-group-sm">
                    <input type="password" class="secret-value-input form-control" 
                           value="${_esc(s.value)}"
                           onchange="updateSecret(${idx}, 'value', this.value)"
                           oninput="_markDirty()"
                           placeholder="secret value">
                    <button class="btn btn-outline-secondary" type="button"
                            onclick="toggleSecretVis(this)">
                        <i class="bi bi-eye"></i>
                    </button>
                </div>
            </td>
            <td class="text-center">
                <button class="btn-remove-secret" onclick="removeSecret(${idx})" title="Remove">
                    <i class="bi bi-trash"></i>
                </button>
            </td>
        </tr>
    `).join('');
}

function addSecretRow() {
    _secrets.push({ key: '', value: '', indent: '' });
    _renderSecretsTable();
    _markDirty();
    
    // Focus the new key input
    const inputs = document.querySelectorAll('.secret-key-input');
    if (inputs.length) {
        inputs[inputs.length - 1].focus();
    }
}

function updateSecret(idx, field, value) {
    if (_secrets[idx]) {
        _secrets[idx][field] = value;
        _markDirty();
    }
}

function removeSecret(idx) {
    _secrets.splice(idx, 1);
    _renderSecretsTable();
    _markDirty();
}

function toggleSecretVis(btn) {
    const input = btn.parentElement.querySelector('input');
    const icon = btn.querySelector('i');
    if (input.type === 'password') {
        input.type = 'text';
        icon.className = 'bi bi-eye-slash';
    } else {
        input.type = 'password';
        icon.className = 'bi bi-eye';
    }
}

function _markDirty() {
    _dirty = true;
    document.getElementById('save-vault-btn').classList.add('btn-warning');
    document.getElementById('save-vault-btn').classList.remove('btn-success');
}

// ── Save vault ────────────────────────────────────────────────────────────────

async function saveVault() {
    if (!_currentVault || !_vaultPassword) {
        showToast('No vault is open', 'error');
        return;
    }

    // Sync from current view
    if (_currentView === 'table') {
        _syncTableToYaml();
    } else {
        _vaultContent = document.getElementById('vault-content-editor').value;
    }
    
    const content = _vaultContent;
    
    // Basic YAML validation
    if (!content.trim()) {
        showToast('Vault content cannot be empty', 'error');
        return;
    }

    try {
        await _fetch(`/api/vault/${encodeURIComponent(_currentVault)}/save`, {
            method:  'POST',
            headers: {'Content-Type': 'application/json'},
            body:    JSON.stringify({
                password: _vaultPassword,
                content: content
            }),
        });
        
        _vaultContent = content;
        _dirty = false;
        
        // Update raw editor if visible
        document.getElementById('vault-content-editor').value = content;
        
        const saveBtn = document.getElementById('save-vault-btn');
        saveBtn.classList.remove('btn-warning');
        saveBtn.classList.add('btn-success');
        
        document.getElementById('save-error').classList.add('d-none');
        document.getElementById('save-success').classList.remove('d-none');
        setTimeout(() => {
            document.getElementById('save-success').classList.add('d-none');
        }, 3000);
        
        showToast('Vault saved successfully', 'success');
    } catch (e) {
        document.getElementById('save-error').textContent = e.message;
        document.getElementById('save-error').classList.remove('d-none');
        showToast(`Failed to save vault: ${e.message}`, 'error');
    }
}

// ── Create vault ──────────────────────────────────────────────────────────────

function openCreateModal() {
    document.getElementById('create-vault-name').value = '';
    document.getElementById('create-vault-password').value = '';
    document.getElementById('create-vault-confirm').value = '';
    document.getElementById('create-vault-content').value = 
`---
# Ansible Vault - Add your secret variables here
# This file is encrypted with ansible-vault format
# You can also edit it with: ansible-vault edit <file> --ask-vault-pass

# Example variables:
# db_password: mysecretpassword
# api_key: abc-123-xyz-789
# ssh_private_key: |
#   -----BEGIN RSA PRIVATE KEY-----
#   ...
#   -----END RSA PRIVATE KEY-----
`;
    document.getElementById('create-vault-error').classList.add('d-none');
    new bootstrap.Modal(document.getElementById('createVaultModal')).show();
}

async function createVault() {
    const name    = document.getElementById('create-vault-name').value.trim();
    const pw      = document.getElementById('create-vault-password').value;
    const confirm = document.getElementById('create-vault-confirm').value;
    const content = document.getElementById('create-vault-content').value;
    const errEl   = document.getElementById('create-vault-error');

    if (!name) {
        errEl.textContent = 'Vault name is required';
        errEl.classList.remove('d-none');
        return;
    }
    if (!/^[A-Za-z0-9_\-]+$/.test(name)) {
        errEl.textContent = 'Vault name can only contain letters, numbers, hyphens and underscores';
        errEl.classList.remove('d-none');
        return;
    }
    if (!pw) {
        errEl.textContent = 'Password is required';
        errEl.classList.remove('d-none');
        return;
    }
    if (pw !== confirm) {
        errEl.textContent = 'Passwords do not match';
        errEl.classList.remove('d-none');
        return;
    }

    try {
        await _fetch('/api/vault/create', {
            method:  'POST',
            headers: {'Content-Type': 'application/json'},
            body:    JSON.stringify({name, password: pw, content}),
        });
        bootstrap.Modal.getInstance(document.getElementById('createVaultModal')).hide();
        showToast(`Vault "${name}" created`, 'success');
        loadVaults();
        
        // Auto-open the new vault
        _currentVault = name;
        _vaultPassword = pw;
        _vaultContent = content;
        _dirty = false;
        _showEditor();
        _highlightVault(name);
    } catch (e) {
        errEl.textContent = e.message;
        errEl.classList.remove('d-none');
    }
}

function genVaultPassword() {
    // Generate a strong password
    const chars = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789!@#$%^&*';
    let pw = '';
    for (let i = 0; i < 24; i++) {
        pw += chars.charAt(Math.floor(Math.random() * chars.length));
    }
    document.getElementById('create-vault-password').value = pw;
    document.getElementById('create-vault-password').type = 'text';
    document.getElementById('create-vault-confirm').value = pw;
}

// ── Delete vault ──────────────────────────────────────────────────────────────

function openDeleteModal(name) {
    _deleteTarget = name;
    document.getElementById('del-vault-name').textContent = name;
    document.getElementById('del-vault-error').classList.add('d-none');
    new bootstrap.Modal(document.getElementById('deleteVaultModal')).show();
}

async function deleteVault() {
    if (!_deleteTarget) return;
    const errEl = document.getElementById('del-vault-error');

    try {
        await _fetch(`/api/vault/${encodeURIComponent(_deleteTarget)}`, {method: 'DELETE'});
        bootstrap.Modal.getInstance(document.getElementById('deleteVaultModal')).hide();
        showToast(`Vault "${_deleteTarget}" deleted`, 'success');
        
        if (_currentVault === _deleteTarget) {
            _lockVaultState();
            _currentVault = null;
            _showWelcome();
        }
        _deleteTarget = null;
        loadVaults();
    } catch (e) {
        errEl.textContent = e.message;
        errEl.classList.remove('d-none');
    }
}

// ── Change password ───────────────────────────────────────────────────────────

function openChangePassword(name) {
    _chpwTarget = name;
    document.getElementById('chpw-vault-name').textContent = name;
    document.getElementById('chpw-old').value = '';
    document.getElementById('chpw-new').value = '';
    document.getElementById('chpw-confirm').value = '';
    document.getElementById('chpw-error').classList.add('d-none');
    new bootstrap.Modal(document.getElementById('changePasswordModal')).show();
}

async function changeVaultPassword() {
    if (!_chpwTarget) return;
    
    const oldPw   = document.getElementById('chpw-old').value;
    const newPw   = document.getElementById('chpw-new').value;
    const confirm = document.getElementById('chpw-confirm').value;
    const errEl   = document.getElementById('chpw-error');

    if (!oldPw || !newPw) {
        errEl.textContent = 'Both passwords are required';
        errEl.classList.remove('d-none');
        return;
    }
    if (newPw !== confirm) {
        errEl.textContent = 'New passwords do not match';
        errEl.classList.remove('d-none');
        return;
    }

    try {
        await _fetch(`/api/vault/${encodeURIComponent(_chpwTarget)}/change-password`, {
            method:  'POST',
            headers: {'Content-Type': 'application/json'},
            body:    JSON.stringify({old_password: oldPw, new_password: newPw}),
        });
        bootstrap.Modal.getInstance(document.getElementById('changePasswordModal')).hide();
        showToast(`Password changed for vault "${_chpwTarget}"`, 'success');
        
        // If this vault is currently open, update the cached password
        if (_currentVault === _chpwTarget) {
            _vaultPassword = newPw;
        }
        _chpwTarget = null;
    } catch (e) {
        errEl.textContent = e.message;
        errEl.classList.remove('d-none');
    }
}

function genPasswordInto(id) {
    const chars = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789!@#$%^&*';
    let pw = '';
    for (let i = 0; i < 24; i++) {
        pw += chars.charAt(Math.floor(Math.random() * chars.length));
    }
    document.getElementById(id).value = pw;
    document.getElementById(id).type = 'text';
}

// ── Utilities ─────────────────────────────────────────────────────────────────

function togglePwVis(inputId, btn) {
    const inp = document.getElementById(inputId);
    const icon = btn.querySelector('i');
    if (inp.type === 'password') {
        inp.type = 'text';
        icon.className = 'bi bi-eye-slash';
    } else {
        inp.type = 'password';
        icon.className = 'bi bi-eye';
    }
}

async function _fetch(url, opts = {}) {
    const resp = await fetch(url, opts);
    if (!resp.ok) {
        let msg = `HTTP ${resp.status}`;
        try {
            const data = await resp.json();
            msg = data.detail || msg;
        } catch {}
        throw new Error(msg);
    }
    return resp.json();
}

function _esc(s) {
    if (s == null) return '';
    return String(s)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function _humanSize(bytes) {
    if (bytes < 1024) return bytes + ' B';
    if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB';
    return (bytes / (1024 * 1024)).toFixed(1) + ' MB';
}
