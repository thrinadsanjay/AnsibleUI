/**
 * vault-session.js — Global Vault Session Manager
 *
 * Centralises all vault unlock prompts across the entire app.
 * Passwords are cached in memory for the session and never persisted.
 * All vault password prompts go through window.vaultPromptUnlock().
 *
 * Public API (window.*):
 *   vaultPromptUnlock(name)          → Promise<string>  password (cached or prompted)
 *   vaultIsUnlocked(name)            → bool
 *   vaultGetSessionPassword(name)    → string | null
 *   vaultGetCachedData(name)         → {entries, notes} | null
 *   vaultSetSessionPassword(name,pw) → void  (manual cache — used after vault creation)
 *   vaultSetCachedData(name, data)   → void  (manual cache — used after vault creation)
 *   vaultClearSession(name?)         → void  (omit name to clear all)
 *
 * Requires: <div id="globalVaultUnlockModal"> in the DOM (added to base.html).
 * Auto-clears session after 30 min of inactivity.
 */
(function () {
    'use strict';

    const INACTIVITY_MS = 30 * 60 * 1000;   // 30 minutes

    const _pw   = new Map();   // vaultName → password (string)
    const _data = new Map();   // vaultName → {entries, notes}
    let   _timer = null;

    // ── Inactivity timer ─────────────────────────────────────────────────────

    function _bump() {
        clearTimeout(_timer);
        _timer = setTimeout(() => {
            _pw.clear();
            _data.clear();
            document.dispatchEvent(new CustomEvent('vault:timeout'));
        }, INACTIVITY_MS);
    }

    // ── Public session helpers ────────────────────────────────────────────────

    window.vaultIsUnlocked        = n  => _pw.has(n);
    window.vaultGetSessionPassword = n  => _pw.get(n) ?? null;
    window.vaultGetCachedData      = n  => _data.get(n) ?? null;

    window.vaultSetSessionPassword = (n, pw) => {
        _pw.set(n, pw);
        _bump();
    };

    window.vaultSetCachedData = (n, d) => {
        _data.set(n, d);
        _bump();
    };

    window.vaultClearSession = n => {
        if (n) { _pw.delete(n); _data.delete(n); }
        else   { _pw.clear();   _data.clear();   clearTimeout(_timer); }
    };

    // ── Core: vaultPromptUnlock ───────────────────────────────────────────────

    /**
     * Ensure vault `name` is unlocked.
     *
     * - If already in the session cache: resolves immediately.
     * - Otherwise: shows #globalVaultUnlockModal, validates the password against
     *   the API, caches on success, and resolves with the password.
     *
     * Rejects with Error('cancelled') if the user dismisses the modal.
     */
    window.vaultPromptUnlock = function (name) {
        // Already cached — return immediately
        if (_pw.has(name)) return Promise.resolve(_pw.get(name));

        return new Promise((resolve, reject) => {
            let _done = false;

            const modal     = document.getElementById('globalVaultUnlockModal');
            const nameEl    = modal.querySelector('#gvu-vault-name');
            const pwEl      = modal.querySelector('#gvu-password');
            const errEl     = modal.querySelector('#gvu-error');
            const unlockBtn = modal.querySelector('#gvu-unlock-btn');
            const eyeBtn    = modal.querySelector('#gvu-eye-btn');

            // ── Reset UI ──────────────────────────────────────────────────────
            nameEl.textContent  = name;
            pwEl.value          = '';
            pwEl.type           = 'password';
            errEl.classList.add('d-none');
            errEl.textContent   = '';
            unlockBtn.disabled  = false;
            unlockBtn.innerHTML = '<i class="bi bi-unlock me-1"></i>Unlock';
            if (eyeBtn) eyeBtn.querySelector('i').className = 'bi bi-eye';

            const bs = new bootstrap.Modal(modal, { backdrop: 'static', keyboard: false });

            // ── Unlock action ─────────────────────────────────────────────────
            async function doUnlock() {
                const pw = pwEl.value;
                if (!pw) { _err('Enter the vault password'); return; }

                unlockBtn.disabled  = true;
                unlockBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Unlocking…';
                errEl.classList.add('d-none');

                try {
                    const r = await fetch(`/api/vault/${encodeURIComponent(name)}/open`, {
                        method:  'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body:    JSON.stringify({ password: pw }),
                    });
                    const j = await r.json().catch(() => ({}));
                    if (!r.ok) throw new Error(j.detail || 'Invalid vault password');

                    // Cache credentials + vault data
                    _pw.set(name, pw);
                    _data.set(name, j);
                    _bump();

                    _done = true;
                    pwEl.value = '';
                    bs.hide();
                    resolve(pw);

                } catch (e) {
                    _err(e.message || 'Invalid vault password');
                    unlockBtn.disabled  = false;
                    unlockBtn.innerHTML = '<i class="bi bi-unlock me-1"></i>Unlock';
                }
            }

            // ── Helpers ───────────────────────────────────────────────────────
            function _err(msg) {
                errEl.textContent = msg;
                errEl.classList.remove('d-none');
            }

            function onKey(e) { if (e.key === 'Enter') doUnlock(); }

            function toggleEye() {
                pwEl.type = (pwEl.type === 'password') ? 'text' : 'password';
                if (eyeBtn) eyeBtn.querySelector('i').className =
                    (pwEl.type === 'password') ? 'bi bi-eye' : 'bi bi-eye-slash';
            }

            // ── Cleanup on modal close ────────────────────────────────────────
            function onHidden() {
                unlockBtn.removeEventListener('click', doUnlock);
                pwEl.removeEventListener('keydown', onKey);
                if (eyeBtn) eyeBtn.removeEventListener('click', toggleEye);
                pwEl.value = '';
                if (!_done) reject(new Error('cancelled'));
            }

            // ── Wire events ───────────────────────────────────────────────────
            modal.addEventListener('hidden.bs.modal', onHidden, { once: true });
            modal.addEventListener('shown.bs.modal',  () => pwEl.focus(), { once: true });
            unlockBtn.addEventListener('click', doUnlock);
            pwEl.addEventListener('keydown', onKey);
            if (eyeBtn) eyeBtn.addEventListener('click', toggleEye);

            bs.show();
        });
    };

})();
