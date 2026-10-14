/**
 * Settings → Python Packages
 * Lists, installs, upgrades and removes packages in the Ansible controller
 * environment through /api/admin/packages (pip runs as a background job).
 */
(function () {
    'use strict';
    const { esc, api, setBusy, confirmDialog, JobLog, renderJobHistory } = window.AdminUI;

    let loaded = false;
    let envs = [];
    let packages = [];
    let outdated = new Map();
    let jobLog = null;

    const $ = id => document.getElementById(id);
    const currentEnv = () => $('pkg-env').value || 'ansible';
    const envInfo = () => envs.find(e => e.id === currentEnv()) || {};

    async function init() {
        if (loaded) return;
        loaded = true;
        jobLog = new JobLog({
            kind: 'pip', logEl: $('pkg-job-log'), statusEl: $('pkg-job-status'), cancelBtn: $('pkg-job-cancel'),
            onEnd: job => {
                showToast(`pip ${job.action} ${job.target}: ${job.status}`, job.status === 'success' ? 'success' : 'error',
                          { context: { kind: 'Page', name: 'Settings › Python Packages', url: '/settings#tab-packages' } });
                loadPackages();
                loadHistory();
            },
        });
        $('pkg-env').addEventListener('change', () => { outdated.clear(); renderEnv(); loadPackages(); });
        $('pkg-search').addEventListener('input', renderTable);
        $('pkg-refresh-btn').addEventListener('click', () => loadPackages(true));
        $('pkg-outdated-btn').addEventListener('click', checkOutdated);
        $('pkg-install-form').addEventListener('submit', onInstall);
        $('pkg-name').addEventListener('input', () => $('pkg-name').classList.remove('is-invalid'));
        $('pkg-table-body').addEventListener('click', onTableClick);

        await loadEnvironments();
        await Promise.all([loadPackages(), loadHistory()]);
    }

    async function loadEnvironments() {
        try {
            envs = (await api('/api/admin/packages/environments')).environments;
        } catch (e) {
            $('pkg-env-info').innerHTML = `<div class="alert alert-danger small mb-0">${esc(e.message)}</div>`;
            return;
        }
        $('pkg-env').innerHTML = envs.map(e =>
            `<option value="${esc(e.id)}">${e.id === 'ansible' ? 'Ansible environment' : 'System Python'} (Python ${esc(e.version || '?')})</option>`
        ).join('');
        renderEnv();
    }

    function renderEnv() {
        const e = envInfo();
        if (!e.id) return;
        const rows = [
            ['Role', e.runs_ansible ? 'Runs ansible-playbook (controller)' : 'Distribution interpreter (read-only here)'],
            ['Interpreter', `<span class="adm-mono">${esc(e.interpreter)}</span>`],
            ['Python', esc(e.version || '—')],
            ['pip', esc(e.pip_version || 'not available')],
            ['Type', e.is_venv ? 'Virtual environment' : (e.externally_managed ? 'System (externally managed)' : 'Global interpreter')],
            ...(e.persistent_dir ? [['Installs go to', `<span class="adm-mono">${esc(e.persistent_dir)}</span> <span class="adm-subtle">(data volume — kept when the container is re-created)</span>`]] : []),
            ['site-packages', `<span class="adm-mono">${esc(e.purelib || '—')}</span>`],
        ];
        let html = `<dl class="adm-kv">${rows.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join('')}</dl>`;
        if (e.error) {
            html += `<div class="alert alert-danger small mt-3 mb-0">${esc(e.error)}</div>`;
        } else if (!e.manageable) {
            html += `<div class="alert alert-warning small mt-3 mb-0"><i class="bi bi-lock me-1"></i>Read-only: ${esc((e.read_only_reasons || []).join('; '))}</div>`;
        } else {
            html += `<div class="alert alert-info small mt-3 mb-0"><i class="bi bi-info-circle me-1"></i>
                     Packages installed here are importable by playbooks that use
                     <code>ansible_python_interpreter: "{{ ansible_playbook_python }}"</code>.
                     They live on the container root filesystem and must be reinstalled if the container is rebuilt.</div>`;
        }
        $('pkg-env-info').innerHTML = html;
        const manageable = !!e.manageable;
        $('pkg-install-btn').disabled = !manageable;
        $('pkg-install-btn').title = manageable ? '' : 'This environment is read-only';
    }

    async function loadPackages(notify) {
        const body = $('pkg-table-body');
        body.innerHTML = '<tr><td colspan="4" class="adm-empty"><span class="spinner-border spinner-border-sm me-2"></span>Loading packages…</td></tr>';
        try {
            packages = (await api(`/api/admin/packages?env=${encodeURIComponent(currentEnv())}`)).packages;
            renderTable();
            if (notify) showToast('Package list refreshed', 'success');
        } catch (e) {
            body.innerHTML = `<tr><td colspan="4" class="adm-empty text-danger"><i class="bi bi-exclamation-triangle"></i>${esc(e.message)}</td></tr>`;
        }
    }

    function renderTable() {
        const q = $('pkg-search').value.trim().toLowerCase();
        const rows = packages.filter(p => !q || p.name.toLowerCase().includes(q));
        $('pkg-count').textContent = `${rows.length} of ${packages.length} package(s)`;
        if (!rows.length) {
            $('pkg-table-body').innerHTML = `<tr><td colspan="4" class="adm-empty"><i class="bi bi-inbox"></i>${packages.length ? 'No packages match the filter' : 'No packages found'}</td></tr>`;
            return;
        }
        const manageable = !!envInfo().manageable;
        $('pkg-table-body').innerHTML = rows.map(p => {
            const latest = outdated.get(p.name.toLowerCase());
            const latestCell = latest
                ? `<span class="badge adm-badge adm-badge-update">${esc(latest)}</span>`
                : (outdated.size ? '<span class="text-muted small">up to date</span>' : '<span class="text-muted">—</span>');
            const actions = manageable ? `
                ${latest ? `<button class="btn btn-xs btn-outline-primary me-1" data-act="upgrade" data-name="${esc(p.name)}" title="Upgrade to ${esc(latest)}"><i class="bi bi-arrow-up-circle"></i></button>` : ''}
                <button class="btn btn-xs btn-outline-danger" data-act="uninstall" data-name="${esc(p.name)}" title="Uninstall"><i class="bi bi-trash"></i></button>` : '';
            return `<tr><td><span class="fw-medium">${esc(p.name)}</span></td><td class="adm-mono">${esc(p.version)}</td>
                    <td>${latestCell}</td><td class="adm-actions">${actions}</td></tr>`;
        }).join('');
    }

    async function checkOutdated() {
        const btn = $('pkg-outdated-btn');
        setBusy(btn, true, 'Checking…');
        try {
            const res = await api(`/api/admin/packages/outdated?env=${encodeURIComponent(currentEnv())}&refresh=true`);
            outdated = new Map(res.packages.map(p => [p.name.toLowerCase(), p.latest_version]));
            $('pkg-outdated-note').textContent = `${res.packages.length} update(s) available · checked ${new Date(res.checked_at * 1000).toLocaleTimeString()}`;
            renderTable();
        } catch (e) {
            showToast('Update check failed: ' + e.message, 'error');
        } finally {
            setBusy(btn, false);
        }
    }

    function validateName(name) {
        if (!name) return 'Enter a package name';
        if (/\s/.test(name.replace(/\s*(==|>=|<=|~=|!=|>|<)\s*/g, '$1'))) return 'Package names cannot contain spaces';
        if (/^-/.test(name)) return 'pip options are not allowed';
        if (/[;@]|:\/\//.test(name)) return 'URLs, paths and environment markers are not allowed';
        if (!/^[A-Za-z0-9]/.test(name)) return 'Package names start with a letter or digit';
        return '';
    }

    async function onInstall(ev) {
        ev.preventDefault();
        const name = $('pkg-name').value.trim();
        const version = $('pkg-version').value.trim();
        const err = validateName(name);
        if (err) {
            $('pkg-name-error').textContent = err;
            $('pkg-name').classList.add('is-invalid');
            return;
        }
        const btn = $('pkg-install-btn');
        setBusy(btn, true, 'Starting…');
        try {
            const job = await api('/api/admin/packages/install', {
                method: 'POST',
                body: { env: currentEnv(), name, version: version || null, operator: $('pkg-op').value, upgrade: $('pkg-upgrade').checked },
            });
            jobLog.attach(job);
            $('pkg-install-form').reset();
            loadHistory();
        } catch (e) {
            if (e.status === 400) { $('pkg-name-error').textContent = e.message; $('pkg-name').classList.add('is-invalid'); }
            showToast(e.message, 'error');
        } finally {
            setBusy(btn, false);
            renderEnv();
        }
    }

    async function onTableClick(ev) {
        const btn = ev.target.closest('[data-act]');
        if (!btn) return;
        const name = btn.dataset.name;
        if (btn.dataset.act === 'upgrade') {
            try {
                const job = await api('/api/admin/packages/install', { method: 'POST', body: { env: currentEnv(), name, upgrade: true } });
                jobLog.attach(job);
                loadHistory();
            } catch (e) { showToast(e.message, 'error'); }
            return;
        }
        const ok = await confirmDialog({
            title: `Uninstall ${name}?`,
            html: `<p>This removes <code>${esc(name)}</code> from <span class="adm-mono">${esc(envInfo().interpreter || '')}</span>.
                   Playbooks that import it will fail until it is reinstalled.</p>`,
            confirmText: 'Uninstall', danger: true,
        });
        if (!ok) return;
        try {
            jobLog.attach(await api('/api/admin/packages/uninstall', { method: 'POST', body: { env: currentEnv(), name } }));
            loadHistory();
        } catch (e) {
            if (e.status === 400 && /required by/.test(e.message)) {
                const force = await confirmDialog({
                    title: 'Package has dependants',
                    html: `<p>${esc(e.message)}</p><p class="mb-0">Removing it will break those packages.</p>`,
                    confirmText: 'Uninstall anyway', danger: true, requireText: name,
                });
                if (!force) return;
                try {
                    jobLog.attach(await api('/api/admin/packages/uninstall', { method: 'POST', body: { env: currentEnv(), name, force: true } }));
                    loadHistory();
                } catch (e2) { showToast(e2.message, 'error'); }
            } else {
                showToast(e.message, 'error');
            }
        }
    }

    async function loadHistory() {
        try {
            const { jobs, running } = await api('/api/admin/jobs?kind=pip&limit=10');
            renderJobHistory($('pkg-job-history'), jobs, job => jobLog.attach(job, { reveal: true }));
            if (running && (!jobLog.job || jobLog.job.id !== running.id)) jobLog.attach(running);
        } catch (e) {
            $('pkg-job-history').innerHTML = `<div class="list-group-item text-danger">${esc(e.message)}</div>`;
        }
    }

    window.SettingsPackages = { init };
})();
