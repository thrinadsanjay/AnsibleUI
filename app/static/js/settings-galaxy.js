/**
 * Settings → Roles & Collections
 * Installs and inspects Ansible Galaxy roles / collections via /api/admin/galaxy.
 */
(function () {
    'use strict';
    const { esc, api, setBusy, confirmDialog, JobLog, renderJobHistory } = window.AdminUI;

    const ROLE_RE = /^[A-Za-z0-9][A-Za-z0-9_-]*\.[A-Za-z0-9][A-Za-z0-9_-]*$/;
    const COLL_RE = /^[a-z0-9][a-z0-9_]*\.[a-z0-9][a-z0-9_]*$/;
    const VERSION_RE = /^[A-Za-z0-9][A-Za-z0-9.+_-]{0,63}$/;

    let loaded = false;
    let overview = null;
    let roles = [];
    let collections = [];
    let jobLog = null;
    const $ = id => document.getElementById(id);

    async function init() {
        if (loaded) return;
        loaded = true;
        jobLog = new JobLog({
            kind: 'galaxy', logEl: $('galaxy-job-log'), statusEl: $('galaxy-job-status'), cancelBtn: $('galaxy-job-cancel'),
            onEnd: job => {
                showToast(`ansible-galaxy ${job.action} ${job.target}: ${job.status}`, job.status === 'success' ? 'success' : 'error',
                          { context: { kind: 'Page', name: 'Settings › Roles & Collections', url: '/settings#tab-galaxy' } });
                refreshAll();
            },
        });
        $('galaxy-target-save').addEventListener('click', saveTarget);
        $('galaxy-refresh').addEventListener('click', () => refreshAll(true));
        $('coll-install-form').addEventListener('submit', installCollection);
        $('role-install-form').addEventListener('submit', installRole);
        $('coll-search').addEventListener('input', renderCollections);
        $('role-search').addEventListener('input', renderRoles);
        $('coll-table-body').addEventListener('click', onRemoveClick);
        $('role-table-body').addEventListener('click', onRemoveClick);
        ['coll-name', 'galaxy-role-name'].forEach(id => $(id).addEventListener('input', () => $(id).classList.remove('is-invalid')));
        await refreshAll();
    }

    async function refreshAll(notify) {
        await Promise.all([loadOverview(), loadCollections(), loadRoles(), loadHistory()]);
        if (notify) showToast('Roles and collections refreshed', 'success');
    }

    async function loadOverview() {
        try {
            overview = await api('/api/admin/galaxy/overview');
        } catch (e) {
            $('galaxy-paths').innerHTML = `<div class="alert alert-danger small mb-0">${esc(e.message)}</div>`;
            return;
        }
        $(overview.target.scope === 'user' ? 'galaxy-scope-user' : 'galaxy-scope-shared').checked = true;
        $('galaxy-shared-dir').value = overview.shared_dir || 'galaxy';
        $('galaxy-base-label').textContent = overview.base_path;
        $('galaxy-home-label').textContent = overview.user_home;

        const list = (items, kind) => items.map(p => `
            <li class="d-flex align-items-start gap-2 mb-1">
              <i class="bi ${p.target ? 'bi-arrow-right-circle-fill text-primary' : (p.exists ? 'bi-folder2' : 'bi-folder-x text-muted')}"
                 title="${p.target ? 'UI install target' : (p.exists ? 'exists' : 'does not exist')}"></i>
              <span class="adm-mono ${p.exists || p.target ? '' : 'text-muted'}">${esc(p.path)}</span>
            </li>`).join('');
        const problems = (overview.problems || []).map(p => `<div class="alert alert-warning small py-2 mb-2"><i class="bi bi-exclamation-triangle me-1"></i>${esc(p)}</div>`).join('');
        $('galaxy-paths').innerHTML = `${problems}
            <div class="mb-2"><span class="fw-semibold">ansible.cfg</span>
              <div class="adm-mono text-muted">${esc(overview.ansible_cfg || 'none found (Ansible defaults apply)')}</div></div>
            <div class="fw-semibold mb-1">Collection search path</div><ul class="list-unstyled mb-3">${list(overview.collections_paths)}</ul>
            <div class="fw-semibold mb-1">Role search path</div><ul class="list-unstyled mb-2">${list(overview.roles_paths)}</ul>
            <div class="text-muted">Every playbook run receives these paths, so new installs are available to the next execution.
              A playbook directory with its own <code>ansible.cfg</code> keeps its <code>roles_path</code>/<code>collections_path</code> first.</div>`;
        const blocked = (overview.problems || []).length > 0;
        $('coll-install-btn').disabled = blocked;
        $('role-install-btn').disabled = blocked;
    }

    async function saveTarget() {
        const scope = document.querySelector('input[name="galaxy-scope"]:checked')?.value || 'shared';
        const btn = $('galaxy-target-save');
        setBusy(btn, true, 'Saving…');
        try {
            await api('/api/admin/galaxy/target', { method: 'PUT', body: { scope, shared_dir: $('galaxy-shared-dir').value.trim() } });
            showToast('Install location saved', 'success');
            await refreshAll();
        } catch (e) {
            showToast(e.message, 'error');
        } finally {
            setBusy(btn, false);
        }
    }

    function locationCell(item) {
        const badge = item.managed ? '<span class="badge bg-primary-subtle text-primary-emphasis adm-badge me-1">UI managed</span>' : '';
        const shadow = item.shadowed ? '<span class="badge bg-warning-subtle text-warning-emphasis adm-badge me-1" title="An earlier search path provides the same name; this copy is not used">shadowed</span>' : '';
        return `<div class="d-flex align-items-center gap-1 adm-path-cell">${badge}${shadow}<span class="adm-mono text-muted text-truncate" title="${esc(item.path)}">${esc(item.path)}</span></div>`;
    }

    async function loadCollections() {
        $('coll-table-body').innerHTML = '<tr><td colspan="4" class="adm-empty"><span class="spinner-border spinner-border-sm me-2"></span>Loading…</td></tr>';
        try {
            collections = (await api('/api/admin/galaxy/collections')).collections;
            renderCollections();
        } catch (e) {
            $('coll-table-body').innerHTML = `<tr><td colspan="4" class="adm-empty text-danger"><i class="bi bi-exclamation-triangle"></i>${esc(e.message)}</td></tr>`;
        }
    }

    function renderCollections() {
        const q = $('coll-search').value.trim().toLowerCase();
        const rows = collections.filter(c => !q || c.name.includes(q));
        if (!rows.length) {
            $('coll-table-body').innerHTML = `<tr><td colspan="4" class="adm-empty"><i class="bi bi-collection"></i>${collections.length ? 'No collections match the filter' : 'No collections installed'}</td></tr>`;
            return;
        }
        $('coll-table-body').innerHTML = rows.map(c => `
            <tr class="${c.shadowed ? 'text-muted' : ''}">
              <td class="fw-medium">${esc(c.name)}</td>
              <td class="adm-mono">${esc(c.version || '—')}</td>
              <td>${locationCell(c)}</td>
              <td class="adm-actions">${c.managed && !c.shadowed ? `<button class="btn btn-xs btn-outline-danger" data-kind="collection" data-name="${esc(c.name)}" title="Remove"><i class="bi bi-trash"></i></button>` : ''}</td>
            </tr>`).join('');
    }

    async function loadRoles() {
        try {
            roles = (await api('/api/admin/galaxy/roles')).roles;
            renderRoles();
        } catch (e) {
            $('role-table-body').innerHTML = `<tr><td colspan="4" class="adm-empty text-danger"><i class="bi bi-exclamation-triangle"></i>${esc(e.message)}</td></tr>`;
        }
    }

    function renderRoles() {
        const q = $('role-search').value.trim().toLowerCase();
        const rows = roles.filter(r => !q || r.name.toLowerCase().includes(q));
        if (!rows.length) {
            $('role-table-body').innerHTML = `<tr><td colspan="4" class="adm-empty"><i class="bi bi-diagram-2"></i>${roles.length ? 'No roles match the filter' : 'No roles found on the role search path'}</td></tr>`;
            return;
        }
        $('role-table-body').innerHTML = rows.map(r => `
            <tr class="${r.shadowed ? 'text-muted' : ''}">
              <td class="fw-medium">${esc(r.name)} ${r.galaxy ? '<span class="badge bg-light text-dark border adm-badge ms-1">galaxy</span>' : ''}</td>
              <td class="adm-mono">${esc(r.version || '—')}</td>
              <td>${locationCell(r)}</td>
              <td class="adm-actions">${r.managed ? `<button class="btn btn-xs btn-outline-danger" data-kind="role" data-name="${esc(r.name)}" title="Remove"><i class="bi bi-trash"></i></button>` : ''}</td>
            </tr>`).join('');
    }

    function fieldError(id, msg) {
        $(id + '-error').textContent = msg;
        $(id).classList.add('is-invalid');
    }

    async function installCollection(ev) {
        ev.preventDefault();
        const name = $('coll-name').value.trim();
        const version = $('coll-version').value.trim();
        if (!COLL_RE.test(name)) return fieldError('coll-name', 'Use namespace.collection in lowercase, e.g. community.general');
        if (version && !VERSION_RE.test(version)) return fieldError('coll-name', 'Invalid version');
        await startJob('/api/admin/galaxy/collections/install', { name, version: version || null, operator: $('coll-op').value, force: $('coll-force').checked },
                       $('coll-install-btn'), $('coll-install-form'));
    }

    async function installRole(ev) {
        ev.preventDefault();
        const name = $('galaxy-role-name').value.trim();
        const version = $('role-version').value.trim();
        if (!ROLE_RE.test(name)) return fieldError('galaxy-role-name', 'Use namespace.role, e.g. geerlingguy.docker');
        if (version && !VERSION_RE.test(version)) return fieldError('galaxy-role-name', 'Invalid version');
        await startJob('/api/admin/galaxy/roles/install', { name, version: version || null, force: $('role-force').checked },
                       $('role-install-btn'), $('role-install-form'));
    }

    async function startJob(url, body, btn, form) {
        setBusy(btn, true, 'Starting…');
        try {
            jobLog.attach(await api(url, { method: 'POST', body }));
            form.reset();
            loadHistory();
        } catch (e) {
            showToast(e.message, 'error');
        } finally {
            setBusy(btn, false);
        }
    }

    async function onRemoveClick(ev) {
        const btn = ev.target.closest('[data-kind]');
        if (!btn) return;
        const { kind, name } = btn.dataset;
        const path = kind === 'role' ? overview?.target.roles_path : overview?.target.collections_path;
        const ok = await confirmDialog({
            title: `Remove ${kind} ${name}?`,
            html: `<p>The ${kind} is deleted from <span class="adm-mono">${esc(path || '')}</span>.
                   Playbooks that use it will fail until it is installed again.</p>`,
            confirmText: 'Remove', danger: true, requireText: name,
        });
        if (!ok) return;
        try {
            if (kind === 'role') {
                jobLog.attach(await api('/api/admin/galaxy/roles/remove', { method: 'POST', body: { name } }));
                loadHistory();
            } else {
                await api('/api/admin/galaxy/collections/remove', { method: 'POST', body: { name } });
                showToast(`Collection ${name} removed`, 'success');
                loadCollections();
            }
        } catch (e) {
            showToast(e.message, 'error');
        }
    }

    async function loadHistory() {
        try {
            const { jobs, running } = await api('/api/admin/jobs?kind=galaxy&limit=10');
            renderJobHistory($('galaxy-job-history'), jobs, job => jobLog.attach(job, { reveal: true }));
            if (running && (!jobLog.job || jobLog.job.id !== running.id)) jobLog.attach(running);
        } catch (e) {
            $('galaxy-job-history').innerHTML = `<div class="list-group-item text-danger">${esc(e.message)}</div>`;
        }
    }

    window.SettingsGalaxy = { init };
})();
