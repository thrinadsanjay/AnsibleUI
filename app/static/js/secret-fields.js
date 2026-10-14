/**
 * Key and password fields of the run form (templates/components/playbook/_variable_field.html).
 *
 *   public_key / private_key   Saved (Settings → Credentials & Files) · Upload · Paste
 *   password                   Type · Vault
 *
 * The secret itself is not put into the form variables. SecretFields.collect()
 * replaces these fields with references that the server resolves at run time
 * (core/secret_refs.py), so saved private keys and vault passwords never come
 * back to the browser. Each field's hidden/visible input carries a marker
 * ("__sk__") while a source is chosen, so required checks and show/hide rules
 * keep working.
 */
(function () {
    'use strict';

    const MARK = '__sk__';
    const MAX = 64 * 1024;
    const PUB_RE = /^(ssh-(rsa|ed25519|dss)|ecdsa-sha2-nistp\d+|sk-(ssh|ecdsa)-\S+)\s+[A-Za-z0-9+/=]+/;
    const esc = v => String(v ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    const state = new Map();        // var → { kind, mode, saved, inline, inlineName, vault, key, password }
    let catalog = null;

    // ── helpers ───────────────────────────────────────────────────────────
    function checkKey(text, kind) {
        const t = String(text || '').trim();
        if (!t) return 'empty';
        if (kind === 'private_key') return t.includes('PRIVATE KEY-----') ? '' : 'That is not a private key (expected -----BEGIN … PRIVATE KEY-----)';
        if (t.includes('PRIVATE KEY-----')) return 'This is a private key — use a public key here';
        return PUB_RE.test(t) || t.startsWith('-----BEGIN PUBLIC KEY-----') ? '' : 'That is not a public key (expected ssh-ed25519 / ssh-rsa / ecdsa-…)';
    }
    function describePublic(text) {
        const p = String(text).trim().split(/\s+/);
        return p.length > 1 ? `${p[0]} …${p[1].slice(-12)}${p[2] ? ' · ' + p.slice(2).join(' ') : ''}` : '';
    }
    function fieldEl(v) { return document.querySelector(`.vf-field[data-var-name="${CSS.escape(v)}"]`); }

    function setMarker(v, on) {
        const input = document.getElementById(`var-${v}`);
        if (!input) return;
        const val = on ? MARK : '';
        if (input.value !== val) {
            input.value = val;
            input.dispatchEvent(new Event('input', { bubbles: true }));
            input.dispatchEvent(new Event('change', { bubbles: true }));
        }
    }

    function status(v, html, tone = '') {
        const el = fieldEl(v)?.querySelector('.sk-status');
        if (!el) return;
        el.className = `sk-status${tone ? ' sk-' + tone : ''}`;
        el.innerHTML = html || '';
    }

    function setMode(v, mode) {
        const st = state.get(v);
        const f = fieldEl(v);
        if (!st || !f) return;
        st.mode = mode;
        f.querySelectorAll('[data-sk-mode]').forEach(b => {
            const on = b.dataset.skMode === mode;
            b.classList.toggle('active', on);
            b.setAttribute('aria-checked', String(on));
        });
        if (st.kind === 'password') {
            const input = document.getElementById(`var-${v}`);
            const vault = f.querySelector('.sk-pw-vault');
            input.hidden = mode === 'vault';
            vault.hidden = mode !== 'vault';
            if (mode === 'vault') { st.typed = input.value === MARK ? st.typed : input.value; loadVaults(v); refreshPassword(v); }
            else { input.value = st.typed || ''; input.dispatchEvent(new Event('input', { bubbles: true })); }
            return;
        }
        f.querySelectorAll('[data-sk-pane]').forEach(p => { p.hidden = p.dataset.skPane !== mode; });
        if (mode === 'saved') loadCatalog().then(() => fillSaved(v));
        refreshKey(v);
    }

    // ── keys ──────────────────────────────────────────────────────────────
    async function loadCatalog() {
        if (catalog) return catalog;
        try {
            const r = await fetch('/api/secrets/keys');
            catalog = r.ok ? (await r.json()).keys : [];
        } catch { catalog = []; }
        return catalog;
    }

    function fillSaved(v) {
        const st = state.get(v);
        const sel = fieldEl(v)?.querySelector('.sk-saved');
        if (!sel || !catalog) return;
        const want = st.kind === 'private_key' ? 'private-key' : 'public-key';
        const keys = catalog.filter(k => k.kind === want);
        if (!keys.length) {
            sel.innerHTML = `<option value="">No saved ${want.replace('-', ' ')}s — add one in Settings → Credentials &amp; Files, or use Upload / Paste</option>`;
            sel.disabled = true;
            return;
        }
        sel.disabled = false;
        const groups = {};
        keys.forEach(k => { (groups[k.root_label] = groups[k.root_label] || []).push(k); });
        sel.innerHTML = '<option value="">Choose a saved key…</option>' + Object.entries(groups).map(([g, ks]) =>
            `<optgroup label="${esc(g)}">${ks.map(k => `<option value="${esc(k.id)}">${esc(k.path)}${k.comment ? ' — ' + esc(k.comment) : ''}</option>`).join('')}</optgroup>`).join('');
        sel.value = st.saved || '';
    }

    function refreshKey(v) {
        const st = state.get(v);
        if (st.mode === 'saved') {
            const k = (catalog || []).find(x => x.id === st.saved);
            setMarker(v, !!k);
            status(v, k ? `<i class="bi bi-check-circle"></i>${esc(k.root_label)} · <code>${esc(k.path)}</code>${k.fingerprint ? ` · <span class="sk-fp">${esc(k.fingerprint)}</span>` : ''}` : '', 'ok');
            return;
        }
        const text = st.inline || '';
        const problem = text ? checkKey(text, st.kind) : '';
        setMarker(v, !!text && !problem);
        if (!text) { status(v, st.mode === 'upload' ? '' : ''); return; }
        if (problem) { status(v, `<i class="bi bi-x-circle"></i>${esc(problem)}`, 'bad'); return; }
        status(v, `<i class="bi bi-check-circle"></i>${st.inlineName ? `<code>${esc(st.inlineName)}</code> · ` : ''}${st.kind === 'private_key'
            ? 'private key loaded — used for this run only, never shown or saved' : esc(describePublic(text))}`, 'ok');
    }

    async function readFile(v, file) {
        const st = state.get(v);
        if (!file) return;
        if (file.size > MAX) { status(v, '<i class="bi bi-x-circle"></i>The file is larger than 64 KB', 'bad'); return; }
        st.inline = (await file.text()).replace(/\r\n/g, '\n');
        st.inlineName = file.name;
        refreshKey(v);
    }

    // ── passwords from a vault ────────────────────────────────────────────
    let vaultList = null;
    async function loadVaults(v) {
        const sel = fieldEl(v)?.querySelector('.sk-vault');
        if (!sel || sel.dataset.loaded) return;
        try {
            vaultList = vaultList || await fetch('/api/vault/').then(r => r.json());
        } catch { vaultList = []; }
        sel.innerHTML = vaultList.length ? '<option value="">Vault…</option>' + vaultList.map(x => `<option value="${esc(x.name)}">${esc(x.name)}</option>`).join('')
            : '<option value="">No vaults yet — create one under Vaults</option>';
        sel.disabled = !vaultList.length;
        sel.dataset.loaded = '1';
    }

    async function chooseVault(v, name) {
        const st = state.get(v);
        const keySel = fieldEl(v).querySelector('.sk-vault-key');
        st.vault = name; st.key = ''; st.password = '';
        keySel.innerHTML = '<option value="">Secret…</option>'; keySel.disabled = true;
        refreshPassword(v);
        if (!name) return;
        try {
            const pw = await window.vaultPromptUnlock(name);
            const r = await fetch(`/api/vault/${encodeURIComponent(name)}/keys`, {
                method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ password: pw }),
            });
            if (!r.ok) throw new Error('Wrong vault password');
            const keys = await r.json();
            st.password = pw;
            keySel.innerHTML = '<option value="">Secret…</option>' + keys.map(k => `<option value="${esc(k.key)}">${esc(k.key)}</option>`).join('');
            keySel.disabled = false;
            keySel.focus();
        } catch (e) {
            if (e.message !== 'cancelled') window.showToast?.(e.message || 'Could not open the vault', 'error');
            fieldEl(v).querySelector('.sk-vault').value = '';
            st.vault = '';
        }
        refreshPassword(v);
    }

    function refreshPassword(v) {
        const st = state.get(v);
        if (st.mode !== 'vault') return;
        setMarker(v, !!(st.vault && st.key && st.password));
    }

    // ── wiring ────────────────────────────────────────────────────────────
    function init() {
        document.querySelectorAll('.sk-field').forEach(box => {
            const v = box.dataset.skVar;
            const st = { kind: box.dataset.skKind, mode: 'saved', saved: '', inline: '', inlineName: '' };
            state.set(v, st);
            const ta = box.querySelector('.sk-text');
            if (ta.value.trim()) st.inline = ta.value.trim();
            const f = fieldEl(v);
            f.querySelectorAll('[data-sk-mode]').forEach(b => b.addEventListener('click', () => setMode(v, b.dataset.skMode)));
            box.querySelector('.sk-saved').addEventListener('change', e => { st.saved = e.target.value; refreshKey(v); });
            box.querySelector('.sk-file').addEventListener('change', e => readFile(v, e.target.files[0]));
            const drop = box.querySelector('.sk-drop');
            drop.addEventListener('dragover', e => { e.preventDefault(); drop.classList.add('is-over'); });
            drop.addEventListener('dragleave', () => drop.classList.remove('is-over'));
            drop.addEventListener('drop', e => { e.preventDefault(); drop.classList.remove('is-over'); readFile(v, e.dataTransfer.files[0]); });
            ta.addEventListener('input', () => { st.inline = ta.value; st.inlineName = ''; refreshKey(v); });
            setMode(v, box.dataset.skDefault === 'paste' ? 'paste' : 'saved');
        });
        document.querySelectorAll('.sk-pw').forEach(box => {
            const v = box.dataset.skVar;
            state.set(v, { kind: 'password', mode: 'type', typed: '' });
            const f = fieldEl(v);
            f.querySelectorAll('[data-sk-mode]').forEach(b => b.addEventListener('click', () => setMode(v, b.dataset.skMode)));
            box.querySelector('.sk-vault').addEventListener('change', e => chooseVault(v, e.target.value));
            box.querySelector('.sk-vault-key').addEventListener('change', e => { state.get(v).key = e.target.value; refreshPassword(v); });
        });
    }

    /**
     * Take the secret fields out of *variables* and return references for them.
     * Resolves to { variables, refs } or null (after showing an error) when a
     * chosen key is invalid. opts.schedule: only saved keys are allowed.
     */
    async function collect(variables, opts = {}) {
        const vars = { ...variables };
        const refs = {};
        for (const [v, st] of state) {
            const marker = document.getElementById(`var-${v}`);
            if (!marker || marker.disabled) { if (st.kind !== 'password') delete vars[v]; continue; }   // hidden by a rule
            if (st.kind === 'password') {
                if (st.mode !== 'vault') continue;                       // typed: a normal variable
                delete vars[v];
                if (!(st.vault && st.key && st.password)) continue;
                if (opts.schedule) { window.showToast?.(`${v}: schedules can't use vault passwords — type it or use a saved key`, 'error'); return null; }
                refs[v] = { source: 'vault', vault: st.vault, key: st.key, password: st.password, kind: 'password' };
                continue;
            }
            delete vars[v];
            if (st.mode === 'saved') {
                if (st.saved) refs[v] = { source: 'store', id: st.saved, kind: st.kind };
            } else if (st.inline && st.inline.trim()) {
                const problem = checkKey(st.inline, st.kind);
                if (problem) { window.showToast?.(`${v}: ${problem}`, 'error'); return null; }
                if (opts.schedule) { window.showToast?.(`${v}: schedules can only use saved keys`, 'error'); return null; }
                refs[v] = { source: 'inline', content: st.inline, kind: st.kind };
            }
        }
        return { variables: vars, refs: Object.keys(refs).length ? refs : null };
    }

    window.SecretFields = { init, collect, _state: state };
    document.addEventListener('DOMContentLoaded', init);
})();
