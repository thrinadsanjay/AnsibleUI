/**
 * Playbook page — Run Settings card and workspace layout.
 *
 * The compact selectors in the Run Settings card drive the full controls that
 * live in the "Configure Run" dialog (#executionContextModal), so all existing
 * inventory / SSH logic in playbook.js keeps working unchanged:
 *   #rs-target  ↔ #target-type          (group / specific hosts open the floating picker,
 *                                        which drives #target-group / .host-checkbox)
 *   #rs-source  ↔ #use-master-inventory
 *   #rs-ssh     ↔ input[name=ssh-mode]  (vault / manual open the dialog)
 *
 * It also sizes the two-column workspace to the viewport so the Variables
 * panel scrolls on its own and the Execute button is always in view.
 */
(function () {
    'use strict';

    const $ = id => document.getElementById(id);
    let lastTarget = '';
    let lastSsh = 'none';

    function openDialog() {
        if (typeof openExecutionContextModal === 'function') openExecutionContextModal();
    }

    // ── controls → card ───────────────────────────────────────────────────
    function syncCard() {
        const target = $('target-type')?.value || '';
        if ($('rs-target')) $('rs-target').value = target;
        // the host count lives in the option text; the help line only shows group / host details
        const count = window.currentInventory?.hosts?.length;
        const allOpt = $('rs-target')?.querySelector('option[value="all"]');
        if (allOpt) allOpt.textContent = count ? `All hosts (${count})` : 'All hosts';
        const targetHelp = $('execution-context-summary-targets')?.parentElement;
        if (targetHelp) targetHelp.toggleAttribute('data-empty', !target || target === 'all' || target === 'localhost');
        lastTarget = target;
        const err = typeof targetSelectionError === 'function' ? targetSelectionError() : '';
        if (!err) { $('rs-target')?.classList.remove('is-invalid'); if ($('rs-target-error')) $('rs-target-error').hidden = true; }
        const picking = target === 'group' || target === 'hosts';
        const editTargets = $('rs-edit-targets');
        if (editTargets) editTargets.hidden = !picking;
        const pick = $('rs-pick');
        if (pick) {
            pick.hidden = !picking;
            pick.title = target === 'group' ? 'Choose a host group' : 'Choose hosts';
            pick.setAttribute('aria-label', pick.title);
        }
        if (!picking) closePicker(false);
        renderHostCard();

        const useMaster = !!$('use-master-inventory')?.checked;
        if ($('rs-source')) $('rs-source').value = useMaster ? 'master' : 'playbook';

        const ssh = document.querySelector('input[name="ssh-mode"]:checked')?.value || 'none';
        if ($('rs-ssh')) $('rs-ssh').value = ssh;
        lastSsh = ssh;
        const editSsh = $('rs-edit-ssh');
        if (editSsh) editSsh.hidden = ssh === 'none';
        const sshHelp = $('execution-context-summary-ssh')?.parentElement;
        if (sshHelp) sshHelp.toggleAttribute('data-empty', ssh === 'none');
    }

    // Wrap page functions (global declarations in playbook.js) so the card follows every change.
    function wrap(name, after) {
        const orig = window[name];
        if (typeof orig !== 'function') return;
        window[name] = function () {
            const r = orig.apply(this, arguments);
            if (r && typeof r.then === 'function') return r.then(v => { after(); return v; });
            after();
            return r;
        };
    }
    wrap('updateExecutionContextSummary', syncCard);
    wrap('loadInventoryInfo', syncCard);
    wrap('loadInventorySelectors', () => { syncCard(); if (!$('rs-picker')?.hidden) renderPicker(); });

    // ── card → controls ───────────────────────────────────────────────────
    function bindCard() {
        $('rs-target')?.addEventListener('change', ev => {
            const v = ev.target.value;
            const sel = $('target-type');
            if (!sel) return;
            sel.value = v;
            if (typeof toggleTargetSelection === 'function') toggleTargetSelection();
            if (v === 'group' || v === 'hosts') openPicker();
            lastTarget = v;
        });
        $('rs-edit-targets')?.addEventListener('click', openPicker);
        $('rs-pick')?.addEventListener('click', () => ($('rs-picker')?.hidden ? openPicker() : closePicker()));
        bindPicker();
        $('rs-refresh')?.addEventListener('click', async () => {
            await loadSources();
            if (typeof window.showToast === 'function') window.showToast('Inventory reloaded', 'info');
        });

        $('rs-source')?.addEventListener('change', ev => setSource(ev.target.value));
        $('rs-file')?.addEventListener('change', ev => {
            selected[currentSource()] = ev.target.value;
            reloadHosts();
        });

        $('rs-ssh')?.addEventListener('change', ev => {
            const v = ev.target.value;
            const radio = $(`ssh-mode-${v}`);
            if (radio) {
                radio.checked = true;
                if (typeof onSshModeChange === 'function') onSshModeChange();
            }
            if (v !== 'none') openDialog();
            lastSsh = v;
        });
        $('rs-edit-ssh')?.addEventListener('click', openDialog);
        $('executionContextModal')?.addEventListener('hidden.bs.modal', () => { syncCard(); renderFiles(); });
        $('executionContextModal')?.addEventListener('show.bs.modal', () => {
            const names = selectedHosts();
            const el = $('ssh-dlg-targets');
            if (el) el.textContent = !names.length ? 'the target hosts'
                : names.length <= 3 ? names.join(', ') : `${names.slice(0, 2).join(', ')} and ${names.length - 2} more`;
        });
        const info = $('rs-hostinfo');
        if (info) {
            info.addEventListener('keydown', ev => { if (ev.key === 'Escape') ev.currentTarget.blur(); });
            // the sidebar scrolls, so the card is positioned against the viewport
            const place = () => {
                const card = $('rs-hostcard');
                const r = info.getBoundingClientRect();
                const w = Math.min(card.offsetWidth || 360, window.innerWidth - 32);
                card.style.left = `${Math.max(16, Math.min(r.right - w + 12, window.innerWidth - w - 16))}px`;
                const below = r.bottom + 8;
                card.style.top = `${below}px`;
                card.style.maxHeight = `${Math.max(160, window.innerHeight - below - 16)}px`;
            };
            info.addEventListener('mouseenter', place);
            info.addEventListener('focus', place);
        }
    }

    // ── Inventory source + file (discovered on the server) ────────────────
    let sources = null;                                  // {playbook: [...], master: [...], default}
    const selected = { playbook: '', master: '' };       // chosen file per source

    const currentSource = () => ($('use-master-inventory')?.checked ? 'master' : 'playbook');

    const esc = v => String(v ?? '').replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    const folderLabel = src => (src === 'master' ? sources?.master_label : sources?.playbook_label) || src;

    // short label (the closed select is narrow); details go in the tooltip
    const fileLabel = f => `${f.file} (${f.host_count})`;
    function fileTitle(f) {
        const parts = [f.format.toUpperCase(), `${f.host_count} host${f.host_count === 1 ? '' : 's'}`];
        if (f.group_count) parts.push(`${f.group_count} group${f.group_count === 1 ? '' : 's'}`);
        return parts.join(', ');
    }

    function renderFiles() {
        const sel = $('rs-file');
        const srcSel = $('rs-source');
        if (!sel || !sources) return;
        const src = currentSource();
        const files = sources[src] || [];
        if (srcSel) {
            const pbOpt = srcSel.querySelector('option[value="playbook"]');
            if (pbOpt) {
                pbOpt.disabled = !(sources.playbook || []).length;
                pbOpt.textContent = pbOpt.disabled ? 'Playbook (no inventory)' : 'Playbook';
                pbOpt.title = pbOpt.disabled ? 'This playbook folder has no inventory file' : `Files in ${folderLabel('playbook')}/`;
            }
            const mOpt = srcSel.querySelector('option[value="master"]');
            if (mOpt) mOpt.title = `Files in ${folderLabel('master')}/`;
            srcSel.value = src;
        }
        if (!files.length) {
            sel.innerHTML = `<option value="">No inventory files found</option>`;
            sel.disabled = true;
            if ($('rs-file-path')) $('rs-file-path').textContent = '';
            return;
        }
        sel.disabled = files.length === 1;
        sel.innerHTML = `<optgroup label="${esc(folderLabel(src))}/">`
            + files.map(f => `<option value="${esc(f.file)}" title="${esc(fileTitle(f))}">${esc(fileLabel(f))}</option>`).join('')
            + '</optgroup>';
        if (!files.some(f => f.file === selected[src])) {
            selected[src] = src === sources.default?.source && sources.default.file ? sources.default.file
                : (src === 'master' && sources.master_default_file) || files[0].file;
            if (!files.some(f => f.file === selected[src])) selected[src] = files[0].file;
        }
        sel.value = selected[src];
        const cur = files.find(f => f.file === selected[src]);
        sel.title = `${src === 'master' ? sources.master_root : sources.playbook_root}/${selected[src]} — ${fileTitle(cur)}`;
        const path = $('rs-file-path');
        if (path) {
            path.innerHTML = `<i class="bi bi-folder2-open"></i><span>${esc(folderLabel(src))}/<b>${esc(selected[src])}</b></span>`;
            path.title = sel.title;
        }
    }

    async function loadSources() {
        try {
            const r = await fetch(`/api/inventory/sources/${encodeURIComponent(PLAYBOOK_NAME)}`);
            if (!r.ok) throw new Error(`HTTP ${r.status}`);
            sources = await r.json();
        } catch (e) {
            sources = { playbook: [], master: [], default: { source: 'master', file: null } };
        }
        // first load: follow the server's recommendation (playbook inventory when one exists)
        const cb = $('use-master-inventory');
        if (cb && !loadSources.done) {
            cb.checked = sources.default?.source === 'master';
            cb.disabled = !(sources.playbook || []).length;
            loadSources.done = true;
        }
        renderFiles();
        await reloadHosts();
    }

    function setSource(src) {
        const cb = $('use-master-inventory');
        if (!cb) return;
        cb.checked = src === 'master';
        if (typeof toggleInventorySource === 'function') toggleInventorySource();   // also reloads hosts
        renderFiles();
        if (typeof updateExecutionContextSummary === 'function') updateExecutionContextSummary();
    }

    async function reloadHosts() {
        renderFiles();
        if (typeof loadInventorySelectors === 'function') await loadInventorySelectors();
    }

    // ── Target picker (floating, anchored under the Targets row) ─────────
    const inv = () => window.currentInventory || { hosts: [], groups: [] };
    const hostInfo = name => inv().hosts.find(h => h.name === name) || { name };
    const hostBoxes = () => [...document.querySelectorAll('#hosts-checkboxes .host-checkbox')];

    function groupMembers(name, seen = new Set()) {
        if (seen.has(name)) return [];
        seen.add(name);
        const g = inv().groups.find(x => x.name === name);
        if (!g) return [];
        const out = [...(g.hosts || [])];
        for (const c of g.children || []) out.push(...groupMembers(c, seen));
        return [...new Set(out)];
    }

    function selectedHosts() {
        const t = $('target-type')?.value || '';
        if (!t) return [];
        if (t === 'localhost') return ['localhost'];
        if (t === 'group') { const g = $('target-group')?.value; return g ? groupMembers(g) : []; }
        if (t === 'hosts') return hostBoxes().filter(b => b.checked).map(b => b.value);
        return inv().hosts.map(h => h.name);
    }

    const CONN = { ssh: ['SSH', 'bi-terminal'], winrm: ['WinRM', 'bi-windows'], local: ['Local', 'bi-laptop'] };
    function connBadge(c) {
        const [label, icon] = CONN[c] || [String(c || 'ssh').toUpperCase(), 'bi-plug'];
        return `<span class="pb-conn pb-conn-${esc(c || 'ssh')}"><i class="bi ${icon}"></i>${esc(label)}</span>`;
    }
    function hostMeta(h) {
        const addr = h.address && h.address !== h.name ? h.address : '';
        const who = [h.user ? `${h.user}@` : '', addr || (h.user ? h.name : ''), h.port && h.port !== '22' ? `:${h.port}` : ''].join('');
        return who;
    }

    function renderPicker() {
        const list = $('rs-picker-list');
        if (!list) return;
        const mode = $('target-type')?.value;
        const q = ($('rs-picker-q')?.value || '').trim().toLowerCase();
        const picker = $('rs-picker');
        picker.dataset.mode = mode;
        $('rs-picker-title').textContent = mode === 'group' ? 'Choose a host group' : 'Choose hosts';
        if (mode === 'group') {
            const cur = $('target-group')?.value || '';
            const groups = inv().groups.filter(g => !q || g.name.toLowerCase().includes(q)
                || groupMembers(g.name).some(h => h.toLowerCase().includes(q)));
            list.innerHTML = groups.length ? groups.map(g => {
                const members = groupMembers(g.name);
                return `<label class="pb-pick-item">
                    <input type="radio" name="rs-pick-group" value="${esc(g.name)}" ${g.name === cur ? 'checked' : ''}>
                    <span class="pb-pick-main"><span class="pb-pick-name"><i class="bi bi-collection"></i>${esc(g.name)}</span>
                    <span class="pb-pick-meta">${members.length} host${members.length === 1 ? '' : 's'}${members.length ? ' · ' + esc(members.slice(0, 4).join(', ')) + (members.length > 4 ? ', …' : '') : ''}</span></span>
                  </label>`;
            }).join('') : `<div class="pb-pick-empty">${inv().groups.length ? 'No groups match.' : 'This inventory has no groups.'}</div>`;
            $('rs-picker-count').textContent = cur ? `${groupMembers(cur).length} hosts in ${cur}` : 'No group selected';
        } else {
            const checked = new Set(hostBoxes().filter(b => b.checked).map(b => b.value));
            const hosts = inv().hosts.filter(h => !q || [h.name, h.address, h.user, ...(h.groups || [])]
                .some(v => String(v || '').toLowerCase().includes(q)));
            list.innerHTML = hosts.length ? hosts.map(h => `<label class="pb-pick-item">
                    <input type="checkbox" value="${esc(h.name)}" ${checked.has(h.name) ? 'checked' : ''}>
                    <span class="pb-pick-main"><span class="pb-pick-name"><i class="bi bi-pc-display"></i>${esc(h.name)}</span>
                    <span class="pb-pick-meta">${esc(hostMeta(h) || (h.groups || []).join(', ') || '—')}</span></span>
                    ${connBadge(h.connection)}
                  </label>`).join('')
                : `<div class="pb-pick-empty">${inv().hosts.length ? 'No hosts match.' : 'This inventory has no hosts.'}</div>`;
            $('rs-picker-count').textContent = `${checked.size} of ${inv().hosts.length} selected`;
        }
    }

    function openPicker() {
        const picker = $('rs-picker');
        const mode = $('target-type')?.value;
        if (!picker || (mode !== 'group' && mode !== 'hosts')) return;
        if ($('rs-picker-q')) $('rs-picker-q').value = '';
        renderPicker();
        picker.hidden = false;
        $('rs-pick')?.setAttribute('aria-expanded', 'true');
        setTimeout(() => (picker.querySelector('input:checked') || $('rs-picker-q'))?.focus(), 30);
    }

    function closePicker(refocus = true) {
        const picker = $('rs-picker');
        if (!picker || picker.hidden) return;
        picker.hidden = true;
        $('rs-pick')?.setAttribute('aria-expanded', 'false');
        if (typeof updateTargetsPreview === 'function') updateTargetsPreview();
        if (refocus) $('rs-pick')?.focus();
    }

    function bindPicker() {
        const picker = $('rs-picker');
        if (!picker) return;
        $('rs-picker-q')?.addEventListener('input', renderPicker);
        $('rs-picker-list')?.addEventListener('change', ev => {
            const el = ev.target;
            if (el.name === 'rs-pick-group') {
                if ($('target-group')) $('target-group').value = el.value;
            } else {
                const box = hostBoxes().find(b => b.value === el.value);
                if (box) box.checked = el.checked;
            }
            if (typeof updateTargetsPreview === 'function') updateTargetsPreview();
            renderPicker();
            picker.querySelector(`input[value="${CSS.escape(el.value)}"]`)?.focus();
        });
        picker.addEventListener('click', ev => {
            const act = ev.target.closest('[data-picker]')?.dataset.picker;
            if (!act) return;
            if (act === 'close') return closePicker();
            const visible = new Set([...picker.querySelectorAll('.pb-pick-item input')].map(i => i.value));
            hostBoxes().forEach(b => { if (visible.has(b.value)) b.checked = act === 'all'; });
            if (typeof updateTargetsPreview === 'function') updateTargetsPreview();
            renderPicker();
        });
        picker.addEventListener('keydown', ev => { if (ev.key === 'Escape') { ev.stopPropagation(); closePicker(); } });
        document.addEventListener('mousedown', ev => {
            if (picker.hidden) return;
            if (picker.contains(ev.target) || ev.target.closest('#rs-pick, #rs-target, #rs-edit-targets')) return;
            closePicker(false);
        });
    }

    // ── Hover card: selected hosts with connection details ────────────────
    function renderHostCard() {
        const card = $('rs-hostcard');
        if (!card) return;
        const names = selectedHosts();
        const max = 12;
        const rows = names.slice(0, max).map(n => {
            const h = n === 'localhost' && !inv().hosts.some(x => x.name === n) ? { name: n, connection: 'local' } : hostInfo(n);
            return `<tr><td class="pb-hc-name" title="${esc(h.name)}">${esc(h.name)}</td><td title="${esc(h.address || '')}">${esc(h.address || '—')}</td>
                    <td>${esc(h.user || '—')}</td><td>${esc(h.port || (h.connection === 'ssh' ? '22' : '—'))}</td><td>${connBadge(h.connection)}</td></tr>`;
        }).join('');
        const chosen = window.RunSettings?.inventory();
        card.innerHTML = names.length
            ? `<div class="pb-hc-head">${names.length} target host${names.length === 1 ? '' : 's'}${chosen?.file ? ` · <span>${esc(chosen.file)}</span>` : ''}</div>
               <table class="pb-hc-table"><thead><tr><th>Host</th><th>Address</th><th>User</th><th>Port</th><th>Type</th></tr></thead><tbody>${rows}</tbody></table>
               ${names.length > max ? `<div class="pb-hc-more">+${names.length - max} more</div>` : ''}`
            : '<div class="pb-hc-head">No hosts selected</div>';
        const info = $('rs-hostinfo');
        if (info) info.classList.toggle('is-empty', !names.length);
    }

    /** {source, file} chosen in the card — used by loadInventorySelectors() and the run request. */
    window.RunSettings = {
        groupMembers: name => groupMembers(name),
        inventory() {
            const src = currentSource();
            return { source: src, file: selected[src] || null };
        },
    };

    // ── Variables sections: expand / collapse all ─────────────────────────
    function bindSections() {
        const btn = $('vf-toggle-all');
        if (!btn) return;
        const sections = () => [...document.querySelectorAll('#variables-section details[data-section]')];
        const refresh = () => {
            const anyOpen = sections().some(d => d.open);
            btn.innerHTML = `<i class="bi ${anyOpen ? 'bi-arrows-collapse' : 'bi-arrows-expand'}"></i>`;
            btn.title = anyOpen ? 'Collapse all sections' : 'Expand all sections';
            btn.setAttribute('aria-label', btn.title);
        };
        btn.addEventListener('click', () => {
            const open = !sections().some(d => d.open);
            sections().forEach(d => { d.open = open; });
            refresh();
        });
        sections().forEach(d => d.addEventListener('toggle', refresh));
        refresh();
    }

    // ── Workspace height: fill the viewport below the page header ─────────
    function sizeWorkspace() {
        const ws = $('pb-workspace');
        if (!ws) return;
        if (window.innerWidth < 1200) { ws.style.removeProperty('--pb-ws-height'); return; }
        const footer = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--footer-height')) || 0;
        const top = ws.getBoundingClientRect().top + window.scrollY;
        const h = Math.max(520, window.innerHeight - top - footer - 16);
        ws.style.setProperty('--pb-ws-height', `${h}px`);
    }

    document.addEventListener('DOMContentLoaded', () => {
        bindCard();
        bindSections();
        syncCard();
        loadSources();
        sizeWorkspace();
        window.addEventListener('resize', sizeWorkspace);
        // panels above the workspace (insights / metadata) can open and close
        const ws = $('pb-workspace');
        if (ws && window.ResizeObserver) {
            const ro = new ResizeObserver(sizeWorkspace);
            const container = ws.closest('.container-fluid') || ws.parentElement;
            for (const el of container.children) {
                if (el.contains(ws)) break;
                ro.observe(el);
            }
            ro.observe(document.querySelector('.content-header') || document.body);
        }
    });
})();
