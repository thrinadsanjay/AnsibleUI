/**
 * Settings → Network & DNS (templates/components/settings/_network_dns.html).
 * Edits the resolver configuration of the container the app runs in through
 * /api/admin/network/dns (validated, tested, backed up and audited server-side).
 */
(function () {
    'use strict';

    const { esc, api, fmtDate, setBusy, confirmDialog } = window.AdminUI;
    const $ = id => document.getElementById(id);
    const MAX_NS = 3;
    const IPV4 = /^(25[0-5]|2[0-4]\d|1?\d?\d)(\.(25[0-5]|2[0-4]\d|1?\d?\d)){3}$/;
    const DOMAIN = /^(?=.{1,253}$)(?!-)[A-Za-z0-9-]{1,63}(?<!-)(\.(?!-)[A-Za-z0-9-]{1,63}(?<!-))*\.?$/;
    const FLAGS = ['rotate', 'edns0', 'single-request-reopen', 'use-vc'];
    const NUMS = { timeout: [1, 30], attempts: [1, 5], ndots: [0, 15] };
    const EXTRA_OK = ['trust-ad', 'no-aaaa', 'inet6', 'no-reload', 'single-request'];   // allowed server-side too

    let current = null;          // last server state
    let search = [];
    let started = false;

    const canKeep = env => env && (env.kind === 'lxc' || env.kind === 'docker');
    const isKept = env => !!(env && (env.kept || (env.kind === 'lxc' && env.keep_marker)));
    const isIp = v => IPV4.test(v) || (v.includes(':') && /^[0-9A-Fa-f:.%a-z0-9]+$/.test(v));

    // ── state ↔ form ──────────────────────────────────────────────────────
    function nsRow(value = '') {
        return `<div class="net-ns-row" data-ns-row>
            <span class="net-ns-idx"></span>
            <input type="text" class="form-control form-control-sm adm-mono" data-ns value="${esc(value)}" placeholder="e.g. 192.168.0.1" spellcheck="false" autocomplete="off" aria-label="DNS server address">
            <span class="net-ns-state" data-ns-state></span>
            <button type="button" class="btn btn-sm btn-link text-danger" data-ns-del title="Remove" aria-label="Remove DNS server"><i class="bi bi-x-lg"></i></button>
          </div>`;
    }

    function fill(cfg) {
        $('net-ns-list').innerHTML = (cfg.nameservers.length ? cfg.nameservers : ['']).slice(0, MAX_NS).map(nsRow).join('');
        search = [...cfg.search];
        renderChips();
        const opts = cfg.options || [];
        document.querySelectorAll('#tab-network [data-flag]').forEach(c => { c.checked = opts.includes(c.dataset.flag); });
        document.querySelectorAll('#tab-network [data-num]').forEach(sel => {
            const hit = opts.find(o => o.startsWith(sel.dataset.num + ':'));
            sel.value = hit ? hit.split(':')[1] : '';
        });
        const env = cfg.environment || {};
        $('net-keep').checked = isKept(env);
        renderIndex();
        dirtyCheck();
    }

    function collect() {
        const nameservers = [...document.querySelectorAll('#net-ns-list [data-ns]')].map(i => i.value.trim()).filter(Boolean);
        const options = [...document.querySelectorAll('#tab-network [data-flag]:checked')].map(c => c.dataset.flag);
        document.querySelectorAll('#tab-network [data-num]').forEach(sel => { if (sel.value !== '') options.push(`${sel.dataset.num}:${sel.value}`); });
        // keep supported options the form doesn't show (e.g. trust-ad); unsupported ones are listed in the status line
        for (const o of current?.options || []) {
            const name = o.split(':')[0];
            if (!FLAGS.includes(name) && !(name in NUMS) && EXTRA_OK.includes(o) && !options.includes(o)) options.push(o);
        }
        return { nameservers, search: [...search], options };
    }

    const sameCfg = (a, b) => JSON.stringify(a.nameservers) === JSON.stringify(b.nameservers)
        && JSON.stringify(a.search) === JSON.stringify(b.search)
        && JSON.stringify([...a.options].sort()) === JSON.stringify([...b.options].sort());

    function dirtyCheck() {
        if (!current) return;
        const cfg = collect();
        const keepChanged = canKeep(current.environment) && $('net-keep').checked !== isKept(current.environment);
        const changed = !sameCfg(cfg, current) || keepChanged;
        const errors = validate(cfg);
        $('net-apply').disabled = !changed || errors.length > 0 || !current.environment?.writable;
        $('net-reset').disabled = !changed;
        const dropped = (current.options || []).filter(o => { const n = o.split(':')[0]; return !FLAGS.includes(n) && !(n in NUMS) && !EXTRA_OK.includes(o); });
        $('net-status').innerHTML = errors.length ? `<span class="text-danger"><i class="bi bi-exclamation-circle me-1"></i>${esc(errors[0])}</span>`
            : changed ? '<span class="net-unsaved"><i class="bi bi-circle-fill me-1"></i>Not applied yet</span>'
                + (dropped.length ? ` <span class="adm-subtle">· unsupported option${dropped.length === 1 ? '' : 's'} ${esc(dropped.join(' '))} will be removed</span>` : '')
            : 'Matches the current file';
        document.querySelectorAll('#net-ns-list [data-ns]').forEach(i => {
            const v = i.value.trim();
            i.classList.toggle('is-invalid', !!v && !isIp(v));
        });
        $('net-ns-add').hidden = document.querySelectorAll('#net-ns-list [data-ns-row]').length >= MAX_NS;
    }

    function validate(cfg) {
        const e = [];
        if (!cfg.nameservers.length) e.push('Add at least one DNS server');
        cfg.nameservers.forEach(n => { if (!isIp(n)) e.push(`“${n}” is not an IP address`); });
        if (new Set(cfg.nameservers).size !== cfg.nameservers.length) e.push('A DNS server is listed twice');
        return e;
    }

    function renderIndex() {
        document.querySelectorAll('#net-ns-list [data-ns-row]').forEach((r, i) => { r.querySelector('.net-ns-idx').textContent = i + 1; });
    }

    function renderChips() {
        const box = $('net-search');
        box.querySelectorAll('.net-chip').forEach(c => c.remove());
        const input = $('net-search-input');
        search.forEach((d, i) => input.insertAdjacentHTML('beforebegin',
            `<span class="net-chip">${esc(d)}<button type="button" data-chip-del="${i}" aria-label="Remove ${esc(d)}">×</button></span>`));
    }

    function addSearch(raw) {
        const added = [];
        for (const d0 of raw.split(/[\s,]+/)) {
            const d = d0.trim().replace(/\.$/, '');
            if (!d) continue;
            if (!DOMAIN.test(d)) { showToast(`“${d}” is not a valid domain`, 'error'); continue; }
            if (search.some(x => x.toLowerCase() === d.toLowerCase())) continue;
            if (search.length >= 6) { showToast('At most 6 search domains', 'warning'); break; }
            search.push(d); added.push(d);
        }
        renderChips(); dirtyCheck();
        return added;
    }

    // ── server views ──────────────────────────────────────────────────────
    function renderEnv(env) {
        const box = $('net-env');
        const icon = { docker: 'bi-box', lxc: 'bi-boxes', host: 'bi-pc-display' }[env.kind] || 'bi-hdd-network';
        const tone = env.managed_by || !env.writable ? 'danger' : env.persistence === 'permanent' ? 'ok' : 'warn';
        box.className = `net-env net-env-${tone}`;
        box.innerHTML = `<i class="bi ${icon}"></i>
            <div class="min-w-0"><div class="fw-semibold">${esc(env.label)}
                <span class="net-persist">${env.persistence === 'permanent' ? 'changes are permanent'
                    : env.persistence === 'until-restart' ? 'changes last until the container restarts'
                    : 'changes last until the container is recreated'}</span></div>
              <div class="adm-subtle">${esc(env.managed_by ? `${env.path} is managed by ${env.managed_by} — it cannot be edited here.`
                    : !env.writable ? `${env.path} is not writable by the application.` : env.note).replace(/`([^`]+)`/g, '<code>$1</code>')}</div></div>`;
        box.hidden = false;
        $('net-keep-wrap').hidden = !canKeep(env);
        $('net-keep-hint').innerHTML = env.kind === 'docker'
            ? 'Saved in the app’s data volume and re-applied every time the container starts — also after <code>docker compose up</code> re-creates it.'
            : 'Re-applied every time the app starts, and creates <code>/etc/.pve-ignore.resolv.conf</code> so Proxmox stops overwriting this file from the CT’s DNS settings.';
        $('net-form').disabled = !!env.managed_by || !env.writable;
    }

    function renderBackups(list) {
        const box = $('net-backups');
        if (!list.length) { box.innerHTML = '<div class="adm-empty">No backups yet</div>'; return; }
        box.innerHTML = list.map(b => `<div class="list-group-item d-flex align-items-center gap-2">
            <div class="min-w-0 flex-grow-1">
              <div class="adm-mono">${esc(b.nameservers.join(', ') || '(no servers)')}</div>
              <div class="adm-subtle small">${esc(fmtDate(b.time))}${b.search.length ? ' · ' + esc(b.search.join(' ')) : ''}</div>
            </div>
            <button type="button" class="btn btn-sm btn-outline-secondary" data-restore="${esc(b.id)}">Restore</button>
          </div>`).join('');
    }

    function renderState(data) {
        current = data;
        renderEnv(data.environment);
        $('net-path').textContent = data.environment.path + (data.managed_by_ui ? ' · managed by Ansible UI' : '');
        $('net-raw').textContent = data.raw || '(empty)';
        renderBackups(data.backups || []);
        fill(data);
    }

    async function load() {
        try {
            renderState(await api('/api/admin/network/dns'));
        } catch (e) {
            $('net-raw').textContent = '';
            $('net-env').hidden = false;
            $('net-env').className = 'net-env net-env-danger';
            $('net-env').innerHTML = `<i class="bi bi-x-octagon"></i><div>${esc(e.message)}</div>`;
        }
    }

    function resultTable(res) {
        const rows = res.servers.map(r => `<tr>
            <td class="adm-mono">${esc(r.server)}</td>
            <td>${r.ok ? '<span class="net-ok"><i class="bi bi-check-circle-fill"></i>OK</span>' : `<span class="net-bad"><i class="bi bi-x-circle-fill"></i>${esc(r.rcode)}</span>`}</td>
            <td class="adm-mono">${esc((r.answers || []).slice(0, 3).join(', ') || '—')}</td>
            <td class="text-end">${r.ms != null ? esc(r.ms) + ' ms' : '—'}</td></tr>`).join('');
        const sys = res.system;
        return `<table class="table table-sm adm-table net-results"><thead><tr><th>Server</th><th>Result for ${esc(res.name)}</th><th>Addresses</th><th class="text-end">Time</th></tr></thead>
            <tbody>${rows}
            ${sys ? `<tr class="net-sys"><td>System resolver <span class="adm-subtle">(current)</span></td>
                <td>${sys.ok ? '<span class="net-ok"><i class="bi bi-check-circle-fill"></i>OK</span>' : `<span class="net-bad"><i class="bi bi-x-circle-fill"></i>${esc(sys.error || 'failed')}</span>`}</td>
                <td class="adm-mono">${esc((sys.answers || []).slice(0, 3).join(', ') || '—')}</td><td class="text-end">${esc(sys.ms)} ms</td></tr>` : ''}
            </tbody></table>`;
    }

    function markRows(servers) {
        const by = Object.fromEntries(servers.map(r => [r.server, r]));
        document.querySelectorAll('#net-ns-list [data-ns-row]').forEach(row => {
            const r = by[row.querySelector('[data-ns]').value.trim()];
            const st = row.querySelector('[data-ns-state]');
            st.innerHTML = r ? (r.ok ? `<span class="net-ok" title="${esc(r.ms)} ms"><i class="bi bi-check-circle-fill"></i>${esc(r.ms)} ms</span>`
                : `<span class="net-bad" title="${esc(r.rcode)}"><i class="bi bi-x-circle-fill"></i>${esc(r.rcode.split(' (')[0])}</span>`) : '';
        });
    }

    async function test() {
        const cfg = collect();
        const errs = validate(cfg);
        if (errs.length) { showToast(errs[0], 'error'); return; }
        const btn = $('net-test');
        setBusy(btn, true, 'Testing…');
        try {
            const res = await api('/api/admin/network/dns/test', { method: 'POST', body: { nameservers: cfg.nameservers, name: $('net-test-name').value.trim() } });
            $('net-test-results').innerHTML = resultTable(res);
            markRows(res.servers);
        } catch (e) {
            $('net-test-results').innerHTML = `<div class="text-danger small">${esc(e.message)}</div>`;
        } finally { setBusy(btn, false); }
    }

    async function applyChanges(confirmUnreachable = false) {
        const cfg = collect();
        const env = current.environment;
        const keep = canKeep(env) ? $('net-keep').checked : null;
        if (!confirmUnreachable) {
            const ok = await confirmDialog({
                title: 'Apply DNS settings?',
                html: `<p class="mb-2">The container will use:</p>
                    <dl class="adm-kv mb-2"><dt>DNS servers</dt><dd class="adm-mono">${esc(cfg.nameservers.join(', '))}</dd>
                    <dt>Search</dt><dd class="adm-mono">${esc(cfg.search.join(' ') || '—')}</dd>
                    <dt>Options</dt><dd class="adm-mono">${esc(cfg.options.join(' ') || '—')}</dd></dl>
                    <p class="adm-subtle mb-0">Affects new playbook runs, package installs and Galaxy downloads. The current file is backed up first.
                    ${env.kind === 'lxc' && !keep ? '<br><b>Proxmox will restore its own DNS settings when the container restarts.</b>' : ''}
                    ${env.kind === 'docker' && !keep ? '<br><b>Docker restores the docker-compose DNS when the container is re-created.</b>' : ''}
                    ${env.kind === 'docker' ? '<br><b>Docker restores its DNS when the container is recreated.</b>' : ''}</p>`,
                confirmText: 'Apply',
            });
            if (!ok) return;
        }
        const btn = $('net-apply');
        setBusy(btn, true, 'Applying…');
        try {
            const res = await api('/api/admin/network/dns', {
                method: 'PUT',
                body: { ...cfg, keep_after_restart: keep, test_name: $('net-test-name').value.trim() || 'pypi.org', confirm_unreachable: confirmUnreachable },
            });
            renderState(res);
            $('net-test-results').innerHTML = resultTable({ name: $('net-test-name').value.trim(), servers: res.tests, system: res.system });
            markRows(res.tests);
            showToast(res.system.ok ? 'DNS settings applied — lookups work' : 'DNS settings applied, but the system lookup failed', res.system.ok ? 'success' : 'warning',
                { context: { kind: 'Page', name: 'Settings › Network & DNS', url: '/settings#tab-network' } });
        } catch (e) {
            if (e.status === 409) {
                setBusy(btn, false);
                const force = await confirmDialog({
                    title: 'No DNS server answered',
                    html: `<p>${esc(e.message)}</p><p class="adm-subtle mb-0">Apply anyway only if you know these servers will be reachable (for example after a firewall change).</p>`,
                    confirmText: 'Apply anyway', danger: true, requireText: 'APPLY',
                });
                if (force) return applyChanges(true);
                return;
            }
            showToast(e.message, 'error');
        } finally { setBusy(btn, false); dirtyCheck(); }
    }

    async function restore(id) {
        const b = (current.backups || []).find(x => x.id === id);
        const ok = await confirmDialog({
            title: 'Restore this version?',
            html: `<p class="mb-1">DNS servers <span class="adm-mono">${esc(b?.nameservers.join(', ') || '')}</span></p>
                   <p class="adm-subtle mb-0">The current file is backed up first.</p>`,
            confirmText: 'Restore',
        });
        if (!ok) return;
        try {
            renderState(await api('/api/admin/network/dns/restore', { method: 'POST', body: { backup_id: id } }));
            showToast('Previous DNS settings restored', 'success');
        } catch (e) { showToast(e.message, 'error'); }
    }

    // ── wiring ────────────────────────────────────────────────────────────
    function bind() {
        for (const [name, [lo, hi]] of Object.entries(NUMS)) {
            const sel = document.querySelector(`#tab-network [data-num="${name}"]`);
            for (let v = lo; v <= hi; v++) sel.insertAdjacentHTML('beforeend', `<option value="${v}">${v}${name === 'timeout' ? ' s' : ''}</option>`);
        }
        const list = $('net-ns-list');
        list.addEventListener('input', e => { if (e.target.matches('[data-ns]')) { e.target.closest('[data-ns-row]').querySelector('[data-ns-state]').innerHTML = ''; dirtyCheck(); } });
        list.addEventListener('click', e => {
            if (!e.target.closest('[data-ns-del]')) return;
            const rows = list.querySelectorAll('[data-ns-row]');
            if (rows.length === 1) rows[0].querySelector('[data-ns]').value = '';
            else e.target.closest('[data-ns-row]').remove();
            renderIndex(); dirtyCheck();
        });
        $('net-ns-add').addEventListener('click', () => {
            list.insertAdjacentHTML('beforeend', nsRow());
            renderIndex(); dirtyCheck();
            list.querySelector('[data-ns-row]:last-child [data-ns]').focus();
        });
        $('net-presets').addEventListener('click', e => {
            const p = e.target.closest('[data-preset]')?.dataset.preset;
            if (!p) return;
            const vals = p === 'current' ? current.nameservers : p.split(',');
            list.innerHTML = vals.slice(0, MAX_NS).map(nsRow).join('') || nsRow();
            renderIndex(); dirtyCheck();
        });
        const si = $('net-search-input');
        si.addEventListener('keydown', e => {
            if ((e.key === 'Enter' || e.key === ',' || e.key === ' ') && si.value.trim()) { e.preventDefault(); addSearch(si.value); si.value = ''; }
            else if (e.key === 'Backspace' && !si.value && search.length) { search.pop(); renderChips(); dirtyCheck(); }
        });
        si.addEventListener('blur', () => { if (si.value.trim()) { addSearch(si.value); si.value = ''; } });
        $('net-search').addEventListener('click', e => {
            const d = e.target.closest('[data-chip-del]');
            if (d) { search.splice(+d.dataset.chipDel, 1); renderChips(); dirtyCheck(); } else si.focus();
        });
        document.querySelectorAll('#tab-network [data-flag], #tab-network [data-num], #net-keep').forEach(el => el.addEventListener('change', dirtyCheck));
        $('net-test').addEventListener('click', test);
        $('net-test-name').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); test(); } });
        $('net-apply').addEventListener('click', () => applyChanges(false));
        $('net-reset').addEventListener('click', () => { fill(current); $('net-test-results').innerHTML = ''; });
        $('net-reload').addEventListener('click', load);
        $('net-backups').addEventListener('click', e => { const id = e.target.closest('[data-restore]')?.dataset.restore; if (id) restore(id); });
    }

    function init() {
        if (!started) { started = true; bind(); }
        load();
    }

    window.SettingsNetwork = { init };
})();
