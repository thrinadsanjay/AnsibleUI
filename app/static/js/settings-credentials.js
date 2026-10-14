/**
 * Settings → Credentials & Files
 * File browser over the allow-listed storage roots of /api/admin/credentials
 * plus the OCI guided setup.
 */
(function () {
    'use strict';
    const { esc, api, fmtBytes, fmtDate, setBusy, confirmDialog, promptDialog } = window.AdminUI;

    const NAME_RE = /^[A-Za-z0-9@][A-Za-z0-9._@+=,-]{0,127}$/;
    const NAME_MSG = "Use letters, digits and . _ - @ + = , (must not start with '.')";
    const KIND_LABELS = {
        'private-key': 'Private key', 'public-key': 'Public key', certificate: 'Certificate', 'oci-config': 'OCI config',
        config: 'Config', text: 'Text', binary: 'Binary', directory: 'Folder', symlink: 'Symlink', special: 'Special',
    };

    let loaded = false;
    let roots = [];
    let rootId = null;
    let cwd = '';
    let entries = [];
    const privilegeOk = new Set();   // privileged roots confirmed during this page view
    let editor = null;               // { path, etag, isNew, revealed, kind }
    const $ = id => document.getElementById(id);
    const root = () => roots.find(r => r.id === rootId) || {};
    const join = (...parts) => parts.filter(Boolean).join('/');

    async function init() {
        if (loaded) return;
        loaded = true;
        $('cred-refresh-btn').addEventListener('click', () => listDir(true));
        $('cred-upload-btn').addEventListener('click', () => $('cred-upload-input').click());
        $('cred-upload-input').addEventListener('change', onUploadChosen);
        $('cred-newfile-btn').addEventListener('click', () => openEditor(null));
        $('cred-newdir-btn').addEventListener('click', newFolder);
        $('cred-table-body').addEventListener('click', onRowAction);
        $('cred-editor-save').addEventListener('click', saveEditor);
        $('cred-editor-reveal').addEventListener('click', revealInEditor);
        $('oci-wizard-open').addEventListener('click', () => OciWizard.open());
        await loadRoots();
        loadPlaybookConfig();
    }

    // ── Roots / listing ───────────────────────────────────────────────────
    async function loadRoots() {
        try {
            roots = (await api('/api/admin/credentials/roots')).roots;
        } catch (e) {
            $('cred-roots').innerHTML = `<div class="list-group-item text-danger small">${esc(e.message)}</div>`;
            return;
        }
        $('cred-roots').innerHTML = roots.map(r => `
            <button type="button" class="list-group-item list-group-item-action" data-root="${esc(r.id)}">
              <div class="d-flex align-items-center gap-2">
                <i class="bi ${r.privileged ? 'bi-shield-lock' : 'bi-safe2'}"></i>
                <span class="fw-medium">${esc(r.label)}</span>
                ${r.privileged ? '<span class="badge bg-warning-subtle text-warning-emphasis adm-badge ms-auto">privileged</span>' : ''}
              </div>
              <div class="cred-root-path adm-mono">${esc(r.path)}</div>
              ${r.read_only_reason ? `<div class="small text-warning mt-1"><i class="bi bi-lock me-1"></i>read-only</div>` : ''}
            </button>`).join('');
        $('cred-roots').querySelectorAll('[data-root]').forEach(b => b.addEventListener('click', () => selectRoot(b.dataset.root)));
        selectRoot(rootId || roots[0]?.id);
    }

    function selectRoot(id) {
        if (!id) return;
        rootId = id;
        cwd = '';
        $('cred-roots').querySelectorAll('[data-root]').forEach(b => {
            b.classList.toggle('is-selected', b.dataset.root === id);
            b.setAttribute('aria-current', b.dataset.root === id ? 'true' : 'false');
        });
        const r = root();
        let banner = '';
        if (r.read_only_reason) {
            banner = `<div class="alert alert-warning rounded-0 border-start-0 border-end-0 small mb-0">
              <i class="bi bi-lock me-1"></i><strong>Read-only:</strong> ${esc(r.read_only_reason)}.
              Store new credentials in the <em>Application secret store</em>, or make this mount writable (see docs/ADMIN_FEATURES.md).</div>`;
        } else if (r.privileged) {
            banner = `<div class="alert alert-light rounded-0 border-start-0 border-end-0 small mb-0">
              <i class="bi bi-shield-lock me-1"></i>${esc(r.description)} Changes here require an explicit confirmation.</div>`;
        }
        $('cred-root-banner').innerHTML = banner;
        const ro = !!r.read_only_reason;
        ['cred-upload-btn', 'cred-newfile-btn', 'cred-newdir-btn'].forEach(b => { $(b).disabled = ro; });
        listDir();
    }

    async function listDir(notify) {
        renderBreadcrumb();
        $('cred-table-body').innerHTML = '<tr><td colspan="7" class="adm-empty"><span class="spinner-border spinner-border-sm me-2"></span>Loading…</td></tr>';
        try {
            const res = await api(`/api/admin/credentials/list?root=${encodeURIComponent(rootId)}&path=${encodeURIComponent(cwd)}`);
            entries = res.entries;
            renderTable(res.exists);
            if (notify) showToast('File list refreshed', 'success');
        } catch (e) {
            $('cred-table-body').innerHTML = `<tr><td colspan="7" class="adm-empty text-danger"><i class="bi bi-exclamation-triangle"></i>${esc(e.message)}</td></tr>`;
        }
    }

    function renderBreadcrumb() {
        const parts = cwd ? cwd.split('/') : [];
        const crumbs = [`<li class="breadcrumb-item"><a href="#" data-path="">${esc(root().path || rootId)}</a></li>`];
        parts.forEach((p, i) => {
            const path = parts.slice(0, i + 1).join('/');
            crumbs.push(i === parts.length - 1
                ? `<li class="breadcrumb-item active" aria-current="page">${esc(p)}</li>`
                : `<li class="breadcrumb-item"><a href="#" data-path="${esc(path)}">${esc(p)}</a></li>`);
        });
        $('cred-breadcrumb').innerHTML = crumbs.join('');
        $('cred-breadcrumb').querySelectorAll('a[data-path]').forEach(a => a.addEventListener('click', ev => {
            ev.preventDefault();
            cwd = a.dataset.path;
            listDir();
        }));
    }

    function renderTable(exists) {
        if (!entries.length) {
            const msg = exists === false ? 'This location does not exist yet — it is created with mode 0700 on the first upload.' : 'This folder is empty';
            $('cred-table-body').innerHTML = `<tr><td colspan="7" class="adm-empty"><i class="bi bi-folder2-open"></i>${esc(msg)}</td></tr>`;
            return;
        }
        const ro = !!root().read_only_reason;
        $('cred-table-body').innerHTML = entries.map((e, i) => {
            const icon = e.type === 'dir' ? 'bi-folder-fill text-warning' : e.type === 'symlink' ? 'bi-link-45deg'
                : e.kind === 'private-key' ? 'bi-key-fill text-danger' : e.kind === 'certificate' ? 'bi-patch-check'
                : e.kind === 'oci-config' ? 'bi-cloud' : 'bi-file-earmark-text';
            const name = e.type === 'dir'
                ? `<a href="#" data-act="open" data-i="${i}" class="fw-medium text-decoration-none text-truncate">${esc(e.name)}</a>`
                : `<span class="fw-medium text-truncate">${esc(e.name)}</span>`;
            const warn = e.warning ? `<i class="bi bi-exclamation-triangle-fill cred-warning ms-1" title="${esc(e.warning)}"></i>` : '';
            const btn = (act, ic, title, cls = 'btn-outline-secondary') =>
                `<button class="btn btn-xs ${cls} ms-1" data-act="${act}" data-i="${i}" title="${title}"><i class="bi ${ic}"></i></button>`;
            let actions = '';
            if (e.type === 'file') {
                actions += btn('edit', e.sensitive ? 'bi-shield-lock' : 'bi-pencil', e.sensitive ? 'View (masked) / edit' : 'View / edit');
                actions += btn('download', 'bi-download', 'Download');
            }
            if (!ro && e.type !== 'symlink' && e.type !== 'other') {
                actions += btn('chmod', 'bi-sliders', 'Permissions');
                actions += btn('rename', 'bi-input-cursor-text', 'Rename');
                actions += btn('delete', 'bi-trash', 'Delete', 'btn-outline-danger');
            }
            return `<tr>
              <td class="cred-name-cell"><div class="d-flex align-items-center gap-2" title="${esc(e.name)}"><i class="bi ${icon}"></i>${name}</div></td>
              <td><span class="badge bg-light text-dark border cred-kind">${esc(KIND_LABELS[e.kind] || e.kind)}</span></td>
              <td class="text-nowrap">${e.type === 'file' ? fmtBytes(e.size) : '—'}</td>
              <td class="adm-mono text-nowrap">${esc(e.mode)}${warn}</td>
              <td class="text-nowrap small">${esc(e.owner)}:${esc(e.group)}</td>
              <td class="text-nowrap small">${esc(fmtDate(e.modified))}</td>
              <td class="adm-actions">${actions}</td>
            </tr>`;
        }).join('');
    }

    // ── Privilege confirmation ────────────────────────────────────────────
    async function confirmPrivilege(r = root()) {
        if (!r.privileged || privilegeOk.has(r.id)) return true;
        const ok = await confirmDialog({
            title: 'Privileged location',
            html: `<p>You are about to modify <code>${esc(r.path)}</code> — ${esc(r.description)}</p>
                   <p class="mb-0">Changes affect every playbook that relies on these files. Continue?</p>`,
            confirmText: 'Continue',
        });
        if (ok) privilegeOk.add(r.id);
        return ok;
    }

    // ── Row actions ───────────────────────────────────────────────────────
    async function onRowAction(ev) {
        const el = ev.target.closest('[data-act]');
        if (!el) return;
        ev.preventDefault();
        const e = entries[+el.dataset.i];
        const path = join(cwd, e.name);
        const act = el.dataset.act;
        try {
            if (act === 'open') { cwd = path; return listDir(); }
            if (act === 'edit') return openEditor(e);
            if (act === 'download') return download(e, path);
            if (!(await confirmPrivilege())) return;
            const confirm_privileged = !!root().privileged;
            if (act === 'rename') {
                const newName = await promptDialog({ title: `Rename ${e.name}`, label: 'New name', value: e.name, pattern: NAME_RE, patternMessage: NAME_MSG, confirmText: 'Rename' });
                if (!newName || newName === e.name) return;
                await api('/api/admin/credentials/rename', { method: 'POST', body: { root: rootId, path, new_name: newName, confirm_privileged } });
                showToast(`Renamed to ${newName}`, 'success');
            } else if (act === 'chmod') {
                const options = e.type === 'dir'
                    ? [{ value: '0700', label: '0700 — owner only (recommended)' }, { value: '0750', label: '0750 — owner + group read' }, { value: '0755', label: '0755 — world readable' }]
                    : [{ value: '0600', label: '0600 — owner read/write' }, { value: '0400', label: '0400 — owner read-only' },
                       { value: '0640', label: '0640 — owner rw, group read' }, { value: '0644', label: '0644 — world readable' }];
                const mode = await promptDialog({ title: `Permissions for ${e.name}`, label: 'Mode', value: e.mode, options, confirmText: 'Apply' });
                if (!mode || mode === e.mode) return;
                await api('/api/admin/credentials/chmod', { method: 'POST', body: { root: rootId, path, mode, confirm_privileged } });
                showToast(`Mode set to ${mode}`, 'success');
            } else if (act === 'delete') {
                const ok = await confirmDialog({
                    title: `Delete ${e.type === 'dir' ? 'folder' : 'file'}?`,
                    html: `<p><code>${esc(root().path)}/${esc(path)}</code> will be permanently deleted.` +
                          `${e.sensitive ? ' Playbooks that reference this credential will stop working.' : ''}</p>` +
                          (e.type === 'dir' ? '<p class="small text-muted mb-0">Only empty folders can be deleted.</p>' : ''),
                    confirmText: 'Delete', danger: true, requireText: e.name,
                });
                if (!ok) return;
                await api('/api/admin/credentials/delete', { method: 'POST', body: { root: rootId, path, confirm_name: e.name, confirm_privileged } });
                showToast(`${e.name} deleted`, 'success');
            }
            listDir();
        } catch (err) {
            showToast(err.message, 'error');
        }
    }

    async function download(e, path) {
        let reveal = false;
        if (e.kind === 'private-key') {
            reveal = await confirmDialog({
                title: 'Download private key?',
                html: `<p>The private key <code>${esc(e.name)}</code> will be saved by your browser. This action is audited.</p>`,
                confirmText: 'Download', danger: true,
            });
            if (!reveal) return;
        }
        const a = document.createElement('a');
        a.href = `/api/admin/credentials/download?root=${encodeURIComponent(rootId)}&path=${encodeURIComponent(path)}${reveal ? '&reveal=true' : ''}`;
        a.download = e.name;
        document.body.appendChild(a);
        a.click();
        a.remove();
    }

    async function newFolder() {
        if (!(await confirmPrivilege())) return;
        const name = await promptDialog({ title: 'New folder', label: 'Folder name', pattern: NAME_RE, patternMessage: NAME_MSG, confirmText: 'Create' });
        if (!name) return;
        try {
            await api('/api/admin/credentials/mkdir', { method: 'POST', body: { root: rootId, path: join(cwd, name), confirm_privileged: !!root().privileged } });
            showToast(`Folder ${name} created (0700)`, 'success');
            listDir();
        } catch (e) { showToast(e.message, 'error'); }
    }

    // ── Upload ────────────────────────────────────────────────────────────
    async function uploadFile(rootIdArg, dir, file, { name, overwrite = false, confirm_privileged = false } = {}) {
        const form = new FormData();
        form.append('root', rootIdArg);
        form.append('path', dir);
        if (name) form.append('name', name);
        form.append('overwrite', overwrite ? 'true' : 'false');
        form.append('confirm_privileged', confirm_privileged ? 'true' : 'false');
        form.append('file', file);
        return api('/api/admin/credentials/upload', { method: 'POST', form });
    }

    async function onUploadChosen(ev) {
        const file = ev.target.files[0];
        ev.target.value = '';
        if (!file) return;
        if (file.size > 1024 * 1024) return showToast('Files are limited to 1 MiB', 'error');
        if (!NAME_RE.test(file.name)) {
            const renamed = await promptDialog({ title: 'Choose a file name', html: `<p class="small">"${esc(file.name)}" is not an allowed name.</p>`,
                                                 label: 'Store as', value: file.name.replace(/[^A-Za-z0-9._@+=,-]/g, '_').replace(/^[._]+/, ''),
                                                 pattern: NAME_RE, patternMessage: NAME_MSG, confirmText: 'Upload' });
            if (!renamed) return;
            return doUpload(file, renamed);
        }
        doUpload(file, file.name);
    }

    async function doUpload(file, name) {
        if (!(await confirmPrivilege())) return;
        const btn = $('cred-upload-btn');
        setBusy(btn, true, 'Uploading…');
        const confirm_privileged = !!root().privileged;
        try {
            let res;
            try {
                res = await uploadFile(rootId, cwd, file, { name, confirm_privileged });
            } catch (e) {
                if (e.status !== 409) throw e;
                const ok = await confirmDialog({
                    title: 'Replace existing file?', html: `<p><code>${esc(name)}</code> already exists in this folder. Replace it?</p>`,
                    confirmText: 'Replace', danger: true, requireText: name,
                });
                if (!ok) return;
                res = await uploadFile(rootId, cwd, file, { name, overwrite: true, confirm_privileged });
            }
            showToast(`${res.name} uploaded (${res.mode}${res.kind === 'private-key' ? ', private key' : ''})`, 'success');
            listDir();
        } catch (e) {
            showToast('Upload failed: ' + e.message, 'error');
        } finally {
            setBusy(btn, false);
        }
    }

    // ── Editor ────────────────────────────────────────────────────────────
    async function openEditor(entry) {
        const modalEl = $('credEditorModal');
        const content = $('cred-editor-content');
        $('cred-editor-masked').hidden = true;
        content.readOnly = false;
        content.value = '';
        const ro = !!root().read_only_reason;
        if (!entry) {
            if (!(await confirmPrivilege())) return;
            editor = { path: null, etag: null, isNew: true, revealed: true };
            modalEl.querySelector('[data-role="title"]').textContent = 'New file';
            modalEl.querySelector('[data-role="name-wrap"]').hidden = false;
            $('cred-editor-name').value = '';
            $('cred-editor-mode').value = '0600';
            modalEl.querySelector('[data-role="path"]').textContent = `Folder: ${root().path}${cwd ? '/' + cwd : ''}`;
            $('cred-editor-save').disabled = ro;
            bootstrap.Modal.getOrCreateInstance(modalEl).show();
            return;
        }
        const path = join(cwd, entry.name);
        try {
            const data = await api(`/api/admin/credentials/file?root=${encodeURIComponent(rootId)}&path=${encodeURIComponent(path)}`);
            editor = { path, etag: data.etag, isNew: false, revealed: !data.masked, kind: data.kind, name: entry.name };
            modalEl.querySelector('[data-role="title"]').textContent = entry.name;
            modalEl.querySelector('[data-role="name-wrap"]').hidden = true;
            $('cred-editor-mode').value = ['0600', '0400', '0640', '0644'].includes(data.mode) ? data.mode : '0600';
            modalEl.querySelector('[data-role="path"]').textContent = `${root().path}/${path} · ${data.owner}:${data.group} · modified ${fmtDate(data.modified)}`;
            applyEditorContent(data);
            $('cred-editor-save').disabled = ro || !data.editable;
            bootstrap.Modal.getOrCreateInstance(modalEl).show();
        } catch (e) {
            showToast(e.message, 'error');
        }
    }

    function applyEditorContent(data) {
        const content = $('cred-editor-content');
        if (data.content == null) {
            content.value = '';
            content.placeholder = data.message || 'Content hidden';
            content.readOnly = true;
        } else {
            content.value = data.content;
            content.placeholder = '';
            content.readOnly = !data.editable;
        }
        const masked = $('cred-editor-masked');
        masked.hidden = !data.masked;
        masked.querySelector('[data-role="masked-text"]').textContent = data.message || 'Sensitive values are hidden.';
    }

    async function revealInEditor() {
        if (!editor || editor.isNew) return;
        const ok = await confirmDialog({
            title: 'Reveal secret content?',
            html: `<p>The full content of <code>${esc(editor.name)}</code> will be shown in your browser. This action is audited.</p>`,
            confirmText: 'Reveal', danger: true,
        });
        if (!ok) return;
        try {
            const data = await api(`/api/admin/credentials/file?root=${encodeURIComponent(rootId)}&path=${encodeURIComponent(editor.path)}&reveal=true`);
            editor.etag = data.etag;
            editor.revealed = true;
            applyEditorContent(data);
            $('cred-editor-save').disabled = !!root().read_only_reason || !data.editable;
        } catch (e) { showToast(e.message, 'error'); }
    }

    async function saveEditor() {
        if (!editor) return;
        const btn = $('cred-editor-save');
        const content = $('cred-editor-content').value;
        const mode = $('cred-editor-mode').value;
        let path = editor.path;
        if (editor.isNew) {
            const name = $('cred-editor-name').value.trim();
            if (!NAME_RE.test(name)) return showToast(NAME_MSG, 'error');
            path = join(cwd, name);
        }
        if (/-----BEGIN [A-Z ]*PRIVATE KEY-----/.test(content) && !['0600', '0400'].includes(mode)) {
            return showToast('Private keys must use mode 0600 or 0400', 'error');
        }
        if (!(await confirmPrivilege())) return;
        const body = { root: rootId, path, content, mode, confirm_privileged: !!root().privileged,
                       overwrite: !editor.isNew, expected_etag: editor.isNew ? null : editor.etag };
        setBusy(btn, true, 'Saving…');
        try {
            try {
                await api('/api/admin/credentials/file', { method: 'PUT', body });
            } catch (e) {
                if (!(e.status === 409 && editor.isNew)) throw e;
                const ok = await confirmDialog({ title: 'Replace existing file?', html: `<p>${esc(e.message)}</p>`,
                                                 confirmText: 'Replace', danger: true, requireText: path.split('/').pop() });
                if (!ok) return;
                await api('/api/admin/credentials/file', { method: 'PUT', body: { ...body, overwrite: true } });
            }
            bootstrap.Modal.getInstance($('credEditorModal')).hide();
            showToast('File saved', 'success');
            listDir();
        } catch (e) {
            showToast(e.message, 'error');
        } finally {
            setBusy(btn, false);
        }
    }

    // ── Playbook OCI config indicator ─────────────────────────────────────
    async function loadPlaybookConfig() {
        try {
            const c = await api('/api/admin/credentials/oci/playbook-config');
            $('oci-playbook-config').innerHTML = `<div class="text-muted">Playbooks read</div><div class="adm-mono">${esc(c.effective)}</div>` +
                (c.configured ? `<button class="btn btn-link btn-sm p-0 mt-1" id="oci-reset-config">Restore SDK default (~/.oci/config)</button>` : '');
            const reset = $('oci-reset-config');
            if (reset) reset.addEventListener('click', async () => {
                await api('/api/admin/credentials/oci/playbook-config', { method: 'PUT', body: { config_path: '' } });
                showToast('Playbooks use ~/.oci/config again', 'success');
                loadPlaybookConfig();
            });
        } catch (e) { /* non-admins never reach this tab */ }
    }

    // ── OCI guided setup ──────────────────────────────────────────────────
    const OciWizard = {
        step: 1, keyPath: null, configPath: null,

        open() {
            this.step = 1;
            this.keyPath = null;
            this.configPath = null;
            const sel = $('oci-root');
            sel.innerHTML = roots.map(r => `<option value="${esc(r.id)}" ${r.read_only_reason ? 'disabled' : ''}>${esc(r.label)} — ${esc(r.path)}${r.read_only_reason ? ' (read-only)' : ''}</option>`).join('');
            const writable = roots.filter(r => !r.read_only_reason);
            const preferred = writable.find(r => r.id === 'oci') || writable.find(r => r.id === 'app') || writable[0];
            if (preferred) sel.value = preferred.id;
            sel.onchange = () => this.onRootChange();
            $('oci-dir').onchange = () => this.loadExistingKeys();
            $('oci-key-file').value = '';
            $('oci-priv-confirm').checked = false;
            this.onRootChange();
            $('oci-next').onclick = () => this.next();
            $('oci-back').onclick = () => this.show(this.step - 1);
            $('oci-recheck').onclick = () => this.validate();
            $('oci-use').onclick = () => this.useForPlaybooks();
            this.show(1);
            bootstrap.Modal.getOrCreateInstance($('ociWizardModal')).show();
        },

        root() { return roots.find(r => r.id === $('oci-root').value) || {}; },

        onRootChange() {
            const r = this.root();
            $('oci-dir').value = r.id === 'oci' ? '' : 'oci';
            $('oci-root-help').textContent = r.id === 'oci'
                ? 'The OCI SDK reads ~/.oci/config by default — no extra configuration needed.'
                : 'Stored in the persistent data volume. Use "Use for playbook runs" afterwards so playbooks find it.';
            $('oci-priv-wrap').hidden = !r.privileged;
            $('oci-priv-path').textContent = r.path || '';
            this.loadExistingKeys();
        },

        async loadExistingKeys() {
            const sel = $('oci-existing-key');
            sel.innerHTML = '<option value="">— no existing key —</option>';
            try {
                const res = await api(`/api/admin/credentials/list?root=${encodeURIComponent(this.root().id)}&path=${encodeURIComponent($('oci-dir').value.trim())}`);
                res.entries.filter(e => e.kind === 'private-key').forEach(e => {
                    sel.insertAdjacentHTML('beforeend', `<option value="${esc(e.name)}">${esc(e.name)} (${esc(e.mode)})</option>`);
                });
            } catch (e) { /* folder may not exist yet */ }
        },

        show(step) {
            this.step = step;
            document.querySelectorAll('#ociWizardModal [data-panel]').forEach(p => { p.hidden = +p.dataset.panel !== step; });
            document.querySelectorAll('#ociWizardModal .oci-step').forEach(s => {
                const n = +s.dataset.step;
                s.classList.toggle('active', n === step);
                s.classList.toggle('done', n < step);
            });
            $('oci-back').hidden = step === 1;
            $('oci-next').hidden = step === 3;
            $('oci-recheck').hidden = step !== 3;
            $('oci-use').hidden = true;
            $('oci-next').innerHTML = step === 2 ? '<i class="bi bi-save me-1"></i>Write config' : 'Next<i class="bi bi-arrow-right ms-1"></i>';
        },

        async next() {
            const btn = $('oci-next');
            setBusy(btn, true, 'Working…');
            try {
                if (this.step === 1) await this.saveKey();
                else if (this.step === 2) await this.saveConfig();
            } catch (e) {
                showToast(e.message, 'error');
            } finally {
                setBusy(btn, false);
            }
            this.show(this.step);
            if (this.step === 3) await this.validate();
        },

        async saveKey() {
            const r = this.root();
            if (r.privileged && !$('oci-priv-confirm').checked) throw new Error(`Confirm writing to ${r.path} first`);
            if (r.privileged) privilegeOk.add(r.id);
            const dir = $('oci-dir').value.trim().replace(/^\/+|\/+$/g, '');
            const file = $('oci-key-file').files[0];
            let keyName = $('oci-existing-key').value;
            if (file) {
                keyName = 'oci_api_key.pem';
                if (dir) {
                    try { await api('/api/admin/credentials/mkdir', { method: 'POST', body: { root: r.id, path: dir, confirm_privileged: r.privileged } }); }
                    catch (e) { if (e.status !== 409) throw e; }
                }
                try {
                    await uploadFile(r.id, dir, file, { name: keyName, confirm_privileged: r.privileged });
                } catch (e) {
                    if (e.status !== 409) throw e;
                    const ok = await confirmDialog({ title: 'Replace existing key?',
                        html: `<p><code>${esc(join(dir, keyName))}</code> already exists. Replace it with the uploaded key?</p>`,
                        confirmText: 'Replace', danger: true, requireText: keyName });
                    if (!ok) throw new Error('Key upload cancelled');
                    await uploadFile(r.id, dir, file, { name: keyName, overwrite: true, confirm_privileged: r.privileged });
                }
            }
            if (!keyName) throw new Error('Upload a private key or choose an existing one');
            const fp = await api('/api/admin/credentials/oci/fingerprint', {
                method: 'POST', body: { root: r.id, path: join(dir, keyName), pass_phrase: $('oci-passphrase').value || null },
            }).catch(e => ({ error: e.message }));
            this.keyPath = fp.key_file || `${r.path}/${join(dir, keyName)}`;
            if (fp.fingerprint) $('oci-fingerprint').value = fp.fingerprint;
            else if (fp.error) showToast(`Fingerprint not computed: ${fp.error}`, 'warning');
            $('oci-keypath').value = this.keyPath;
            this.configPath = `${r.path}/${join(dir, 'config')}`;
            $('oci-config-target').textContent = this.configPath;
            this.dir = dir;
            this.step = 2;
        },

        async saveConfig() {
            const r = this.root();
            const body = {
                root: r.id, dir: this.dir, filename: 'config', profile: $('oci-profile').value.trim() || 'DEFAULT',
                user: $('oci-user').value.trim(), tenancy: $('oci-tenancy').value.trim(), region: $('oci-region').value.trim(),
                fingerprint: $('oci-fingerprint').value.trim(), key_file: $('oci-keypath').value.trim(),
                pass_phrase: $('oci-passphrase').value || null, confirm_privileged: !!r.privileged,
            };
            try {
                await api('/api/admin/credentials/oci/config', { method: 'POST', body });
            } catch (e) {
                if (e.status !== 409) throw e;
                const ok = await confirmDialog({ title: 'Update existing config?',
                    html: `<p>${esc(e.message)}</p><p class="small text-muted mb-0">Comments in the existing file are not preserved.</p>`,
                    confirmText: `Update [${esc(body.profile)}]` });
                if (!ok) throw new Error('Config not written');
                await api('/api/admin/credentials/oci/config', { method: 'POST', body: { ...body, overwrite: true } });
            }
            showToast('OCI config written (0600)', 'success');
            this.profile = body.profile;
            this.step = 3;
            if (r.id === rootId) listDir();
        },

        async validate() {
            const box = $('oci-checks');
            box.innerHTML = '<div class="text-muted small"><span class="spinner-border spinner-border-sm me-2"></span>Running checks…</div>';
            try {
                const res = await api('/api/admin/credentials/oci/validate', { method: 'POST', body: { config_path: this.configPath, profile: this.profile || 'DEFAULT' } });
                const icon = { pass: 'bi-check-circle-fill', warn: 'bi-exclamation-circle-fill', fail: 'bi-x-circle-fill' };
                box.innerHTML = `<div class="alert ${res.ok ? 'alert-success' : 'alert-danger'} small py-2">
                    ${res.ok ? 'The configuration is valid for the Ansible execution environment.' : 'Some checks failed — fix them and re-run the checks.'}</div>` +
                    res.checks.map(c => `<div class="oci-check ${c.status}"><i class="bi ${icon[c.status]}"></i>
                        <div><div class="fw-medium">${esc(c.name)}</div><div class="text-muted small">${esc(c.detail)}</div></div></div>`).join('');
                const used = res.checks.find(c => c.name === 'Used by playbook runs');
                $('oci-use').hidden = !used || used.status === 'pass';
                $('oci-use-hint').hidden = $('oci-use').hidden;
                $('oci-use-hint').textContent = 'Playbooks currently read a different config. "Use for playbook runs" exports OCI_CONFIG_FILE for new executions.';
            } catch (e) {
                box.innerHTML = `<div class="alert alert-danger small">${esc(e.message)}</div>`;
            }
        },

        async useForPlaybooks() {
            try {
                await api('/api/admin/credentials/oci/playbook-config', { method: 'PUT', body: { config_path: this.configPath } });
                showToast('New playbook runs will use this OCI config', 'success');
                loadPlaybookConfig();
                this.validate();
            } catch (e) { showToast(e.message, 'error'); }
        },
    };

    window.SettingsCredentials = { init };
})();
