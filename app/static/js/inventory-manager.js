/**
 * Inventory Manager (templates/pages/inventory.html)
 *
 * The inventory file text is the single source of truth. The visual parts
 * (tree, details, forms) are a parsed view of it, and every visual action is a
 * small line-level edit of that text — comments, ordering and formatting of the
 * rest of the file are kept. The Raw INI editor edits the same text, so both
 * views are always in sync.
 *
 *   saved  – text as last read from / written to the server (+ etag)
 *   draft  – text being edited; differs from saved → "Unsaved changes"
 *
 * Visual actions save immediately when there are no other unsaved changes;
 * otherwise they are added to the draft and saved with it. Saves send the
 * etag, so a file changed by someone else is never silently overwritten.
 */
(function () {
    'use strict';

    const $ = id => document.getElementById(id);
    const GUEST = !!window.INV_IS_GUEST;
    const esc = v => String(v ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    const NAME_RE = /^[A-Za-z0-9_.\-]+$/;
    const HOST_RE = /^[A-Za-z0-9_.\-:\[\]@]+$/;
    const VAR_RE = /^[A-Za-z_][A-Za-z0-9_]*$/;
    const SECRET_RE = /(pass|secret|token|vault|private_key(?!_file)|api_key)/i;
    const CONN_KEYS = ['ansible_host', 'ansible_port', 'ansible_user', 'ansible_connection'];
    const PAGE = 25;

    const S = {
        scope: 'master', playbook: '', playbooks: [], allPlaybooks: [],
        saved: '', etag: null, draft: '', format: 'ini', file: null,
        model: emptyModel(),
        sel: null,                    // {type: 'group'|'host', name}
        left: 'groups', q: '', expanded: new Set(['all']), leftLimit: 300,
        tab: { group: 'hosts', host: 'overview' },
        hostQ: '', hostPage: 0, hostSort: { key: 'name', dir: 1 }, checked: new Set(),
        editor: 'visual', errors: [], loading: false,
    };

    // ═════════════════════════════════════════════════════════════════════
    //  INI text model
    // ═════════════════════════════════════════════════════════════════════

    function emptyModel() {
        return { groups: new Map([['all', grp('all')], ['ungrouped', grp('ungrouped')]]), hosts: new Map() };
    }
    function grp(name) { return { name, hosts: [], children: [], vars: {}, line: null }; }

    /** shlex-like split of a host line; returns {name, vars} or null. */
    function splitHostLine(text) {
        const tokens = [];
        let cur = '', quote = null, started = false;
        for (let i = 0; i < text.length; i++) {
            const c = text[i];
            if (quote) {
                if (c === quote) quote = null; else cur += c;
                continue;
            }
            if (c === '"' || c === "'") { quote = c; started = true; continue; }
            if (c === '#' && !started && !cur) break;               // trailing comment
            if (/\s/.test(c)) { if (started) { tokens.push(cur); cur = ''; started = false; } continue; }
            cur += c; started = true;
        }
        if (started) tokens.push(cur);
        if (!tokens.length) return null;
        const vars = {};
        for (const t of tokens.slice(1)) {
            const i = t.indexOf('=');
            if (i > 0) vars[t.slice(0, i)] = t.slice(i + 1);
        }
        return { name: tokens[0], vars };
    }

    function quoteVal(v) {
        v = String(v ?? '');
        if (v === '' ) return '""';
        return /[\s"'#]/.test(v) ? `"${v.replace(/\\/g, '\\\\').replace(/"/g, '\\"')}"` : v;
    }
    function hostLine(name, vars) {
        return [name, ...Object.entries(vars || {}).map(([k, v]) => `${k}=${quoteVal(v)}`)].join(' ');
    }

    /** Sections of the text: [{name, kind, header (line idx | -1), body:[idx...]}]. */
    function sections(lines) {
        const out = [{ name: 'ungrouped', kind: 'hosts', header: -1, body: [], implicit: true }];
        lines.forEach((raw, i) => {
            const line = raw.trim();
            const m = /^\[([^\]:\s]+)(?::(vars|children))?\]/.exec(line);
            if (m && line.startsWith('[')) { out.push({ name: m[1], kind: m[2] || 'hosts', header: i, body: [] }); return; }
            out[out.length - 1].body.push(i);
        });
        return out;
    }
    const isContent = l => { const t = l.trim(); return t && !t.startsWith('#') && !t.startsWith(';'); };

    function parseIni(text) {
        const model = emptyModel();
        const lines = text.split('\n');
        const ensure = n => { if (!model.groups.has(n)) model.groups.set(n, grp(n)); return model.groups.get(n); };
        for (const sec of sections(lines)) {
            const g = ensure(sec.name);
            if (g.line == null && sec.header >= 0) g.line = sec.header + 1;
            for (const i of sec.body) {
                if (!isContent(lines[i])) continue;
                const line = lines[i].trim();
                if (sec.kind === 'vars') {
                    const k = line.indexOf('=');
                    if (k > 0) g.vars[line.slice(0, k).trim()] = line.slice(k + 1).trim().replace(/^(['"])(.*)\1$/, '$2');
                } else if (sec.kind === 'children') {
                    const c = line.split(/\s/)[0];
                    if (!g.children.includes(c)) g.children.push(c);
                    ensure(c);
                } else {
                    const h = splitHostLine(line);
                    if (!h) continue;
                    if (!model.hosts.has(h.name)) model.hosts.set(h.name, { name: h.name, vars: {}, groups: [], line: i + 1 });
                    const host = model.hosts.get(h.name);
                    Object.assign(host.vars, h.vars);
                    if (!host.groups.includes(sec.name)) host.groups.push(sec.name);
                    if (!g.hosts.includes(h.name)) g.hosts.push(h.name);
                }
            }
        }
        // hosts only listed under [all] are ungrouped as far as Ansible is concerned
        for (const h of model.hosts.values()) {
            if (h.groups.every(n => n === 'all' || n === 'ungrouped') && !model.groups.get('ungrouped').hosts.includes(h.name)) {
                if (h.groups.includes('all')) model.groups.get('ungrouped').hosts.push(h.name);
            }
        }
        return model;
    }

    /** Model from the server's parse (YAML inventories are shown read-only). */
    function modelFromServer(data) {
        const model = emptyModel();
        for (const g of data.groups || []) {
            const x = model.groups.get(g.name) || grp(g.name);
            x.hosts = [...g.hosts]; x.children = [...g.children]; x.vars = { ...g.variables };
            model.groups.set(g.name, x);
        }
        for (const h of data.hosts || []) {
            const vars = { ...h.variables };
            CONN_KEYS.forEach(k => { if (h[k] != null && h[k] !== '') vars[k] = String(h[k]); });
            model.hosts.set(h.name, { name: h.name, vars, groups: [] });
        }
        for (const g of model.groups.values()) for (const n of g.hosts) model.hosts.get(n)?.groups.push(g.name);
        for (const h of model.hosts.values()) if (!h.groups.length) { h.groups.push('ungrouped'); model.groups.get('ungrouped').hosts.push(h.name); }
        return model;
    }

    // ── line-level edits (each returns new text) ──────────────────────────
    const Edit = {
        _lines: t => t.replace(/\r\n/g, '\n').split('\n'),
        _join: lines => lines.join('\n').replace(/\n{3,}/g, '\n\n'),
        _find: (lines, name, kind) => sections(lines).filter(s => s.name === name && s.kind === kind && !s.implicit),
        _insertAt(lines, sec) {                      // after the last non-blank body line
            let at = sec.header + 1;
            for (const i of sec.body) if (lines[i].trim()) at = i + 1;
            return at;
        },
        _ensure(lines, name, kind) {
            let sec = this._find(lines, name, kind)[0];
            if (sec) return sec;
            while (lines.length && !lines[lines.length - 1].trim()) lines.pop();
            if (lines.length) lines.push('');
            lines.push(kind === 'hosts' ? `[${name}]` : `[${name}:${kind}]`);
            lines.push('');
            return this._find(lines, name, kind)[0];
        },
        _append(lines, name, kind, text) {
            if (name === 'ungrouped' && kind === 'hosts' && !this._find(lines, 'ungrouped', 'hosts').length) {
                // hosts before the first section are ungrouped; keep them there if that's where they live
                const top = sections(lines)[0];
                if (top.body.some(i => isContent(lines[i]))) {
                    lines.splice(this._insertAt(lines, { header: -1, body: top.body }), 0, text);
                    return;
                }
            }
            const sec = this._ensure(lines, name, kind);
            lines.splice(this._insertAt(lines, sec), 0, text);
        },
        _occurrences(lines, host) {                  // [{i, group}]
            const out = [];
            for (const sec of sections(lines)) {
                if (sec.kind !== 'hosts') continue;
                for (const i of sec.body) {
                    if (!isContent(lines[i])) continue;
                    const h = splitHostLine(lines[i].trim());
                    if (h && h.name === host) out.push({ i, group: sec.name });
                }
            }
            return out;
        },
        _replaceSectionBody(lines, name, kind, bodyLines) {
            const secs = this._find(lines, name, kind);
            // drop every section of this kind, then write one at the first position (or at the end)
            const pos = secs.length ? secs[0].header : -1;
            for (const sec of [...secs].reverse()) {
                const end = sec.body.length ? sec.body[sec.body.length - 1] + 1 : sec.header + 1;
                lines.splice(sec.header, end - sec.header);
            }
            if (!bodyLines.length) return;
            const block = [kind === 'hosts' ? `[${name}]` : `[${name}:${kind}]`, ...bodyLines, ''];
            if (pos >= 0) lines.splice(pos, 0, ...block);
            else {
                while (lines.length && !lines[lines.length - 1].trim()) lines.pop();
                if (lines.length) lines.push('');
                lines.push(...block);
            }
        },

        addGroup(text, name, parent) {
            const lines = this._lines(text);
            this._ensure(lines, name, 'hosts');
            if (parent && parent !== 'all') this._append(lines, parent, 'children', name);
            return this._join(lines);
        },
        renameGroup(text, from, to) {
            const lines = this._lines(text);
            for (const sec of sections(lines)) {
                if (sec.name === from && !sec.implicit) {
                    lines[sec.header] = lines[sec.header].replace(`[${from}`, `[${to}`);
                }
                if (sec.kind === 'children') {
                    for (const i of sec.body) if (lines[i].trim() === from) lines[i] = lines[i].replace(from, to);
                }
            }
            return this._join(lines);
        },
        duplicateGroup(text, from, to) {
            const lines = this._lines(text);
            const copies = [];
            for (const sec of sections(lines)) {
                if (sec.name !== from || sec.implicit) continue;
                copies.push(lines[sec.header].replace(`[${from}`, `[${to}`), ...sec.body.map(i => lines[i]).filter(l => l.trim()), '');
            }
            const parents = sections(lines).filter(s => s.kind === 'children' && s.body.some(i => lines[i].trim() === from)).map(s => s.name);
            while (lines.length && !lines[lines.length - 1].trim()) lines.pop();
            lines.push('', ...(copies.length ? copies : [`[${to}]`, '']));
            for (const p of parents) this._append(lines, p, 'children', to);
            return this._join(lines);
        },
        deleteGroup(text, name, keepHosts) {
            let lines = this._lines(text);
            const orphanLines = [];
            const secs = sections(lines).filter(s => s.name === name && !s.implicit);
            const members = new Set();
            for (const sec of secs) if (sec.kind === 'hosts') for (const i of sec.body) {
                const h = isContent(lines[i]) && splitHostLine(lines[i].trim());
                if (h) { members.add(h.name); orphanLines.push(lines[i].trim()); }
            }
            for (const sec of [...secs].reverse()) {
                const end = sec.body.length ? sec.body[sec.body.length - 1] + 1 : sec.header + 1;
                lines.splice(sec.header, end - sec.header);
            }
            // drop it from other groups' children
            for (const sec of sections(lines).reverse()) {
                if (sec.kind !== 'children') continue;
                for (const i of [...sec.body].reverse()) if (lines[i].trim() === name) lines.splice(i, 1);
            }
            if (keepHosts) {
                for (const h of members) {
                    if (this._occurrences(lines, h).length) continue;
                    this._append(lines, 'ungrouped', 'hosts', orphanLines.find(l => splitHostLine(l)?.name === h));
                }
            }
            return this._join(lines);
        },
        setGroupVars(text, name, vars) {
            const lines = this._lines(text);
            this._replaceSectionBody(lines, name, 'vars', Object.entries(vars).map(([k, v]) => `${k}=${v}`));
            return this._join(lines);
        },
        setChildren(text, name, children) {
            const lines = this._lines(text);
            this._replaceSectionBody(lines, name, 'children', children);
            return this._join(lines);
        },
        /** Put *host* (renamed to *to*) with *vars* in exactly *groups*, keeping existing line positions. */
        writeHost(text, host, to, vars, groups) {
            const lines = this._lines(text);
            const want = groups.length ? [...new Set(groups)] : ['ungrouped'];
            const occ = this._occurrences(lines, host).map(o => ({ ...o, group: o.group === 'all' ? 'ungrouped' : o.group }));
            const keep = occ.filter(o => want.includes(o.group));
            const seen = new Set();
            let full = false;
            for (const o of keep) {
                if (seen.has(o.group)) { lines[o.i] = null; continue; }   // duplicate line in the same group
                seen.add(o.group);
                lines[o.i] = full ? to : hostLine(to, vars);
                full = true;
            }
            for (const o of occ) if (!want.includes(o.group)) lines[o.i] = null;
            const kept = lines.filter(l => l !== null);
            for (const g of want) {
                if (seen.has(g)) continue;
                this._append(kept, g, 'hosts', full ? to : hostLine(to, vars));
                full = true;
            }
            return this._join(kept);
        },
        deleteHost(text, host) {
            const lines = this._lines(text);
            for (const o of this._occurrences(lines, host).reverse()) lines.splice(o.i, 1);
            return this._join(lines);
        },
        removeFromGroup(text, host, group, allGroups) {
            const rest = allGroups.filter(g => g !== group);
            return this.writeHost(text, host, host, S.model.hosts.get(host)?.vars || {}, rest);
        },
    };

    // ═════════════════════════════════════════════════════════════════════
    //  Validation + highlighting (server validates again on save)
    // ═════════════════════════════════════════════════════════════════════

    function validateIni(text) {
        const errors = [];
        let kind = 'hosts';
        text.split('\n').forEach((raw, idx) => {
            const line = raw.trim(), no = idx + 1;
            if (!line || line.startsWith('#') || line.startsWith(';')) return;
            if (line.startsWith('[')) {
                const m = /^\[([A-Za-z0-9_.\-]+)(?::(vars|children))?\]\s*(?:[#;].*)?$/.exec(line);
                if (!m) { errors.push({ line: no, message: `Malformed section header: ${line.slice(0, 60)}` }); kind = 'invalid'; }
                else kind = m[2] || 'hosts';
                return;
            }
            if (kind === 'invalid') return;
            if (kind === 'vars') {
                const key = line.split('=')[0].trim();
                if (!line.includes('=') || !VAR_RE.test(key)) errors.push({ line: no, message: 'Group variables must be key=value with a valid variable name' });
                return;
            }
            if (kind === 'children') {
                if (!NAME_RE.test(line.split('#')[0].trim())) errors.push({ line: no, message: `Child entries must be a single group name: ${line.slice(0, 60)}` });
                return;
            }
            if ((line.split('"').length - 1) % 2 || (line.split("'").length - 1) % 2) { errors.push({ line: no, message: 'Unbalanced quotes in host line' }); return; }
            const h = splitHostLine(line);
            if (!h) return;
            if (!HOST_RE.test(h.name) || h.name.includes('=')) { errors.push({ line: no, message: `Invalid host name: ${h.name.slice(0, 60)}` }); return; }
            const bad = line.slice(line.indexOf(h.name) + h.name.length).trim().split(/\s+(?=(?:[^"']|"[^"]*"|'[^']*')*$)/)
                .filter(Boolean).find(p => !p.startsWith('#') && (!p.includes('=') || !VAR_RE.test(p.split('=')[0])));
            if (bad && !bad.startsWith('#')) errors.push({ line: no, message: `Host variables must be key=value (got '${bad.slice(0, 40)}')` });
        });
        return errors;
    }

    /** Preview copy of a line with secret-looking values replaced (the Raw editor stays exact). */
    function maskLine(raw) {
        return raw.replace(/(^|\s)([A-Za-z_][A-Za-z0-9_]*)(\s*[=:]\s*)("[^"]*"|'[^']*'|\S+)/g,
            (m, sp, k, eq, v) => SECRET_RE.test(k) && !/^\s*$/.test(v) ? `${sp}${k}${eq}********` : m);
    }

    function highlightLine(raw, fmt) {
        const t = raw.trim();
        if (!t) return '';
        if (t.startsWith('#') || t.startsWith(';')) return `<span class="tk-c">${esc(raw)}</span>`;
        if (fmt === 'yaml') {
            const m = /^(\s*-?\s*)([^:#]+?)(:)(.*)$/.exec(raw);
            return m ? `${esc(m[1])}<span class="tk-k">${esc(m[2])}</span>${esc(m[3])}<span class="tk-v">${esc(m[4])}</span>` : esc(raw);
        }
        if (t.startsWith('[')) return `<span class="tk-h">${esc(raw)}</span>`;
        // host / key=value tokens
        return esc(raw).replace(/(^|\s)([A-Za-z_][A-Za-z0-9_]*)(=)("[^"]*"|'[^']*'|\S*)/g,
            (_, sp, k, eq, v) => `${sp}<span class="tk-k">${k}</span><span class="tk-o">${eq}</span><span class="tk-v">${v}</span>`)
            .replace(/^(\s*)([^\s<]+)/, (m0, sp, name) => name.includes('=') ? m0 : `${sp}<span class="tk-n">${name}</span>`);
    }

    function codeHtml(lines, numbers, errLines) {
        return lines.map((l, i) => {
            const no = numbers ? numbers[i] : i + 1;
            const err = errLines?.has(no) ? ' tk-err' : '';
            return `<div class="inv-code-line${err}"><span class="inv-ln">${no ?? ''}</span><span class="inv-lc">${highlightLine(l, S.format) || '&nbsp;'}</span></div>`;
        }).join('');
    }

    // ═════════════════════════════════════════════════════════════════════
    //  Server I/O
    // ═════════════════════════════════════════════════════════════════════

    async function api(url, opts = {}) {
        const r = await fetch(url, { headers: { 'Content-Type': 'application/json' }, ...opts });
        let body = null;
        try { body = await r.json(); } catch { /* empty */ }
        if (!r.ok) {
            const d = body?.detail;
            const err = new Error((d && (d.message || (typeof d === 'string' ? d : null))) || `Request failed (${r.status})`);
            err.status = r.status; err.detail = d;
            throw err;
        }
        return body;
    }

    const docUrl = () => S.scope === 'master' ? '/api/inventory/master' : `/api/inventory/playbook/${encodeURIComponent(S.playbook)}`;
    const dirty = () => S.draft !== S.saved;
    const editable = () => !GUEST && S.format === 'ini' && (S.scope === 'master' || !!S.playbook);

    async function loadDoc({ keepSel = true } = {}) {
        if (S.scope === 'playbook' && !S.playbook) { setDoc(null); return; }
        S.loading = true; renderDetails();
        try {
            const data = await api(docUrl());
            setDoc(data, keepSel);
        } catch (e) {
            alertBar(`Could not load the inventory: ${esc(e.message)}`, 'error');
            setDoc(null);
        } finally { S.loading = false; renderAll(); }
    }

    function setDoc(data, keepSel) {
        S.file = data ? data.file_info : null;
        S.format = data?.file_info?.format || 'ini';
        S.saved = S.draft = data ? (data.raw_content || '').replace(/\r\n/g, '\n') : '';
        S.etag = data?.etag || null;
        S.serverModel = data;
        S.errors = [];
        S.checked.clear();
        reparse();
        if (!keepSel || (S.sel && !exists(S.sel))) S.sel = null;
        if (!S.sel) S.sel = { type: 'group', name: firstGroup() };
        $('inv-text').value = S.draft;
        alertBar(null);
    }

    function reparse() {
        S.model = S.format === 'yaml' ? modelFromServer(S.serverModel || {}) : parseIni(S.draft);
        S.errors = S.format === 'ini' ? validateIni(S.draft) : [];
    }
    function exists(sel) { return sel.type === 'group' ? S.model.groups.has(sel.name) : S.model.hosts.has(sel.name); }
    function firstGroup() {
        const tops = topGroups().filter(g => g !== 'ungrouped');
        return tops.find(g => totalHosts(g) > 0) || tops[0] || 'all';
    }

    async function save(text, { force = false } = {}) {
        if (GUEST) return false;
        const errs = S.format === 'ini' ? validateIni(text) : [];
        if (errs.length) {
            S.draft = text; S.errors = errs; $('inv-text').value = text; reparse(); setEditor('raw'); renderAll();
            showToast(`Fix ${errs.length} syntax error${errs.length === 1 ? '' : 's'} before saving`, 'error');
            return false;
        }
        const body = { content: text, format: S.format, expected_etag: force ? null : S.etag };
        try {
            const r = await api(docUrl(), { method: 'POST', body: JSON.stringify(body) });
            S.saved = S.draft = text;
            S.etag = r.etag || S.etag;
            $('inv-text').value = text;
            reparse();
            alertBar(null);
            renderAll();
            if (S.scope === 'playbook') refreshPlaybookList();
            return true;
        } catch (e) {
            if (e.status === 409) {
                S.draft = text; $('inv-text').value = text; reparse(); renderAll();
                alertBar(`<b>Someone else changed this inventory</b> since you opened it. Your edits are kept as unsaved changes.
                    <span class="ms-auto d-flex gap-2"><button type="button" class="btn btn-sm btn-outline-secondary" data-alert="reload">Reload theirs (discard mine)</button>
                    <button type="button" class="btn btn-sm btn-outline-danger" data-alert="overwrite">Overwrite with mine</button></span>`, 'warning');
            } else if (e.status === 400 && e.detail?.errors) {
                S.draft = text; S.errors = e.detail.errors; $('inv-text').value = text; setEditor('raw'); renderAll();
                showToast(e.message, 'error');
            } else {
                showToast(e.message, 'error');
            }
            return false;
        }
    }

    /** Apply a visual edit: save right away, or add it to pending unsaved changes. */
    async function apply(fn, okMsg) {
        if (!editable()) return false;
        const base = dirty() ? S.draft : S.saved;
        const next = fn(base);
        if (next === base) return true;
        if (dirty()) {
            S.draft = next; $('inv-text').value = next; reparse(); renderAll();
            showToast(`${okMsg} — added to your unsaved changes`, 'info');
            return true;
        }
        const ok = await save(next);
        if (ok && okMsg) showToast(okMsg, 'success');
        return ok;
    }

    async function loadPlaybooks() {
        try {
            const [inv, all] = await Promise.all([api('/api/inventory/playbooks'), api('/api/playbooks').catch(() => [])]);
            S.playbooks = inv.map(x => x.playbook_name).sort();
            S.allPlaybooks = (all || []).map(p => p.name).sort();
        } catch { S.playbooks = []; }
        renderPlaybookSelect();
    }
    async function refreshPlaybookList() { await loadPlaybooks(); }

    // ═════════════════════════════════════════════════════════════════════
    //  Tree helpers
    // ═════════════════════════════════════════════════════════════════════

    function topGroups() {
        const childOf = new Set();
        for (const g of S.model.groups.values()) if (g.name !== 'all') g.children.forEach(c => childOf.add(c));
        const tops = [...S.model.groups.keys()].filter(n => n !== 'all' && !childOf.has(n));
        const ung = tops.indexOf('ungrouped');
        if (ung >= 0) { tops.splice(ung, 1); if (S.model.groups.get('ungrouped').hosts.length) tops.push('ungrouped'); }
        return tops;
    }
    function membersOf(name, seen = new Set()) {
        if (name === 'all') return [...S.model.hosts.keys()];
        if (seen.has(name)) return [];
        seen.add(name);
        const g = S.model.groups.get(name);
        if (!g) return [];
        const out = new Set(g.hosts);
        for (const c of g.children) membersOf(c, seen).forEach(h => out.add(h));
        return [...out];
    }
    const totalHosts = name => membersOf(name).length;
    const childrenOf = name => name === 'all' ? topGroups() : (S.model.groups.get(name)?.children || []);
    const realGroups = () => [...S.model.groups.keys()].filter(n => n !== 'all' && n !== 'ungrouped');
    const hostGroups = h => (S.model.hosts.get(h)?.groups || []).filter(g => g !== 'all' && g !== 'ungrouped');
    const addr = h => S.model.hosts.get(h)?.vars.ansible_host || '';
    function conn(h) {
        const c = S.model.hosts.get(h)?.vars.ansible_connection;
        if (c) return c === 'psrp' ? 'winrm' : c;
        return ['localhost', '127.0.0.1', '::1'].includes(h) ? 'local' : 'ssh';
    }
    const CONN = { ssh: ['SSH', 'bi-terminal'], winrm: ['WinRM', 'bi-windows'], local: ['Local', 'bi-laptop'], docker: ['Docker', 'bi-box'] };
    function connBadge(c) {
        const [l, i] = CONN[c] || [c.toUpperCase(), 'bi-plug'];
        return `<span class="inv-conn inv-conn-${esc(c)}"><i class="bi ${i}"></i>${esc(l)}</span>`;
    }

    // ═════════════════════════════════════════════════════════════════════
    //  Rendering
    // ═════════════════════════════════════════════════════════════════════

    function renderAll() {
        renderFileBar();
        renderTree();
        renderDetails();
        renderEditor();
        renderScope();
    }

    function renderScope() {
        document.querySelectorAll('.inv-scope-btn').forEach(b => {
            const on = b.dataset.scope === S.scope;
            b.classList.toggle('active', on); b.setAttribute('aria-selected', String(on));
        });
        $('inv-pb-picker').hidden = S.scope !== 'playbook';
        const del = $('inv-pb-delete');
        if (del) del.disabled = !S.playbook || !S.file || !S.etag;
        const addBtn = $('inv-add-left');
        if (addBtn) {
            addBtn.querySelector('span').textContent = S.left === 'groups' ? 'Add Group' : 'Add Host';
            addBtn.disabled = !editable();
        }
        ['inv-import', 'inv-upload'].forEach(id => { if ($(id)) $(id).disabled = S.scope === 'playbook' && !S.playbook; });
    }

    function renderPlaybookSelect() {
        const sel = $('inv-pb-select');
        if (!sel) return;
        sel.innerHTML = S.playbooks.length
            ? S.playbooks.map(p => `<option value="${esc(p)}">${esc(p)}</option>`).join('')
            : '<option value="">No playbook inventories</option>';
        if (S.playbook && S.playbooks.includes(S.playbook)) sel.value = S.playbook;
        sel.disabled = !S.playbooks.length;
    }

    function renderFileBar() {
        const f = S.file;
        $('inv-file-path').textContent = f ? f.path : (S.scope === 'playbook' ? 'No playbook inventory selected' : '—');
        const nH = S.model.hosts.size, nG = realGroups().length;
        $('inv-file-meta').textContent = f ? `${S.format.toUpperCase()} · ${nH} host${nH === 1 ? '' : 's'} · ${nG} group${nG === 1 ? '' : 's'}${f.modified && S.etag ? ' · modified ' + new Date(f.modified).toLocaleString() : ''}` : '';
        $('inv-dirty').hidden = !dirty();
        if ($('inv-save')) $('inv-save').disabled = !dirty() || !(S.format === 'ini' || S.format === 'yaml');
        if ($('inv-discard')) $('inv-discard').disabled = !dirty();
    }

    function alertBar(html, type = 'info') {
        const el = $('inv-alert');
        if (!html) { el.hidden = true; el.innerHTML = ''; return; }
        el.className = `inv-alert inv-alert-${type}`;
        el.innerHTML = `<i class="bi ${type === 'error' ? 'bi-x-octagon' : type === 'warning' ? 'bi-exclamation-triangle' : 'bi-info-circle'}"></i>${html}`;
        el.hidden = false;
    }

    // ── left panel ────────────────────────────────────────────────────────
    function renderTree() {
        const box = $('inv-tree');
        const q = S.q.trim().toLowerCase();
        document.querySelectorAll('[data-left]').forEach(b => {
            const on = b.dataset.left === S.left; b.classList.toggle('active', on); b.setAttribute('aria-selected', String(on));
        });
        if (S.scope === 'playbook' && !S.playbook) {
            box.innerHTML = emptyState('bi-journal-code', 'No playbook inventory selected', S.playbooks.length ? 'Choose one above.' : 'Create one with the + button above.');
            return;
        }
        if (S.left === 'hosts') { box.innerHTML = renderHostList(q); return; }

        if (!S.model.hosts.size && !realGroups().length) {
            box.innerHTML = emptyState('bi-folder2-open', 'No groups yet', editable() ? 'Use Add Group to create one.' : '');
            return;
        }
        // with a query, show matching groups/hosts and their ancestors expanded
        const match = n => n.toLowerCase().includes(q);
        const visible = new Set();
        const hostMatch = new Set();
        if (q) {
            const walk = (name, path, seen = new Set()) => {
                if (seen.has(name)) return; seen.add(name);
                const g = S.model.groups.get(name);
                const hits = (g?.hosts || []).filter(h => match(h) || match(addr(h)));
                hits.forEach(h => hostMatch.add(`${name}/${h}`));
                if (match(name) || hits.length) [...path, name].forEach(p => visible.add(p));
                for (const c of childrenOf(name)) walk(c, [...path, name], seen);
            };
            walk('all', []);
        }
        const rows = [];
        const draw = (name, depth, seen) => {
            if (q && !visible.has(name)) return;
            if (seen.has(name)) return;
            const next = new Set(seen); next.add(name);
            const kids = childrenOf(name);
            const g = S.model.groups.get(name);
            const directHosts = name === 'all' ? [] : (g?.hosts || []);   // hosts under [all] are listed as "ungrouped"
            const open = q ? true : S.expanded.has(name);
            const hasKids = kids.length || directHosts.length;
            const active = S.sel?.type === 'group' && S.sel.name === name;
            rows.push(`<div class="inv-node${active ? ' active' : ''}" role="treeitem" aria-level="${depth + 1}" aria-selected="${active}" ${hasKids ? `aria-expanded="${open}"` : ''}
                    data-group="${esc(name)}" style="--d:${depth}" tabindex="${active ? 0 : -1}">
                <button type="button" class="inv-caret${hasKids ? '' : ' invisible'}" data-toggle="${esc(name)}" aria-label="${open ? 'Collapse' : 'Expand'} ${esc(name)}" tabindex="-1"><i class="bi bi-chevron-${open ? 'down' : 'right'}"></i></button>
                <i class="bi ${name === 'all' ? 'bi-collection' : open && hasKids ? 'bi-folder2-open' : 'bi-folder'} inv-node-icon"></i>
                <span class="inv-node-name">${esc(name)}</span>
                <span class="inv-count">${totalHosts(name)} host${totalHosts(name) === 1 ? '' : 's'}</span>
                ${groupMenu(name)}
              </div>`);
            if (!open) return;
            for (const c of kids) draw(c, depth + 1, next);
            for (const h of directHosts) {
                if (q && !hostMatch.has(`${name}/${h}`) && !match(name)) continue;
                const hActive = S.sel?.type === 'host' && S.sel.name === h;
                rows.push(`<div class="inv-node inv-node-host${hActive ? ' active' : ''}" role="treeitem" aria-level="${depth + 2}" aria-selected="${hActive}"
                        data-host="${esc(h)}" style="--d:${depth + 1}" tabindex="${hActive ? 0 : -1}">
                    <span class="inv-caret invisible"></span>
                    <i class="bi bi-pc-display inv-node-icon"></i>
                    <span class="inv-node-name">${esc(h)}</span>
                    <span class="inv-node-addr">${esc(addr(h))}</span>
                    ${connDot(h)}
                    ${hostMenu(h)}
                  </div>`);
            }
        };
        draw('all', 0, new Set());
        box.innerHTML = rows.join('') || emptyState('bi-search', 'Nothing matches', 'Try another name or address.');
    }

    function connDot(h) {                         // SSH is the default — only call out the others
        const c = conn(h);
        if (c === 'ssh') return '';
        return `<span class="inv-tag" title="Connection: ${esc((CONN[c] || [c])[0])}">${esc((CONN[c] || [c])[0])}</span>`;
    }

    function renderHostList(q) {
        let hosts = [...S.model.hosts.values()];
        if (q) hosts = hosts.filter(h => h.name.toLowerCase().includes(q) || addr(h.name).toLowerCase().includes(q)
            || h.groups.some(g => g.toLowerCase().includes(q)));
        if (!hosts.length) return emptyState(S.model.hosts.size ? 'bi-search' : 'bi-pc-display', S.model.hosts.size ? 'No hosts match' : 'No hosts yet',
            S.model.hosts.size ? 'Try another name, address or group.' : (editable() ? 'Use Add Host to create one.' : ''));
        const shown = hosts.slice(0, S.leftLimit);
        return shown.map(h => {
            const active = S.sel?.type === 'host' && S.sel.name === h.name;
            const gs = hostGroups(h.name);
            return `<div class="inv-node inv-node-host inv-node-flat${active ? ' active' : ''}" role="treeitem" aria-level="1" aria-selected="${active}" data-host="${esc(h.name)}" tabindex="${active ? 0 : -1}">
                <i class="bi bi-pc-display inv-node-icon"></i>
                <span class="inv-node-main"><span class="inv-node-name">${esc(h.name)}</span><span class="inv-node-addr">${esc(addr(h.name) || '—')}</span></span>
                <span class="inv-node-badges">${gs.slice(0, 2).map(g => `<span class="inv-badge">${esc(g)}</span>`).join('')}${gs.length > 2 ? `<span class="inv-badge">+${gs.length - 2}</span>` : ''}</span>
                ${connDot(h.name)}
                ${hostMenu(h.name)}
              </div>`;
        }).join('') + (hosts.length > shown.length
            ? `<button type="button" class="btn btn-sm btn-link w-100" data-more="1">Show more (${hosts.length - shown.length} left)</button>` : '');
    }

    function groupMenu(name) {
        if (!editable() || name === 'all') return '<span class="inv-menu-spacer"></span>';
        const special = name === 'ungrouped';
        return `<div class="dropdown inv-menu">
            <button type="button" class="inv-menu-btn" data-bs-toggle="dropdown" data-bs-popper-config='{"strategy":"fixed"}' aria-expanded="false" aria-label="Actions for ${esc(name)}" tabindex="-1"><i class="bi bi-three-dots-vertical"></i></button>
            <ul class="dropdown-menu dropdown-menu-end">
              ${special ? '' : `<li><button class="dropdown-item" data-act="add-child" data-name="${esc(name)}"><i class="bi bi-folder-plus"></i>Add child group</button></li>`}
              <li><button class="dropdown-item" data-act="add-host-to" data-name="${esc(name)}"><i class="bi bi-plus-square"></i>Add host here</button></li>
              ${special ? '' : `<li><button class="dropdown-item" data-act="group-vars" data-name="${esc(name)}"><i class="bi bi-sliders"></i>Group variables</button></li>
              <li><button class="dropdown-item" data-act="rename-group" data-name="${esc(name)}"><i class="bi bi-pencil"></i>Rename</button></li>
              <li><button class="dropdown-item" data-act="dup-group" data-name="${esc(name)}"><i class="bi bi-copy"></i>Duplicate</button></li>
              <li><hr class="dropdown-divider"></li>
              <li><button class="dropdown-item text-danger" data-act="del-group" data-name="${esc(name)}"><i class="bi bi-trash"></i>Delete</button></li>`}
            </ul></div>`;
    }
    function hostMenu(name) {
        if (!editable()) return '<span class="inv-menu-spacer"></span>';
        return `<div class="dropdown inv-menu">
            <button type="button" class="inv-menu-btn" data-bs-toggle="dropdown" data-bs-popper-config='{"strategy":"fixed"}' aria-expanded="false" aria-label="Actions for ${esc(name)}" tabindex="-1"><i class="bi bi-three-dots-vertical"></i></button>
            <ul class="dropdown-menu dropdown-menu-end">
              <li><button class="dropdown-item" data-act="edit-host" data-name="${esc(name)}"><i class="bi bi-pencil"></i>Edit</button></li>
              <li><button class="dropdown-item" data-act="dup-host" data-name="${esc(name)}"><i class="bi bi-copy"></i>Duplicate</button></li>
              <li><hr class="dropdown-divider"></li>
              <li><button class="dropdown-item text-danger" data-act="del-host" data-name="${esc(name)}"><i class="bi bi-trash"></i>Delete</button></li>
            </ul></div>`;
    }

    function emptyState(icon, title, sub) {
        return `<div class="inv-empty"><i class="bi ${icon}"></i><div class="inv-empty-title">${esc(title)}</div>${sub ? `<div>${esc(sub)}</div>` : ''}</div>`;
    }

    // ── right: details ────────────────────────────────────────────────────
    function renderDetails() {
        const box = $('inv-details');
        if (S.loading) { box.innerHTML = `<div class="inv-empty"><span class="spinner-border spinner-border-sm"></span><div>Loading inventory…</div></div>`; return; }
        if (S.scope === 'playbook' && !S.playbook) {
            box.innerHTML = emptyState('bi-journal-code', 'Playbook inventories', 'Pick a playbook inventory in the header, or create one for a playbook that has none.');
            return;
        }
        if (!S.sel) { box.innerHTML = emptyState('bi-arrow-left-circle', 'Select a group or host', ''); return; }
        box.innerHTML = S.sel.type === 'group' ? groupDetails(S.sel.name) : hostDetails(S.sel.name);
    }

    const backBtn = '<button type="button" class="btn btn-sm btn-outline-secondary inv-back" data-act="back"><i class="bi bi-arrow-left"></i></button>';

    function groupDetails(name) {
        const g = S.model.groups.get(name);
        if (!g) return emptyState('bi-question-circle', 'Group not found', '');
        const special = name === 'all' || name === 'ungrouped';
        const kids = childrenOf(name);
        const nVars = Object.keys(g.vars).length;
        const desc = name === 'all' ? 'Every host in this inventory'
            : name === 'ungrouped' ? 'Hosts that are not in any group'
            : 'Manage group variables, hosts and configuration';
        const tab = S.tab.group;
        const actions = editable() && !special ? `
            <button type="button" class="btn btn-sm btn-outline-secondary" data-act="rename-group" data-name="${esc(name)}"><i class="bi bi-pencil me-1"></i>Rename</button>
            <button type="button" class="btn btn-sm btn-outline-secondary" data-act="dup-group" data-name="${esc(name)}"><i class="bi bi-copy me-1"></i>Duplicate</button>
            <button type="button" class="btn btn-sm btn-outline-danger" data-act="del-group" data-name="${esc(name)}"><i class="bi bi-trash me-1"></i>Delete</button>` : '';
        const tabs = [['hosts', 'bi-pc-display', `Hosts <span class="inv-tab-count">${totalHosts(name)}</span>`],
            ...(special && name === 'ungrouped' ? [] : [['vars', 'bi-sliders', 'Group Variables']]),
            ...(name === 'ungrouped' ? [] : [['children', 'bi-diagram-3', `Child Groups <span class="inv-tab-count">${kids.length}</span>`]]),
            ['summary', 'bi-card-text', 'Summary']];
        const cur = tabs.some(t => t[0] === tab) ? tab : 'hosts';
        let body = '';
        if (cur === 'hosts') body = hostsTable(name);
        else if (cur === 'vars') body = kvEditor('group', name, g.vars, name === 'all' ? 'Variables for every host ([all:vars])' : `Variables for every host in ${name}`);
        else if (cur === 'children') body = childrenPane(name, kids);
        else body = groupSummary(name, g, kids, nVars);
        return `
          <div class="inv-d-head">
            ${backBtn}
            <span class="inv-d-icon"><i class="bi ${name === 'all' ? 'bi-collection' : 'bi-folder'}"></i></span>
            <div class="min-w-0 flex-grow-1">
              <div class="inv-d-title"><span>${esc(name)}</span><span class="inv-kind">Group</span></div>
              <div class="inv-d-sub">${esc(desc)}</div>
            </div>
            <div class="inv-d-actions">${actions}</div>
          </div>
          <div class="inv-d-tabs">
            <div class="inv-tabs inv-tabs-inline" role="tablist">
              ${tabs.map(([k, i, l]) => `<button type="button" class="inv-tab${k === cur ? ' active' : ''}" role="tab" aria-selected="${k === cur}" data-dtab="${k}"><i class="bi ${i}"></i>${l}</button>`).join('')}
            </div>
            ${cur === 'hosts' && editable() ? `<button type="button" class="btn btn-sm btn-primary" data-act="add-host-to" data-name="${esc(name)}"><i class="bi bi-plus-lg me-1"></i>Add Host</button>` : ''}
            ${cur === 'children' && editable() && name !== 'all' ? `<button type="button" class="btn btn-sm btn-primary" data-act="add-child" data-name="${esc(name)}"><i class="bi bi-folder-plus me-1"></i>New Child Group</button>` : ''}
          </div>
          <div class="inv-d-body">${body}</div>`;
    }

    function hostsTable(group) {
        const all = membersOf(group);
        const q = S.hostQ.trim().toLowerCase();
        let rows = all.filter(h => !q || h.toLowerCase().includes(q) || addr(h).toLowerCase().includes(q));
        const { key, dir } = S.hostSort;
        rows.sort((a, b) => (key === 'addr' ? addr(a).localeCompare(addr(b), undefined, { numeric: true }) : a.localeCompare(b, undefined, { numeric: true })) * dir);
        const pages = Math.max(1, Math.ceil(rows.length / PAGE));
        S.hostPage = Math.min(S.hostPage, pages - 1);
        const page = rows.slice(S.hostPage * PAGE, (S.hostPage + 1) * PAGE);
        const direct = new Set(S.model.groups.get(group)?.hosts || []);
        const checked = [...S.checked].filter(h => all.includes(h));
        const sortIcon = k => key === k ? (dir > 0 ? 'bi-sort-down-alt' : 'bi-sort-up') : 'bi-arrow-down-up';
        const bulk = editable() && checked.length ? `<div class="inv-bulk">
              <span>${checked.length} selected</span>
              ${group !== 'all' && group !== 'ungrouped' ? '<button type="button" class="btn btn-sm btn-outline-secondary" data-act="bulk-remove"><i class="bi bi-folder-minus me-1"></i>Remove from group</button>' : ''}
              <button type="button" class="btn btn-sm btn-outline-secondary" data-act="bulk-assign"><i class="bi bi-folder-symlink me-1"></i>Add to group…</button>
              <button type="button" class="btn btn-sm btn-outline-danger" data-act="bulk-delete"><i class="bi bi-trash me-1"></i>Delete</button>
            </div>` : '';
        if (!all.length) return emptyState('bi-pc-display', 'No hosts in this group', editable() ? 'Use Add Host, or add existing hosts from a host’s Groups tab.' : '');
        return `
          <div class="inv-table-tools">
            <div class="inv-search inv-search-sm"><i class="bi bi-search"></i>
              <input type="search" class="form-control form-control-sm" id="inv-host-q" value="${esc(S.hostQ)}" placeholder="Filter hosts" aria-label="Filter hosts"></div>
            ${bulk}
          </div>
          <div class="inv-table-wrap">
          <table class="inv-table">
            <thead><tr>
              ${editable() ? `<th class="inv-col-check"><input type="checkbox" class="form-check-input" data-check-all aria-label="Select all on this page" ${page.length && page.every(h => S.checked.has(h)) ? 'checked' : ''}></th>` : ''}
              <th><button type="button" class="inv-sort" data-sort="name">Hostname <i class="bi ${sortIcon('name')}"></i></button></th>
              <th><button type="button" class="inv-sort" data-sort="addr">IP Address <i class="bi ${sortIcon('addr')}"></i></button></th>
              <th>Connection</th>
              <th>Groups</th>
              <th class="inv-col-actions">Actions</th>
            </tr></thead>
            <tbody>
              ${page.map(h => {
                  const gs = hostGroups(h);
                  const v = S.model.hosts.get(h)?.vars || {};
                  return `<tr data-row-host="${esc(h)}">
                    ${editable() ? `<td class="inv-col-check"><input type="checkbox" class="form-check-input" data-check="${esc(h)}" aria-label="Select ${esc(h)}" ${S.checked.has(h) ? 'checked' : ''}></td>` : ''}
                    <td><button type="button" class="inv-link" data-host="${esc(h)}">${esc(h)}</button>${direct.has(h) || group === 'all' ? '' : '<span class="inv-via" title="Member through a child group">via child</span>'}</td>
                    <td class="inv-mono">${esc(addr(h) || '—')}${v.ansible_port && v.ansible_port !== '22' ? `<span class="text-muted">:${esc(v.ansible_port)}</span>` : ''}</td>
                    <td>${connBadge(conn(h))}</td>
                    <td>${gs.length ? gs.map(g => `<span class="inv-badge">${esc(g)}</span>`).join('') : '<span class="text-muted">—</span>'}</td>
                    <td class="inv-col-actions">
                      ${editable() ? `<button type="button" class="inv-row-btn" data-act="edit-host" data-name="${esc(h)}" title="Edit" aria-label="Edit ${esc(h)}"><i class="bi bi-pencil"></i></button>
                      <button type="button" class="inv-row-btn" data-act="dup-host" data-name="${esc(h)}" title="Duplicate" aria-label="Duplicate ${esc(h)}"><i class="bi bi-copy"></i></button>
                      <button type="button" class="inv-row-btn inv-row-danger" data-act="del-host" data-name="${esc(h)}" title="Delete" aria-label="Delete ${esc(h)}"><i class="bi bi-trash"></i></button>` : ''}
                      <button type="button" class="inv-row-btn" data-host="${esc(h)}" title="Details" aria-label="Details for ${esc(h)}"><i class="bi bi-chevron-right"></i></button>
                    </td></tr>`;
              }).join('') || `<tr><td colspan="6" class="text-center text-muted py-3">No hosts match.</td></tr>`}
            </tbody>
          </table></div>
          ${pages > 1 ? `<div class="inv-pager">
              <span>${S.hostPage * PAGE + 1}–${Math.min(rows.length, (S.hostPage + 1) * PAGE)} of ${rows.length}</span>
              <button type="button" class="btn btn-sm btn-outline-secondary" data-page="-1" ${S.hostPage === 0 ? 'disabled' : ''} aria-label="Previous page"><i class="bi bi-chevron-left"></i></button>
              <button type="button" class="btn btn-sm btn-outline-secondary" data-page="1" ${S.hostPage >= pages - 1 ? 'disabled' : ''} aria-label="Next page"><i class="bi bi-chevron-right"></i></button>
            </div>` : ''}`;
    }

    function kvEditor(kind, name, vars, caption, skip = []) {
        const rows = Object.entries(vars).filter(([k]) => !skip.includes(k));
        const ro = !editable();
        const row = (k, v) => {
            const secret = SECRET_RE.test(k);
            return `<div class="inv-kv-row" data-kv-row>
                <input type="text" class="form-control form-control-sm inv-mono" data-kv="k" value="${esc(k)}" placeholder="variable_name" aria-label="Variable name" ${ro ? 'readonly' : ''}>
                <div class="inv-kv-val">
                  <input type="${secret ? 'password' : 'text'}" class="form-control form-control-sm inv-mono" data-kv="v" value="${esc(v)}" placeholder="value" aria-label="Value" autocomplete="off" ${ro ? 'readonly' : ''}>
                  ${secret ? '<button type="button" class="inv-kv-eye" data-reveal title="Show value" aria-label="Show value"><i class="bi bi-eye"></i></button>' : ''}
                </div>
                ${ro ? '' : '<button type="button" class="inv-row-btn inv-row-danger" data-kv-del title="Remove" aria-label="Remove variable"><i class="bi bi-x-lg"></i></button>'}
              </div>`;
        };
        return `<div class="inv-kv" data-kv-kind="${kind}" data-kv-name="${esc(name)}">
            <div class="inv-kv-caption">${esc(caption)}</div>
            <div class="inv-kv-head"><span>Variable</span><span>Value</span><span></span></div>
            <div class="inv-kv-rows">${rows.map(([k, v]) => row(k, v)).join('') || (ro ? '<div class="text-muted small py-2">No variables.</div>' : '')}</div>
            ${ro ? '' : `<div class="inv-kv-foot">
              <button type="button" class="btn btn-sm btn-outline-secondary" data-kv-add><i class="bi bi-plus-lg me-1"></i>Add variable</button>
              <span class="ms-auto d-flex gap-2"><button type="button" class="btn btn-sm btn-outline-secondary" data-kv-reset>Reset</button>
              <button type="button" class="btn btn-sm btn-primary" data-kv-save><i class="bi bi-check2 me-1"></i>Save variables</button></span></div>`}
            <template data-kv-tpl>${row('', '')}</template>
          </div>`;
    }

    function childrenPane(name, kids) {
        const candidates = realGroups().filter(n => n !== name && !kids.includes(n) && !membersOfGroupTree(n).has(name));
        return `${kids.length ? `<div class="inv-list">${kids.map(c => `<div class="inv-list-row">
                <i class="bi bi-folder"></i><button type="button" class="inv-link" data-group="${esc(c)}">${esc(c)}</button>
                <span class="inv-count">${totalHosts(c)} hosts</span>
                ${editable() && name !== 'all' ? `<button type="button" class="inv-row-btn inv-row-danger ms-auto" data-act="unlink-child" data-name="${esc(c)}" title="Remove from ${esc(name)}" aria-label="Remove ${esc(c)} from ${esc(name)}"><i class="bi bi-x-lg"></i></button>` : ''}
              </div>`).join('')}</div>` : emptyState('bi-diagram-3', 'No child groups', '')}
            ${editable() && name !== 'all' && candidates.length ? `<div class="inv-inline-add">
                <select class="form-select form-select-sm" id="inv-child-pick" aria-label="Existing group"><option value="">Add an existing group as child…</option>
                ${candidates.map(c => `<option value="${esc(c)}">${esc(c)}</option>`).join('')}</select>
                <button type="button" class="btn btn-sm btn-outline-secondary" data-act="link-child"><i class="bi bi-link-45deg me-1"></i>Add</button></div>` : ''}`;
    }
    // groups under *name* (to prevent cycles when linking children)
    function membersOfGroupTree(name, out = new Set()) {
        for (const c of S.model.groups.get(name)?.children || []) if (!out.has(c)) { out.add(c); membersOfGroupTree(c, out); }
        return out;
    }

    function groupSummary(name, g, kids, nVars) {
        const parents = [...S.model.groups.values()].filter(x => x.children.includes(name)).map(x => x.name);
        const conns = {};
        membersOf(name).forEach(h => { const c = conn(h); conns[c] = (conns[c] || 0) + 1; });
        const stat = (l, v) => `<div class="inv-stat"><div class="inv-stat-v">${v}</div><div class="inv-stat-l">${l}</div></div>`;
        return `<div class="inv-stats">
              ${stat('Hosts (incl. children)', totalHosts(name))}${stat('Direct hosts', name === 'all' ? S.model.hosts.size : g.hosts.length)}
              ${stat('Child groups', kids.length)}${stat('Variables', nVars)}
            </div>
            <dl class="inv-dl">
              <dt>Parent groups</dt><dd>${parents.length ? parents.map(p => `<span class="inv-badge">${esc(p)}</span>`).join('') : (name === 'all' ? '—' : '<span class="inv-badge">all</span>')}</dd>
              <dt>Connections</dt><dd>${Object.keys(conns).length ? Object.entries(conns).map(([c, n]) => `${connBadge(c)}<span class="me-2 text-muted"> ${n}</span>`).join('') : '—'}</dd>
              <dt>Defined at</dt><dd>${g.line ? `line ${g.line} of ${esc(S.file?.name || 'the file')}` : 'implicit group'}</dd>
            </dl>`;
    }

    function hostDetails(name) {
        const h = S.model.hosts.get(name);
        if (!h) return emptyState('bi-question-circle', 'Host not found', '');
        const v = h.vars;
        const gs = hostGroups(name);
        const tab = S.tab.host;
        const actions = editable() ? `
            <button type="button" class="btn btn-sm btn-outline-secondary" data-act="edit-host" data-name="${esc(name)}"><i class="bi bi-pencil me-1"></i>Edit</button>
            <button type="button" class="btn btn-sm btn-outline-secondary" data-act="dup-host" data-name="${esc(name)}"><i class="bi bi-copy me-1"></i>Duplicate</button>
            <button type="button" class="btn btn-sm btn-outline-danger" data-act="del-host" data-name="${esc(name)}"><i class="bi bi-trash me-1"></i>Delete</button>` : '';
        const other = Object.keys(v).filter(k => !CONN_KEYS.includes(k));
        const tabs = [['overview', 'bi-info-circle', 'Overview'], ['vars', 'bi-sliders', `Host Variables <span class="inv-tab-count">${other.length}</span>`],
            ['groups', 'bi-folder2', `Groups <span class="inv-tab-count">${gs.length}</span>`]];
        let body;
        if (tab === 'vars') body = kvEditor('host', name, v, 'Variables set on this host line (connection settings are on Overview)', CONN_KEYS);
        else if (tab === 'groups') body = hostGroupsPane(name, gs);
        else body = hostOverview(name, v, gs);
        return `
          <div class="inv-d-head">
            ${backBtn}
            <span class="inv-d-icon"><i class="bi bi-pc-display"></i></span>
            <div class="min-w-0 flex-grow-1">
              <div class="inv-d-title"><span>${esc(name)}</span><span class="inv-kind">Host</span>${connBadge(conn(name))}</div>
              <div class="inv-d-sub inv-mono">${esc(v.ansible_host || 'No address set — Ansible connects to the host name')}</div>
            </div>
            <div class="inv-d-actions">${actions}</div>
          </div>
          <div class="inv-d-tabs"><div class="inv-tabs inv-tabs-inline" role="tablist">
            ${tabs.map(([k, i, l]) => `<button type="button" class="inv-tab${k === tab ? ' active' : ''}" role="tab" aria-selected="${k === tab}" data-dtab="${k}"><i class="bi ${i}"></i>${l}</button>`).join('')}
          </div></div>
          <div class="inv-d-body">${body}</div>`;
    }

    function hostOverview(name, v, gs) {
        const row = (l, val, hint) => `<dt>${l}</dt><dd>${val ? `<span class="inv-mono">${esc(val)}</span>` : `<span class="text-muted">${esc(hint)}</span>`}</dd>`;
        return `<dl class="inv-dl">
              ${row('Address (ansible_host)', v.ansible_host, 'not set — uses the host name')}
              ${row('Port (ansible_port)', v.ansible_port, conn(name) === 'ssh' ? 'default (22)' : 'default')}
              ${row('User (ansible_user)', v.ansible_user, 'not set — from group variables or the run')}
              <dt>Connection</dt><dd>${connBadge(conn(name))}${v.ansible_connection ? '' : '<span class="text-muted ms-2">default</span>'}</dd>
              <dt>Groups</dt><dd>${gs.length ? gs.map(g => `<button type="button" class="inv-badge inv-badge-link" data-group="${esc(g)}">${esc(g)}</button>`).join('') : '<span class="inv-badge">ungrouped</span>'}</dd>
              <dt>Status</dt><dd><span class="inv-status-unknown"><i class="bi bi-question-circle"></i>Unknown — not tested from here</span></dd>
            </dl>`;
    }

    function hostGroupsPane(name, gs) {
        const groups = realGroups();
        if (!groups.length) return emptyState('bi-folder2', 'No groups in this inventory', editable() ? 'Create a group first.' : '');
        return `<div class="inv-kv-caption">Groups this host belongs to</div>
            <div class="inv-check-grid">${groups.map(g => `<label class="inv-check">
                <input type="checkbox" class="form-check-input" data-hg="${esc(g)}" ${gs.includes(g) ? 'checked' : ''} ${editable() ? '' : 'disabled'}>
                <span>${esc(g)}</span><span class="inv-count">${totalHosts(g)}</span></label>`).join('')}</div>
            ${editable() ? `<div class="inv-kv-foot"><span class="ms-auto"><button type="button" class="btn btn-sm btn-primary" data-act="save-host-groups" data-name="${esc(name)}"><i class="bi bi-check2 me-1"></i>Save groups</button></span></div>` : ''}`;
    }

    // ── editor card ───────────────────────────────────────────────────────
    function renderEditor() {
        document.querySelectorAll('[data-editor]').forEach(b => {
            const on = b.dataset.editor === S.editor; b.classList.toggle('active', on); b.setAttribute('aria-selected', String(on));
        });
        $('inv-raw-label').textContent = S.format === 'yaml' ? 'Raw YAML' : 'Raw INI';
        $('inv-visual').hidden = S.editor !== 'visual';
        $('inv-raw').hidden = S.editor !== 'raw';
        const lines = S.draft.split('\n');
        const errLines = new Set(S.errors.map(e => e.line));
        if (S.editor === 'visual') {
            const { idx, title } = sliceFor(lines);
            $('inv-visual').innerHTML = (title ? `<div class="inv-code-title">${title}</div>` : '')
                + (idx.length ? codeHtml(idx.map(i => maskLine(lines[i])), idx.map(i => i + 1), errLines)
                    : `<div class="inv-code-empty">${S.scope === 'playbook' && !S.playbook ? 'No file selected.' : 'Nothing in the file for this selection yet.'}</div>`);
        } else {
            paintRaw();
        }
        const p = $('inv-problems');
        p.hidden = !S.errors.length;
        p.innerHTML = S.errors.slice(0, 8).map(e => `<button type="button" class="inv-problem" data-line="${e.line}"><i class="bi bi-x-circle"></i>Line ${e.line}: ${esc(e.message)}</button>`).join('')
            + (S.errors.length > 8 ? `<div class="inv-problem-more">and ${S.errors.length - 8} more</div>` : '');
        $('inv-editor-hint').innerHTML = S.format === 'yaml'
            ? '<i class="bi bi-info-circle"></i>YAML inventories are edited in Raw YAML; the tree is read-only.'
            : S.editor === 'visual'
                ? '<i class="bi bi-info-circle"></i>The lines of the file that define the selection. Edit with the panels above, or in Raw INI.'
                : (GUEST ? '<i class="bi bi-lock"></i>Read-only' : '<i class="bi bi-info-circle"></i>Changes stay unsaved until you press Save. Ctrl+S saves.');
    }

    /** File lines that define the current selection (with real line numbers). */
    function sliceFor(lines) {
        if (S.format !== 'ini' || !S.sel || (S.sel.type === 'group' && S.sel.name === 'all')) {
            return { idx: lines.map((_, i) => i), title: '' };
        }
        const secs = sections(lines);
        const pick = new Set();
        const addSec = sec => { if (sec.header >= 0) pick.add(sec.header); sec.body.forEach(i => { if (lines[i].trim()) pick.add(i); }); };
        if (S.sel.type === 'group') {
            const n = S.sel.name;
            secs.filter(s => s.name === n).forEach(addSec);
            secs.filter(s => s.kind === 'children').forEach(s => s.body.forEach(i => { if (lines[i].trim() === n) { pick.add(s.header); pick.add(i); } }));
        } else {
            const n = S.sel.name;
            for (const s of secs) {
                if (s.kind !== 'hosts') continue;
                for (const i of s.body) {
                    const h = isContent(lines[i]) && splitHostLine(lines[i].trim());
                    if (h && h.name === n) { if (s.header >= 0) pick.add(s.header); pick.add(i); }
                }
            }
            for (const g of S.model.hosts.get(n)?.groups || []) secs.filter(s => s.name === g && s.kind === 'vars').forEach(addSec);
        }
        const idx = [...pick].sort((a, b) => a - b);
        const withGaps = [];
        idx.forEach((i, k) => { if (k && i - idx[k - 1] > 1 && lines[idx[k - 1]] !== undefined && /^\s*\[/.test(lines[i])) withGaps.push(null); withGaps.push(i); });
        return { idx: withGaps.filter(i => i !== null), title: '' };
    }

    function paintRaw() {
        const ta = $('inv-text');
        const lines = ta.value.split('\n');
        const errLines = new Set(S.errors.map(e => e.line));
        $('inv-gutter').innerHTML = lines.map((_, i) => `<div class="${errLines.has(i + 1) ? 'tk-err' : ''}">${i + 1}</div>`).join('');
        $('inv-hl').innerHTML = lines.map((l, i) => `<div class="${errLines.has(i + 1) ? 'tk-err' : ''}">${highlightLine(l, S.format) || ' '}</div>`).join('');
        syncScroll();
    }
    function syncScroll() {
        const ta = $('inv-text');
        $('inv-hl').scrollTop = ta.scrollTop; $('inv-hl').scrollLeft = ta.scrollLeft;
        $('inv-gutter').scrollTop = ta.scrollTop;
    }

    function setEditor(which) { S.editor = which; renderEditor(); }

    // ═════════════════════════════════════════════════════════════════════
    //  Dialogs
    // ═════════════════════════════════════════════════════════════════════

    let dialogSubmit = null;
    function dialog({ title, body, ok = 'Save', danger = false, onSubmit, focus }) {
        $('invDialogTitle').innerHTML = title;
        $('invDialogBody').innerHTML = body;
        const okBtn = $('invDialogOk');
        okBtn.textContent = ok;
        okBtn.className = `btn btn-sm ${danger ? 'btn-danger' : 'btn-primary'}`;
        dialogSubmit = onSubmit;
        const el = $('invDialog');
        const m = bootstrap.Modal.getOrCreateInstance(el);
        el.addEventListener('shown.bs.modal', () => (focus ? $(focus) : el.querySelector('input:not([type=checkbox]),select'))?.focus(), { once: true });
        m.show();
        return m;
    }
    const closeDialog = () => bootstrap.Modal.getInstance($('invDialog'))?.hide();
    function fieldError(id, msg) {
        const el = $(id); if (!el) return;
        el.classList.add('is-invalid');
        let fb = el.parentElement.querySelector('.invalid-feedback');
        if (!fb) { fb = document.createElement('div'); fb.className = 'invalid-feedback'; el.after(fb); }
        fb.textContent = msg;
        el.focus();
    }

    function hostDialog(mode, name, presetGroup) {
        const src = name ? S.model.hosts.get(name) : null;
        const v = src ? { ...src.vars } : {};
        const groups = realGroups();
        const cur = mode === 'add' ? (presetGroup && presetGroup !== 'all' && presetGroup !== 'ungrouped' ? [presetGroup] : []) : hostGroups(name);
        const title = mode === 'add' ? '<i class="bi bi-pc-display me-2"></i>Add Host' : mode === 'dup' ? `<i class="bi bi-copy me-2"></i>Duplicate ${esc(name)}` : `<i class="bi bi-pencil me-2"></i>Edit ${esc(name)}`;
        const extra = Object.entries(v).filter(([k]) => !CONN_KEYS.includes(k));
        dialog({
            title, ok: mode === 'edit' ? 'Save' : 'Add Host', focus: 'invh-name',
            body: `
              <div class="row g-3">
                <div class="col-sm-6"><label class="form-label" for="invh-name">Hostname <span class="text-danger">*</span></label>
                  <input class="form-control form-control-sm" id="invh-name" value="${esc(mode === 'dup' ? name + '-copy' : name || '')}" placeholder="web01" autocomplete="off" required></div>
                <div class="col-sm-6"><label class="form-label" for="invh-addr">IP address / ansible_host</label>
                  <input class="form-control form-control-sm inv-mono" id="invh-addr" value="${esc(mode === 'dup' ? '' : v.ansible_host || '')}" placeholder="192.168.1.10" autocomplete="off"></div>
                <div class="col-sm-4"><label class="form-label" for="invh-port">Port</label>
                  <input class="form-control form-control-sm" id="invh-port" type="number" min="1" max="65535" value="${esc(v.ansible_port || '')}" placeholder="22"></div>
                <div class="col-sm-4"><label class="form-label" for="invh-user">User</label>
                  <input class="form-control form-control-sm" id="invh-user" value="${esc(v.ansible_user || '')}" placeholder="ansible" autocomplete="off"></div>
                <div class="col-sm-4"><label class="form-label" for="invh-conn">Connection</label>
                  <select class="form-select form-select-sm" id="invh-conn">
                    ${[['', 'Default (SSH)'], ['ssh', 'SSH'], ['local', 'Local'], ['winrm', 'WinRM'], ['psrp', 'PSRP'], ['docker', 'Docker']]
                        .map(([k, l]) => `<option value="${k}" ${String(v.ansible_connection || '') === k ? 'selected' : ''}>${l}</option>`).join('')}
                  </select></div>
                <div class="col-12"><label class="form-label">Groups</label>
                  ${groups.length ? `<div class="inv-check-grid inv-check-grid-sm">${groups.map(g => `<label class="inv-check"><input type="checkbox" class="form-check-input" data-dg="${esc(g)}" ${cur.includes(g) ? 'checked' : ''}><span>${esc(g)}</span></label>`).join('')}</div>`
                      : '<div class="text-muted small">No groups yet — the host will be ungrouped.</div>'}</div>
                ${extra.length ? `<div class="col-12"><div class="form-text"><i class="bi bi-info-circle me-1"></i>${extra.length} other variable${extra.length === 1 ? '' : 's'} (${esc(extra.map(e => e[0]).slice(0, 4).join(', '))}${extra.length > 4 ? ', …' : ''}) ${mode === 'dup' ? 'will be copied' : 'are kept'} — edit them on the Host Variables tab.</div></div>` : ''}
              </div>`,
            onSubmit: async () => {
                const nm = $('invh-name').value.trim();
                if (!HOST_RE.test(nm) || nm.includes('=')) return fieldError('invh-name', 'Use letters, digits, dots, dashes, underscores (host ranges like web[01:10] are allowed).');
                if ((mode !== 'edit' || nm !== name) && S.model.hosts.has(nm)) return fieldError('invh-name', 'A host with this name already exists.');
                const port = $('invh-port').value.trim();
                if (port && !(+port >= 1 && +port <= 65535)) return fieldError('invh-port', '1–65535');
                const addrV = $('invh-addr').value.trim();
                if (/\s/.test(addrV)) return fieldError('invh-addr', 'No spaces');
                const vars = {};
                const set = (k, val) => { if (val) vars[k] = val; };
                set('ansible_host', addrV); set('ansible_port', port); set('ansible_user', $('invh-user').value.trim()); set('ansible_connection', $('invh-conn').value);
                if (!vars.ansible_connection && ['localhost', '127.0.0.1', '::1'].includes(nm)) vars.ansible_connection = 'local';
                extra.forEach(([k, val]) => { vars[k] = val; });
                const gs = [...document.querySelectorAll('[data-dg]:checked')].map(x => x.dataset.dg);
                closeDialog();
                const ok = await apply(t => mode === 'edit' ? Edit.writeHost(t, name, nm, vars, gs) : Edit.writeHost(t, nm, nm, vars, gs),
                    mode === 'edit' ? `Host ${nm} updated` : `Host ${nm} added`);
                if (ok) { select({ type: 'host', name: nm }); }
            },
        });
    }

    function groupDialog(mode, name) {
        const title = mode === 'add' ? '<i class="bi bi-folder-plus me-2"></i>Add Group' : mode === 'child' ? `<i class="bi bi-folder-plus me-2"></i>New child group of ${esc(name)}`
            : mode === 'dup' ? `<i class="bi bi-copy me-2"></i>Duplicate ${esc(name)}` : `<i class="bi bi-pencil me-2"></i>Rename ${esc(name)}`;
        const parents = ['all', ...realGroups()];
        dialog({
            title, ok: mode === 'rename' ? 'Rename' : mode === 'dup' ? 'Duplicate' : 'Add Group', focus: 'invg-name',
            body: `
              <label class="form-label" for="invg-name">Group name <span class="text-danger">*</span></label>
              <input class="form-control form-control-sm" id="invg-name" value="${esc(mode === 'rename' ? name : mode === 'dup' ? name + '_copy' : '')}" placeholder="webservers" autocomplete="off" required>
              <div class="form-text">Letters, digits, underscores, dots or dashes. Ansible prefers underscores.</div>
              ${mode === 'add' ? `<label class="form-label mt-3" for="invg-parent">Parent group</label>
                <select class="form-select form-select-sm" id="invg-parent">${parents.map(p => `<option value="${esc(p)}">${p === 'all' ? 'None (top level)' : esc(p)}</option>`).join('')}</select>` : ''}
              ${mode === 'dup' ? '<div class="form-text mt-2">Copies the group’s hosts, variables and child groups.</div>' : ''}
              ${mode === 'rename' ? `<div id="invg-refs" class="mt-2"></div>` : ''}`,
            onSubmit: async () => {
                const nm = $('invg-name').value.trim();
                if (!NAME_RE.test(nm)) return fieldError('invg-name', 'Use letters, digits, underscores, dots or dashes.');
                if (['all', 'ungrouped'].includes(nm) || (S.model.groups.has(nm) && nm !== name) || (mode !== 'rename' && S.model.groups.has(nm))) return fieldError('invg-name', 'That group already exists.');
                if (S.model.hosts.has(nm)) return fieldError('invg-name', 'A host already has this name; Ansible needs them to differ.');
                closeDialog();
                let ok;
                if (mode === 'rename') {
                    if (nm === name) return;
                    ok = await apply(t => Edit.renameGroup(t, name, nm), `Group renamed to ${nm}`);
                } else if (mode === 'dup') {
                    ok = await apply(t => Edit.duplicateGroup(t, name, nm), `Group ${nm} created`);
                } else {
                    const parent = mode === 'child' ? name : $('invg-parent')?.value;
                    ok = await apply(t => Edit.addGroup(t, nm, parent), `Group ${nm} added`);
                    if (ok && parent) S.expanded.add(parent);
                }
                if (ok) select({ type: 'group', name: nm });
            },
        });
        if (mode === 'rename') refsInto(name, 'invg-refs', 'Playbooks that name this group in <code>hosts:</code> will need updating');
    }

    async function refsInto(name, elId, lead) {
        try {
            const r = await api(`/api/inventory/references?name=${encodeURIComponent(name)}`);
            const el = $(elId);
            if (el && r.references.length) {
                el.innerHTML = `<div class="inv-warn"><i class="bi bi-exclamation-triangle"></i><div>${lead}: ${r.references.map(x => `<b>${esc(x.playbook)}</b> (${esc(x.file)})`).join(', ')}</div></div>`;
            }
            return r.references;
        } catch { return []; }
    }

    async function confirmDelete({ kind, name, detail, keepOption }) {
        const refs = await refsInto(name, '__none__', '');
        const needType = refs.length > 0;
        dialog({
            title: `<i class="bi bi-trash me-2 text-danger"></i>Delete ${kind} ${esc(name)}?`, ok: `Delete ${kind}`, danger: true, focus: needType ? 'invd-type' : null,
            body: `<p class="mb-2">${detail}</p>
                ${keepOption ? `<label class="inv-check mb-2"><input type="checkbox" class="form-check-input" id="invd-keep" checked><span>${keepOption}</span></label>` : ''}
                ${refs.length ? `<div class="inv-warn"><i class="bi bi-exclamation-triangle"></i><div>Used in <code>hosts:</code> by ${refs.map(x => `<b>${esc(x.playbook)}</b> (${esc(x.file)})`).join(', ')}. Those plays will no longer match anything.</div></div>
                    <label class="form-label mt-3" for="invd-type">Type <b>${esc(name)}</b> to confirm</label>
                    <input class="form-control form-control-sm" id="invd-type" autocomplete="off">` : ''}
                <div class="form-text mt-2">A backup of the file is kept in <code>.backups/</code> next to it.</div>`,
            onSubmit: async () => {
                if (needType && $('invd-type').value.trim() !== name) return fieldError('invd-type', 'Name does not match');
                const keep = $('invd-keep')?.checked;
                closeDialog();
                await confirmDelete.run(keep);
            },
        });
    }

    // ═════════════════════════════════════════════════════════════════════
    //  Actions
    // ═════════════════════════════════════════════════════════════════════

    function select(sel) {
        if (!sel) return;
        S.sel = sel;
        S.checked.clear(); S.hostPage = 0; S.hostQ = '';
        if (sel.type === 'host') {
            // reveal it in the tree
            for (const g of S.model.hosts.get(sel.name)?.groups || []) {
                let cur = g; S.expanded.add(g);
                for (const x of S.model.groups.values()) if (x.children.includes(cur)) S.expanded.add(x.name);
            }
        }
        renderTree(); renderDetails(); renderEditor();
        if (window.innerWidth < 992) $('inv-details').scrollIntoView({ behavior: 'smooth', block: 'start' });
    }

    const ACTIONS = {
        'back': () => document.querySelector('.inv-tree-panel').scrollIntoView({ behavior: 'smooth' }),
        'add-child': n => groupDialog('child', n),
        'rename-group': n => groupDialog('rename', n),
        'dup-group': n => groupDialog('dup', n),
        'group-vars': n => { S.tab.group = 'vars'; select({ type: 'group', name: n }); },
        'add-host-to': n => hostDialog('add', null, n),
        'edit-host': n => hostDialog('edit', n),
        'dup-host': n => hostDialog('dup', n),
        'del-group': n => {
            const only = (S.model.groups.get(n)?.hosts || []).filter(h => hostGroups(h).filter(g => g !== n).length === 0);
            confirmDelete.run = async keep => {
                if (await apply(t => Edit.deleteGroup(t, n, keep), `Group ${n} deleted`)) select({ type: 'group', name: firstGroup() });
            };
            confirmDelete({
                kind: 'group', name: n,
                detail: `Removes <b>[${esc(n)}]</b>, its variables and child-group links. Child groups themselves are kept.`,
                keepOption: only.length ? `Keep its ${only.length} host${only.length === 1 ? '' : 's'} that are in no other group (as ungrouped)` : null,
            });
        },
        'del-host': n => {
            confirmDelete.run = async () => {
                if (await apply(t => Edit.deleteHost(t, n), `Host ${n} deleted`)) select({ type: 'group', name: hostGroups(n)[0] || firstGroup() });
            };
            const gs = hostGroups(n);
            confirmDelete({ kind: 'host', name: n, detail: `Removes every line for <b>${esc(n)}</b>${gs.length ? ` (in ${gs.map(esc).join(', ')})` : ''} and its host variables from this inventory.` });
        },
        'unlink-child': n => {
            const parent = S.sel.name;
            const kids = (S.model.groups.get(parent)?.children || []).filter(c => c !== n);
            apply(t => Edit.setChildren(t, parent, kids), `${n} is no longer a child of ${parent}`);
        },
        'link-child': () => {
            const c = $('inv-child-pick')?.value;
            if (!c) return;
            const parent = S.sel.name;
            apply(t => Edit.setChildren(t, parent, [...(S.model.groups.get(parent)?.children || []), c]), `${c} added to ${parent}`);
        },
        'save-host-groups': n => {
            const gs = [...document.querySelectorAll('[data-hg]:checked')].map(x => x.dataset.hg);
            apply(t => Edit.writeHost(t, n, n, S.model.hosts.get(n).vars, gs), `Groups of ${n} updated`);
        },
        'bulk-remove': () => {
            const g = S.sel.name;
            const hs = [...S.checked];
            apply(t => hs.reduce((acc, h) => Edit.removeFromGroup(acc, h, g, hostGroups(h)), t), `${hs.length} host${hs.length === 1 ? '' : 's'} removed from ${g}`)
                .then(() => { S.checked.clear(); renderDetails(); });
        },
        'bulk-assign': () => {
            const hs = [...S.checked];
            dialog({
                title: `<i class="bi bi-folder-symlink me-2"></i>Add ${hs.length} host${hs.length === 1 ? '' : 's'} to a group`, ok: 'Add',
                body: `<label class="form-label" for="invb-group">Group</label>
                    <select class="form-select form-select-sm" id="invb-group">${realGroups().map(g => `<option value="${esc(g)}">${esc(g)}</option>`).join('')}</select>`,
                onSubmit: async () => {
                    const g = $('invb-group').value;
                    closeDialog();
                    await apply(t => hs.reduce((acc, h) => Edit.writeHost(acc, h, h, S.model.hosts.get(h).vars, [...new Set([...hostGroups(h), g])]), t),
                        `${hs.length} host${hs.length === 1 ? '' : 's'} added to ${g}`);
                    S.checked.clear(); renderDetails();
                },
            });
        },
        'bulk-delete': () => {
            const hs = [...S.checked];
            dialog({
                title: `<i class="bi bi-trash me-2 text-danger"></i>Delete ${hs.length} host${hs.length === 1 ? '' : 's'}?`, ok: 'Delete hosts', danger: true,
                body: `<p class="mb-1">Removes these hosts from every group in this inventory:</p><div class="inv-chiplist">${hs.slice(0, 30).map(h => `<span class="inv-badge">${esc(h)}</span>`).join('')}${hs.length > 30 ? ` +${hs.length - 30} more` : ''}</div>
                    <div class="form-text mt-2">A backup of the file is kept in <code>.backups/</code>.</div>`,
                onSubmit: async () => {
                    closeDialog();
                    await apply(t => hs.reduce((acc, h) => Edit.deleteHost(acc, h), t), `${hs.length} host${hs.length === 1 ? '' : 's'} deleted`);
                    S.checked.clear(); renderDetails();
                },
            });
        },
    };

    function saveKv(box) {
        const kind = box.dataset.kvKind, name = box.dataset.kvName;
        const vars = {};
        const rows = [...box.querySelectorAll('[data-kv-row]')];
        for (const r of rows) {
            const kEl = r.querySelector('[data-kv=k]');
            const k = kEl.value.trim(), v = r.querySelector('[data-kv=v]').value;
            if (!k && !v) continue;
            if (!VAR_RE.test(k)) { kEl.classList.add('is-invalid'); kEl.focus(); showToast(`"${k || '(empty)'}" is not a valid variable name`, 'error'); return; }
            if (kind === 'group' && /\n/.test(v)) { showToast('Values must be on one line', 'error'); return; }
            if (k in vars) { kEl.classList.add('is-invalid'); showToast(`${k} is listed twice`, 'error'); return; }
            vars[k] = v;
        }
        if (kind === 'group') return apply(t => Edit.setGroupVars(t, name, vars), `Variables of ${name} saved`);
        const h = S.model.hosts.get(name);
        const conn = Object.fromEntries(Object.entries(h.vars).filter(([k]) => CONN_KEYS.includes(k)));
        return apply(t => Edit.writeHost(t, name, name, { ...conn, ...vars }, hostGroups(name)), `Variables of ${name} saved`);
    }

    // ── import / export ───────────────────────────────────────────────────
    function download(text, filename) {
        const blob = new Blob([text], { type: 'text/plain' });
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob); a.download = filename;
        document.body.appendChild(a); a.click(); a.remove();
        setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    }
    function exportName(suffix = '') {
        const base = S.file?.name || 'inventory.ini';
        const pre = S.scope === 'playbook' ? `${S.playbook}-` : 'master-';
        return pre + base.replace(/(\.\w+)?$/, `${suffix}$1`);
    }

    async function importFile(file) {
        if (!file) return;
        if (file.size > 1024 * 1024) { showToast('That file is larger than 1 MB', 'error'); return; }
        const text = (await file.text()).replace(/\r\n/g, '\n');
        const isYaml = /\.ya?ml$/i.test(file.name) || /^\s*(---|all:)/.test(text);
        const fmt = isYaml ? 'yaml' : 'ini';
        if (fmt !== S.format && S.scope === 'master') {
            showToast(`The master inventory is ${S.format.toUpperCase()}; this file looks like ${fmt.toUpperCase()}`, 'error');
            return;
        }
        if (fmt !== S.format) {
            if (!confirm(`This playbook inventory is ${S.format.toUpperCase()} and the file is ${fmt.toUpperCase()}. Saving will replace it with ${fmt === 'yaml' ? 'inventory.yml' : 'inventory.ini'}. Continue?`)) return;
            S.format = fmt; S.serverModel = null;
        }
        S.draft = text; $('inv-text').value = text;
        reparse();
        setEditor('raw');
        renderAll();
        showToast(`${file.name} loaded — review it, then Save to replace the inventory`, 'info');
    }

    async function switchScope(scope, playbook) {
        if (dirty() && !confirm('Discard your unsaved inventory changes?')) { renderScope(); renderPlaybookSelect(); return; }
        S.scope = scope;
        if (scope === 'playbook') {
            if (!S.playbooks.length) await loadPlaybooks();
            S.playbook = playbook ?? (S.playbook && S.playbooks.includes(S.playbook) ? S.playbook : S.playbooks[0] || '');
            renderPlaybookSelect();
        }
        S.sel = null; S.expanded = new Set(['all']); S.q = ''; $('inv-q').value = '';
        try { localStorage.setItem('inv.scope', JSON.stringify({ scope, playbook: S.playbook })); } catch { /* ignore */ }
        await loadDoc({ keepSel: false });
    }

    // ═════════════════════════════════════════════════════════════════════
    //  Events
    // ═════════════════════════════════════════════════════════════════════

    function bind() {
        document.querySelectorAll('.inv-scope-btn').forEach(b => b.addEventListener('click', () => { if (b.dataset.scope !== S.scope) switchScope(b.dataset.scope); }));
        $('inv-pb-select')?.addEventListener('change', e => switchScope('playbook', e.target.value));
        $('inv-pb-new')?.addEventListener('click', () => {
            const free = S.allPlaybooks.filter(p => !S.playbooks.includes(p));
            if (!free.length) { showToast('Every playbook already has an inventory', 'info'); return; }
            dialog({
                title: '<i class="bi bi-journal-plus me-2"></i>New playbook inventory', ok: 'Create',
                body: `<label class="form-label" for="invp-pb">Playbook</label>
                    <select class="form-select form-select-sm" id="invp-pb">${free.map(p => `<option value="${esc(p)}">${esc(p)}</option>`).join('')}</select>
                    <div class="form-text">Creates <code>inventory.ini</code> in the playbook folder. Runs of that playbook then default to it instead of the master inventory.</div>`,
                onSubmit: async () => {
                    const pb = $('invp-pb').value;
                    closeDialog();
                    try {
                        await api(`/api/inventory/playbook/${encodeURIComponent(pb)}`, { method: 'POST', body: JSON.stringify({ content: `# Inventory for ${pb}\n\n[${pb.replace(/[^A-Za-z0-9_]/g, '_')}]\n`, format: 'ini' }) });
                        await loadPlaybooks();
                        showToast(`Inventory created for ${pb}`, 'success');
                        await switchScope('playbook', pb);
                    } catch (e) { showToast(e.message, 'error'); }
                },
            });
        });
        $('inv-pb-delete')?.addEventListener('click', () => {
            const pb = S.playbook;
            dialog({
                title: `<i class="bi bi-trash me-2 text-danger"></i>Delete the inventory of ${esc(pb)}?`, ok: 'Delete file', danger: true,
                body: `<p>Deletes <code>${esc(S.file?.path || '')}</code>. Runs of <b>${esc(pb)}</b> will use the master inventory afterwards.</p>
                    <label class="form-label" for="invp-type">Type <b>${esc(pb)}</b> to confirm</label><input class="form-control form-control-sm" id="invp-type" autocomplete="off">
                    <div class="form-text mt-2">A backup is kept in <code>.backups/</code>.</div>`,
                onSubmit: async () => {
                    if ($('invp-type').value.trim() !== pb) return fieldError('invp-type', 'Name does not match');
                    closeDialog();
                    try {
                        await api(`/api/inventory/playbook/${encodeURIComponent(pb)}`, { method: 'DELETE' });
                        showToast(`Inventory of ${pb} deleted`, 'success');
                        S.saved = S.draft;               // nothing left to lose
                        await loadPlaybooks();
                        await switchScope('playbook', S.playbooks[0] || '');
                    } catch (e) { showToast(e.message, 'error'); }
                },
            });
        });
        $('inv-import')?.addEventListener('click', () => $('inv-file-input').click());
        $('inv-upload')?.addEventListener('click', () => $('inv-file-input').click());
        $('inv-file-input').addEventListener('change', e => { importFile(e.target.files[0]); e.target.value = ''; });
        $('inv-export').addEventListener('click', () => {
            if (!S.file) return;
            download(S.saved, exportName());
            if (dirty()) showToast('Exported the saved version (your unsaved changes are not included)', 'info');
        });
        $('inv-download').addEventListener('click', () => S.file && download(S.draft, exportName(dirty() ? '-draft' : '')));
        $('inv-sync').addEventListener('click', async () => {
            if (dirty() && !confirm('Reload from disk and discard your unsaved changes?')) return;
            await Promise.all([loadDoc(), S.scope === 'playbook' ? loadPlaybooks() : null]);
            showToast('Inventory reloaded', 'info');
        });

        // left panel
        document.querySelectorAll('[data-left]').forEach(b => b.addEventListener('click', () => { S.left = b.dataset.left; S.leftLimit = 300; renderTree(); renderScope(); }));
        let qT;
        $('inv-q').addEventListener('input', e => { clearTimeout(qT); qT = setTimeout(() => { S.q = e.target.value; renderTree(); }, 120); });
        $('inv-add-left')?.addEventListener('click', () => S.left === 'groups' ? groupDialog('add') : hostDialog('add', null, S.sel?.type === 'group' ? S.sel.name : null));

        const tree = $('inv-tree');
        tree.addEventListener('click', e => {
            if (e.target.closest('.inv-menu')) return;                 // dropdown handled below
            if (e.target.closest('[data-more]')) { S.leftLimit += 300; renderTree(); return; }
            const t = e.target.closest('[data-toggle]');
            if (t) { const n = t.dataset.toggle; S.expanded.has(n) ? S.expanded.delete(n) : S.expanded.add(n); renderTree(); return; }
            const node = e.target.closest('.inv-node');
            if (!node) return;
            if (node.dataset.group) {
                const n = node.dataset.group;
                if (S.sel?.type === 'group' && S.sel.name === n && !S.expanded.has(n)) S.expanded.add(n);
                select({ type: 'group', name: n });
            } else select({ type: 'host', name: node.dataset.host });
        });
        tree.addEventListener('keydown', e => {
            const nodes = [...tree.querySelectorAll('.inv-node')];
            const cur = document.activeElement.closest?.('.inv-node');
            const i = nodes.indexOf(cur);
            if (i < 0) return;
            const go = j => { const n = nodes[Math.max(0, Math.min(nodes.length - 1, j))]; nodes.forEach(x => x.tabIndex = -1); n.tabIndex = 0; n.focus(); };
            if (e.key === 'ArrowDown') { e.preventDefault(); go(i + 1); }
            else if (e.key === 'ArrowUp') { e.preventDefault(); go(i - 1); }
            else if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); cur.click(); }
            else if ((e.key === 'ArrowRight' || e.key === 'ArrowLeft') && cur.dataset.group) {
                e.preventDefault();
                const n = cur.dataset.group;
                if (e.key === 'ArrowRight') S.expanded.add(n); else S.expanded.delete(n);
                renderTree();
                tree.querySelector(`[data-group="${CSS.escape(n)}"]`)?.focus();
            }
        });

        // actions anywhere on the page
        document.addEventListener('click', e => {
            const a = e.target.closest('[data-act]');
            if (a && ACTIONS[a.dataset.act] && a.closest('#inv-workspace, .inv-header')) { e.preventDefault(); ACTIONS[a.dataset.act](a.dataset.name); return; }
            const gl = e.target.closest('#inv-details [data-group]');
            if (gl) { select({ type: 'group', name: gl.dataset.group }); return; }
            const hl = e.target.closest('#inv-details [data-host]');
            if (hl) { select({ type: 'host', name: hl.dataset.host }); return; }
        });

        const details = $('inv-details');
        details.addEventListener('click', e => {
            const t = e.target.closest('[data-dtab]');
            if (t) { S.tab[S.sel.type] = t.dataset.dtab; renderDetails(); return; }
            const s = e.target.closest('[data-sort]');
            if (s) { const k = s.dataset.sort; S.hostSort = { key: k, dir: S.hostSort.key === k ? -S.hostSort.dir : 1 }; renderDetails(); return; }
            const p = e.target.closest('[data-page]');
            if (p) { S.hostPage += +p.dataset.page; renderDetails(); return; }
            const box = e.target.closest('.inv-kv');
            if (box) {
                if (e.target.closest('[data-kv-add]')) {
                    box.querySelector('.inv-kv-rows').insertAdjacentHTML('beforeend', box.querySelector('[data-kv-tpl]').innerHTML);
                    box.querySelector('.inv-kv-rows [data-kv-row]:last-child [data-kv=k]').focus();
                } else if (e.target.closest('[data-kv-del]')) e.target.closest('[data-kv-row]').remove();
                else if (e.target.closest('[data-kv-reset]')) renderDetails();
                else if (e.target.closest('[data-kv-save]')) saveKv(box);
                else if (e.target.closest('[data-reveal]')) {
                    const inp = e.target.closest('.inv-kv-val').querySelector('input');
                    inp.type = inp.type === 'password' ? 'text' : 'password';
                    e.target.closest('[data-reveal]').innerHTML = `<i class="bi ${inp.type === 'password' ? 'bi-eye' : 'bi-eye-slash'}"></i>`;
                }
            }
        });
        details.addEventListener('change', e => {
            if (e.target.matches('[data-check]')) { e.target.checked ? S.checked.add(e.target.dataset.check) : S.checked.delete(e.target.dataset.check); renderDetails(); }
            else if (e.target.matches('[data-check-all]')) {
                details.querySelectorAll('[data-check]').forEach(c => e.target.checked ? S.checked.add(c.dataset.check) : S.checked.delete(c.dataset.check));
                renderDetails();
            }
        });
        let hT;
        details.addEventListener('input', e => {
            if (e.target.id === 'inv-host-q') {
                clearTimeout(hT);
                hT = setTimeout(() => {
                    S.hostQ = e.target.value; S.hostPage = 0; renderDetails();
                    const q = $('inv-host-q'); q.focus(); q.setSelectionRange(q.value.length, q.value.length);
                }, 150);
            }
            if (e.target.matches('[data-kv]')) e.target.classList.remove('is-invalid');
        });

        // editor
        document.querySelectorAll('[data-editor]').forEach(b => b.addEventListener('click', () => setEditor(b.dataset.editor)));
        const ta = $('inv-text');
        let tT;
        ta.addEventListener('input', () => {
            S.draft = ta.value;
            paintRaw();
            renderFileBar();
            clearTimeout(tT);
            tT = setTimeout(() => {
                if (S.format === 'yaml') { S.errors = []; renderFileBar(); return; }
                reparse();
                if (S.sel && !exists(S.sel)) S.sel = { type: 'group', name: firstGroup() };
                renderTree(); renderDetails(); renderFileBar(); paintRaw();
                const p = $('inv-problems');
                p.hidden = !S.errors.length;
                renderEditorProblemsOnly();
            }, 250);
        });
        ta.addEventListener('scroll', syncScroll);
        ta.addEventListener('keydown', e => {
            if (e.key === 'Tab' && !e.shiftKey && !GUEST) {
                e.preventDefault();
                const { selectionStart: a, selectionEnd: b } = ta;
                ta.setRangeText('  ', a, b, 'end');
                ta.dispatchEvent(new Event('input'));
            }
        });
        $('inv-problems').addEventListener('click', e => {
            const b = e.target.closest('[data-line]');
            if (!b) return;
            setEditor('raw');
            const ln = +b.dataset.line;
            const lines = ta.value.split('\n');
            const start = lines.slice(0, ln - 1).join('\n').length + (ln > 1 ? 1 : 0);
            ta.focus(); ta.setSelectionRange(start, start + lines[ln - 1].length);
            ta.scrollTop = Math.max(0, (ln - 5) * parseFloat(getComputedStyle(ta).lineHeight));
            syncScroll();
        });
        $('inv-save')?.addEventListener('click', async () => { if (await save(S.draft)) showToast('Inventory saved', 'success'); });
        $('inv-discard')?.addEventListener('click', () => {
            if (!confirm('Discard all unsaved changes?')) return;
            if (S.serverModel && S.format !== (S.serverModel.file_info?.format || 'ini')) S.format = S.serverModel.file_info.format;
            S.draft = S.saved; ta.value = S.saved; reparse();
            if (S.sel && !exists(S.sel)) S.sel = { type: 'group', name: firstGroup() };
            renderAll();
        });
        $('inv-fullscreen').addEventListener('click', toggleFullscreen);
        document.addEventListener('keydown', e => {
            if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's' && document.activeElement === ta) { e.preventDefault(); $('inv-save')?.click(); }
            if (e.key === 'Escape' && $('inv-editor').classList.contains('is-full') && !document.querySelector('.modal.show')) toggleFullscreen();
        });
        $('inv-alert').addEventListener('click', async e => {
            const a = e.target.closest('[data-alert]')?.dataset.alert;
            if (a === 'reload') { S.saved = S.draft; await loadDoc(); showToast('Loaded the latest version', 'info'); }
            if (a === 'overwrite' && confirm('Replace the other change with your version? Their edit will only remain in .backups/.')) {
                if (await save(S.draft, { force: true })) showToast('Inventory saved', 'success');
            }
        });

        $('invDialogForm').addEventListener('submit', e => { e.preventDefault(); dialogSubmit?.(); });
        $('invDialogBody').addEventListener('input', e => e.target.classList.remove('is-invalid'));
        window.addEventListener('beforeunload', e => { if (dirty()) { e.preventDefault(); e.returnValue = ''; } });
    }

    function renderEditorProblemsOnly() {
        const p = $('inv-problems');
        p.innerHTML = S.errors.slice(0, 8).map(e => `<button type="button" class="inv-problem" data-line="${e.line}"><i class="bi bi-x-circle"></i>Line ${e.line}: ${esc(e.message)}</button>`).join('');
        p.hidden = !S.errors.length;
    }

    function toggleFullscreen() {
        const ed = $('inv-editor');
        const on = !ed.classList.contains('is-full');
        ed.classList.toggle('is-full', on);
        document.body.classList.toggle('inv-no-scroll', on);
        $('inv-fullscreen').innerHTML = `<i class="bi ${on ? 'bi-fullscreen-exit' : 'bi-arrows-fullscreen'}"></i>`;
        $('inv-fullscreen').title = on ? 'Exit full screen (Esc)' : 'Full screen';
        if (on && S.editor === 'raw') $('inv-text').focus();
    }

    document.addEventListener('DOMContentLoaded', async () => {
        bind();
        let saved = null;
        try { saved = JSON.parse(localStorage.getItem('inv.scope') || 'null'); } catch { /* ignore */ }
        await loadPlaybooks();
        if (saved?.scope === 'playbook' && S.playbooks.includes(saved.playbook)) {
            S.scope = 'playbook'; S.playbook = saved.playbook; renderPlaybookSelect();
        }
        await loadDoc({ keepSel: false });
    });

    // exposed for tests / debugging
    window.InventoryManager = { parseIni, Edit, validateIni, state: S };
})();
