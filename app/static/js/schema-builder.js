/**
 * UI Schema Builder — edits ui_schema.yml for a playbook.
 *
 * Layout: field list on the left, editor for the selected field on the right
 * (Basics · Value · Help · Layout · Visibility rules).
 *
 * Round-trip safety: every field attribute the builder does not edit itself is
 * written back unchanged, and the server keeps top-level blocks it does not
 * receive (metadata, ai_configuration, …), so saving never drops data.
 */

let schemaData = [];
let schemaUploadsEnabled = false;
let schemaUploadsDestinationDir = '';
let schemaUploadsAllowedTags = [];
let schemaAvailableTags = [];
let sbSelected = -1;          // index into schemaData
let sbFilter = 'all';         // all | main | advanced | new
let sbDirty = false;

const SB_TYPES = [
    ['text', 'Text', 'bi-input-cursor-text'],
    ['number', 'Number', 'bi-123'],
    ['password', 'Password', 'bi-key'],
    ['textarea', 'Multi-line text', 'bi-text-paragraph'],
    ['checkbox', 'Toggle', 'bi-toggle-on'],
    ['select', 'Dropdown', 'bi-menu-button-wide'],
    ['vault', 'Vault secret', 'bi-safe2'],
    ['public_key', 'Public key', 'bi-key-fill'],
    ['private_key', 'Private key', 'bi-file-earmark-lock'],
];
// Builder-only properties that are never written to the YAML file
const SB_TRANSIENT = new Set(['status', 'source', 'isManual', 'detected_default', 'value_mode', 'advanced', 'option_labels', 'option_names']);
// Properties written explicitly (in this order) by fieldToYaml
const SB_ORDER = ['name', 'type', 'label', 'description', 'help_text', 'group', 'required', 'placeholder', 'default',
                  'options', 'field_width', 'dependencies', 'accept', 'upload_destination_enabled',
                  'destination_dir', 'protected'];
const SB_NAME_RE = /^[A-Za-z_][A-Za-z0-9_]*$/;

/* Select options can carry display names: [{value, label}] in the file, kept here as
   f.options (values) + f.option_labels ({value: label}) + f.option_names (toggle). */
function normalizeFieldOptions(f) {
    if (!f || !Array.isArray(f.options)) return f;
    const values = [], labels = {};
    for (const o of f.options) {
        if (o && typeof o === 'object') {
            if (o.value == null) continue;
            const v = String(o.value);
            if (o.label && String(o.label).trim() && String(o.label) !== v) labels[v] = String(o.label).trim();
            if (!values.includes(v)) values.push(v);
        } else if (o != null && !values.includes(String(o))) values.push(String(o));
    }
    f.options = values;
    f.option_labels = { ...(f.option_labels || {}), ...labels };
    if (Object.keys(labels).length) f.option_names = true;
    return f;
}
const optLabel = (f, o) => (f && f.option_names && f.option_labels && f.option_labels[String(o)]) || String(o);

/** "Name = value", "Name<TAB>value", "Name | value", "Name, value" (any mix, e.g. "Name<TAB>=<TAB>value") or just "value" per line. */
function parseOptionLines(text) {
    const out = [];
    const STRONG = /\s*(?:=|\||\t)[\s=|]*/;                  // first "=", "|" or tab run (with whitespace around it)
    const COMMA = /\s*,\s*/;                                // only when there is no stronger separator
    const clean = v => v.replace(/^[\s=|,]+|[\s=|,]+$/g, '');
    for (const raw of String(text || '').split(/\r?\n/)) {
        const line = clean(raw);
        if (!line || line.startsWith('#')) continue;
        const m = STRONG.exec(line) || COMMA.exec(line);
        if (!m || m.index === 0) { out.push({ value: line, label: '' }); continue; }
        let label = clean(line.slice(0, m.index));
        let value = clean(line.slice(m.index + m[0].length));
        if (!value) { out.push({ value: label, label: '' }); continue; }
        // an OCI / AWS style ID on the left means the order is "value = name"
        if (/^(ocid1\.|ami-|arn:|\/subscriptions\/)/.test(label) && !/^(ocid1\.|ami-|arn:)/.test(value)) [label, value] = [value, label];
        out.push({ value, label });
    }
    return out;
}

// ── Uploads configuration (unchanged behaviour) ──────────────────────────────

function parseUploadsConfigFromYaml(yamlText) {
    const enabledMatch = yamlText.match(/^[ \t]*uploads_enabled:[ \t]*(true|false)/mi);
    const destinationMatch = yamlText.match(/^[ \t]*uploads_destination_dir:[ \t]*["']?([^\n"']*)["']?/mi);
    const inlineTagsMatch = yamlText.match(/^[ \t]*uploads_allowed_tags:[ \t]*\[(.*?)\][ \t]*$/mi);
    const blockTagsMatch = yamlText.match(/^[ \t]*uploads_allowed_tags:[ \t]*\n((?:[ \t]*-[ \t]*[^\n]+\n?)*)/mi);
    let allowedTags = [];
    if (inlineTagsMatch && inlineTagsMatch[1].trim()) {
        allowedTags = inlineTagsMatch[1].split(',').map(t => t.trim().replace(/^['"]|['"]$/g, '')).filter(Boolean);
    } else if (blockTagsMatch && blockTagsMatch[1].trim()) {
        allowedTags = blockTagsMatch[1].split('\n')
            .map(line => line.replace(/^[ \t]*-[ \t]*/, '').trim().replace(/^['"]|['"]$/g, '')).filter(Boolean);
    }
    return {
        enabled: enabledMatch ? enabledMatch[1].toLowerCase() === 'true' : false,
        destinationDir: destinationMatch ? (destinationMatch[1] || '').trim() : '',
        allowedTags,
    };
}

function normalizeTagList(tags) {
    const seen = new Set();
    return (tags || []).map(t => String(t || '').trim()).filter(t => t.length > 0).filter(t => {
        const key = t.toLowerCase();
        if (seen.has(key)) return false;
        seen.add(key);
        return true;
    });
}

async function loadSchemaAvailableTags() {
    try {
        const response = await fetch(`/api/playbooks/${encodeURIComponent(PLAYBOOK_NAME)}/metadata`);
        schemaAvailableTags = response.ok ? normalizeTagList((await response.json()).tags || []) : [];
    } catch (e) {
        schemaAvailableTags = [];
    }
}

function setSchemaUploadsEnabled(enabled) {
    schemaUploadsEnabled = !!enabled;
    sbDirty = true;
    renderUploadsConfig();
}

function setSchemaUploadsDestinationDir(value) {
    schemaUploadsDestinationDir = (value || '').trim();
    sbDirty = true;
}

function toggleSchemaUploadAllowedTag(tag, checked) {
    const t = String(tag || '').trim();
    if (!t) return;
    schemaUploadsAllowedTags = checked
        ? normalizeTagList([...schemaUploadsAllowedTags, t])
        : schemaUploadsAllowedTags.filter(x => x.toLowerCase() !== t.toLowerCase());
    sbDirty = true;
    renderUploadsConfig();
}

function renderUploadsConfig() {
    const box = document.getElementById('schema-uploads-config-box');
    if (!box) return;
    box.classList.toggle('d-none', !schemaUploadsEnabled);
    const grid = document.getElementById('schema-uploads-tags-grid');
    if (!grid || !schemaUploadsEnabled) return;
    const available = normalizeTagList(schemaAvailableTags);
    const selected = normalizeTagList(schemaUploadsAllowedTags);
    schemaUploadsAllowedTags = selected;
    if (!available.length) {
        grid.innerHTML = '<span class="text-muted small">No tags detected in the playbook.</span>';
        return;
    }
    grid.innerHTML = available.map(tag => {
        const checked = selected.some(s => s.toLowerCase() === tag.toLowerCase());
        return `<label class="form-check form-check-inline me-3 mb-1">
            <input class="form-check-input" type="checkbox" ${checked ? 'checked' : ''}
                   data-tag="${escapeHtml(tag)}" onchange="toggleSchemaUploadAllowedTag(this.dataset.tag, this.checked)">
            <span class="form-check-label small">${escapeHtml(tag)}</span></label>`;
    }).join('');
}

// ── Open / generate ──────────────────────────────────────────────────────────

async function showSchemaBuilder() {
    await loadSchemaAvailableTags();
    const modalEl = document.getElementById('schemaBuilderModal');
    const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
    schemaData = [];
    sbSelected = -1;
    sbFilter = 'all';
    sbDirty = false;
    schemaUploadsEnabled = false;
    schemaUploadsDestinationDir = '';
    schemaUploadsAllowedTags = [];
    syncUploadsInputs();
    hideSchemaError();
    renderSchemaBuilder();
    modal.show();

    try {
        const resp = await fetch(`/api/playbooks/${encodeURIComponent(PLAYBOOK_NAME)}/ui_schema/parsed`);
        if (resp.ok) {
            const result = await resp.json();
            if (Object.prototype.hasOwnProperty.call(result, 'uploads_enabled')) {
                schemaUploadsEnabled = !!result.uploads_enabled;
                schemaUploadsDestinationDir = result.uploads_destination_dir || '';
                schemaUploadsAllowedTags = normalizeTagList(result.uploads_allowed_tags || []);
            } else {
                const rawResp = await fetch(`/api/playbooks/${encodeURIComponent(PLAYBOOK_NAME)}/ui_schema`);
                if (rawResp.ok) {
                    const parsed = parseUploadsConfigFromYaml(await rawResp.text());
                    schemaUploadsEnabled = parsed.enabled;
                    schemaUploadsDestinationDir = parsed.destinationDir;
                    schemaUploadsAllowedTags = normalizeTagList(parsed.allowedTags || []);
                }
            }
            syncUploadsInputs();
            if (result.fields && result.fields.length) {
                schemaData = result.fields.map(normalizeFieldOptions);
                setSchemaStats('Loaded from saved schema');
            }
        }
    } catch (e) { /* non-fatal: Generate still works */ }
    sbSelected = schemaData.findIndex(f => !f.protected);
    renderSchemaBuilder();
}

function syncUploadsInputs() {
    const toggle = document.getElementById('schema-enable-uploads');
    if (toggle) toggle.checked = schemaUploadsEnabled;
    const dest = document.getElementById('schema-uploads-destination');
    if (dest) dest.value = schemaUploadsDestinationDir;
    renderUploadsConfig();
}

async function generateSchema() {
    hideSchemaError();
    const btn = document.getElementById('sb-generate-btn');
    if (btn) btn.disabled = true;
    try {
        const response = await fetch(`/api/playbooks/${encodeURIComponent(PLAYBOOK_NAME)}/generate-schema`, { method: 'POST' });
        if (!response.ok) throw new Error((await response.json()).detail || 'Failed to generate schema');
        const result = await response.json();
        const selectedName = schemaData[sbSelected]?.name;
        schemaData = (result.schema || []).map(normalizeFieldOptions);
        schemaUploadsEnabled = !!result.uploads_enabled;
        schemaUploadsDestinationDir = result.uploads_destination_dir || '';
        schemaUploadsAllowedTags = normalizeTagList(result.uploads_allowed_tags || []);
        syncUploadsInputs();
        sbDirty = true;
        const idx = schemaData.findIndex(f => f.name === selectedName);
        sbSelected = idx >= 0 ? idx : schemaData.findIndex(f => !f.protected);
        setSchemaStats(`${result.new_count} new · ${result.removed_count} removed`);
        renderSchemaBuilder();
        showToast(result.new_count || result.removed_count
            ? `Schema refreshed from the playbook: ${result.new_count} new, ${result.removed_count} removed`
            : 'Schema is already up to date with the playbook', result.new_count || result.removed_count ? 'success' : 'info');
    } catch (error) {
        showSchemaError(error.message);
    } finally {
        if (btn) btn.disabled = false;
    }
}

function addManualField() {
    let n = 1;
    while (schemaData.some(f => f.name === `new_variable_${n}`)) n += 1;
    schemaData.push({
        name: `new_variable_${n}`, type: 'text', label: `New Variable ${n}`, required: false, default: '',
        advanced: sbFilter === 'advanced', status: 'new', source: 'manual', isManual: true,
    });
    sbSelected = schemaData.length - 1;
    sbDirty = true;
    if (sbFilter === 'new' || sbFilter === 'main' || sbFilter === 'advanced') { /* keep filter */ } else sbFilter = 'all';
    renderSchemaBuilder();
    setTimeout(() => document.getElementById('sb-f-name')?.select(), 50);
}

// ── Rendering ────────────────────────────────────────────────────────────────

function typeMeta(type) {
    return SB_TYPES.find(t => t[0] === type) || ['text', capitalize(type || 'text'), 'bi-input-cursor-text'];
}

function visibleFieldIndexes() {
    const q = (document.getElementById('schema-search')?.value || '').trim().toLowerCase();
    return schemaData.map((f, i) => i).filter(i => {
        const f = schemaData[i];
        if (sbFilter === 'main' && f.advanced) return false;
        if (sbFilter === 'advanced' && !f.advanced) return false;
        if (sbFilter === 'new' && f.status !== 'new') return false;
        if (!q) return true;
        return [f.name, f.label, f.help_text, f.description].some(v => String(v || '').toLowerCase().includes(q));
    });
}

function renderSchemaBuilder() {
    renderFieldList();
    renderFieldEditor();
    renderCounts();
}

/* kept for older callers */
function updateSchemaTable() { renderSchemaBuilder(); }

function renderCounts() {
    const active = schemaData.filter(f => f.status !== 'removed');
    const count = (pred) => active.filter(pred).length;
    const set = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
    set('sb-count-all', active.length);
    set('sb-count-main', count(f => !f.advanced));
    set('sb-count-advanced', count(f => f.advanced));
    set('sb-count-new', schemaData.filter(f => f.status === 'new').length);
    document.querySelectorAll('#schemaBuilderModal [data-sb-filter]').forEach(b => {
        b.classList.toggle('active', b.dataset.sbFilter === sbFilter);
        b.setAttribute('aria-pressed', String(b.dataset.sbFilter === sbFilter));
    });
}

function renderFieldList() {
    const list = document.getElementById('sb-field-list');
    if (!list) return;
    if (!schemaData.length) {
        list.innerHTML = `<div class="sb-empty"><i class="bi bi-ui-checks-grid"></i>
            <div class="fw-semibold">No fields yet</div>
            <div>Use <b>Generate from playbook</b> to detect variables, or add a field manually.</div></div>`;
        return;
    }
    const idx = visibleFieldIndexes();
    if (!idx.length) {
        list.innerHTML = '<div class="sb-empty"><i class="bi bi-search"></i><div>No fields match.</div></div>';
        return;
    }
    list.innerHTML = idx.map(i => {
        const f = schemaData[i];
        const [, typeLabel, icon] = typeMeta(f.type);
        const badges = [];
        if (f.protected) badges.push('<span class="sb-badge" title="System field">system</span>');
        if (f.status === 'new') badges.push('<span class="sb-badge sb-badge-new">new</span>');
        if (f.status === 'removed') badges.push('<span class="sb-badge sb-badge-removed">removed</span>');
        if (f.advanced) badges.push('<span class="sb-badge">adv</span>');
        const mode = sbModeField();
        const modes = mode && f !== mode ? modesOf(f, mode) : null;
        if (modes) badges.push(`<span class="sb-badge sb-badge-mode" title="Shown in: ${escapeHtml(modes.join(', '))}">${escapeHtml(modes.length === 1 ? modes[0] : modes.length + ' modes')}</span>`);
        const otherRules = (f.dependencies || []).length - (modes ? 1 : 0);
        if (otherRules > 0) badges.push('<i class="bi bi-eye sb-rule-icon" title="Has visibility rules"></i>');
        return `<button type="button" class="sb-item${i === sbSelected ? ' active' : ''}${f.status === 'removed' ? ' removed' : ''}"
                        data-index="${i}" role="option" aria-selected="${i === sbSelected}">
            <i class="bi ${icon} sb-item-icon" title="${escapeHtml(typeLabel)}"></i>
            <span class="sb-item-text">
              <span class="sb-item-label">${escapeHtml(f.label || f.name)}${f.required ? '<span class="sb-req">*</span>' : ''}</span>
              <span class="sb-item-name">${escapeHtml(f.name)}${f.group ? ` · ${escapeHtml(f.group)}` : ''}</span>
            </span>
            <span class="sb-item-badges">${badges.join('')}</span>
          </button>`;
    }).join('');
}

/** The operation-mode field (a select with options), when the schema has one. */
function sbModeField() {
    const name = (typeof PLAYBOOK_MODE_FIELD !== 'undefined' && PLAYBOOK_MODE_FIELD) || 'operation_mode';
    const f = schemaData.find(o => o.name === name && o.status !== 'removed');
    return f && f.type === 'select' && (f.options || []).length ? f : null;
}

/** Index of the "show when mode is one of …" rule on *f*, or -1. */
function modeRuleIndex(f, mode) {
    return (f.dependencies || []).findIndex(r => r.source_field === mode.name && r.action !== 'hide'
        && (r.operator === 'in' || r.operator === 'equals' || !r.operator));
}

function modesOf(f, mode) {
    const ri = modeRuleIndex(f, mode);
    if (ri < 0) return null;                                   // all modes
    const v = f.dependencies[ri].value;
    return (Array.isArray(v) ? v : [v]).map(String);
}

function setModes(f, mode, list) {
    const ri = modeRuleIndex(f, mode);
    const all = mode.options.map(String);
    const chosen = all.filter(o => list.includes(o));
    if (!chosen.length || chosen.length === all.length) {     // every mode → no rule needed
        if (ri >= 0) f.dependencies.splice(ri, 1);
        if (f.dependencies && !f.dependencies.length) delete f.dependencies;
        return;
    }
    const rule = { action: 'show', source_field: mode.name, operator: 'in', value: chosen };
    f.dependencies = f.dependencies || [];
    if (ri >= 0) f.dependencies[ri] = rule; else f.dependencies.unshift(rule);
}

function fieldNameOptions(excludeIndex, selected) {
    return schemaData.map((f, i) => ({ f, i }))
        .filter(({ f, i }) => i !== excludeIndex && f.status !== 'removed' && !f.protected)
        .map(({ f }) => `<option value="${escapeHtml(f.name)}" ${f.name === selected ? 'selected' : ''}>${escapeHtml(f.label || f.name)} (${escapeHtml(f.name)})</option>`)
        .join('');
}

function ruleValueInput(ruleIndex, rule) {
    const src = schemaData.find(f => f.name === rule.source_field);
    const v = rule.value;
    if (rule.operator === 'in' || rule.operator === 'not_in') {
        const list = (Array.isArray(v) ? v : (v == null || v === '' ? [] : [v])).map(String);
        return `<input type="text" class="form-control form-control-sm" data-rule="${ruleIndex}" data-rule-key="value" data-rule-list="1"
                       value="${escapeHtml(list.join(', '))}" placeholder="${escapeHtml(src?.options?.length ? src.options.join(', ') : 'a, b, c')}"
                       title="Comma-separated values">`;
    }
    if (src && src.type === 'checkbox') {
        const on = v === true || String(v).toLowerCase() === 'true';
        return `<select class="form-select form-select-sm" data-rule="${ruleIndex}" data-rule-key="value" data-rule-bool="1">
            <option value="true" ${on ? 'selected' : ''}>On</option><option value="false" ${!on ? 'selected' : ''}>Off</option></select>`;
    }
    if (src && src.type === 'select' && (src.options || []).length) {
        return `<select class="form-select form-select-sm" data-rule="${ruleIndex}" data-rule-key="value">
            ${src.options.map(o => `<option value="${escapeHtml(o)}" ${String(o) === String(v) ? 'selected' : ''}>${escapeHtml(optLabel(src, o))}</option>`).join('')}</select>`;
    }
    return `<input type="text" class="form-control form-control-sm" data-rule="${ruleIndex}" data-rule-key="value"
                   value="${escapeHtml(v == null ? '' : v)}" placeholder="value">`;
}

function renderFieldEditor() {
    const pane = document.getElementById('sb-editor');
    if (!pane) return;
    const f = schemaData[sbSelected];
    if (!f) {
        pane.innerHTML = `<div class="sb-empty sb-empty-editor"><i class="bi bi-cursor"></i>
            <div>Select a field to edit it.</div></div>`;
        return;
    }
    const removed = f.status === 'removed';
    const locked = removed || f.protected;
    const dis = locked ? 'disabled' : '';
    const nameEditable = !locked && (f.isManual || f.status === 'new');
    const t = f.type || 'text';
    const width = f.field_width || 'medium';
    const isBool = t === 'checkbox';
    const defOn = f.default === true || f.default === 'true';

    let valueSection = '';
    if (isBool) {
        valueSection = `<div class="form-check form-switch">
            <input class="form-check-input" type="checkbox" id="sb-f-default-bool" ${defOn ? 'checked' : ''} ${dis}>
            <label class="form-check-label" for="sb-f-default-bool">On by default</label></div>`;
    } else if (t === 'select') {
        const opts = f.options || [];
        const named = !!f.option_names;
        const labels = f.option_labels || {};
        const list = named
            ? (opts.length ? `<div class="sb-optnames">${opts.map((o, oi) => `
                <div class="sb-optname-row">
                  <input type="text" class="form-control form-control-sm" data-opt-label="${oi}" value="${escapeHtml(labels[o] || '')}"
                         placeholder="Display name" aria-label="Display name for ${escapeHtml(o)}" ${dis}>
                  <code class="sb-optname-value" title="${escapeHtml(o)}">${escapeHtml(o)}</code>
                  ${locked ? '' : `<button type="button" class="sb-chip-x" data-remove-option="${oi}" aria-label="Remove ${escapeHtml(o)}">×</button>`}
                </div>`).join('')}</div>` : '<span class="text-muted small">No options yet</span>')
            : `<div class="sb-chips">${opts.map((o, oi) => `<span class="sb-chip" title="${escapeHtml(o)}">${escapeHtml(o)}${locked ? '' :
                `<button type="button" class="sb-chip-x" data-remove-option="${oi}" aria-label="Remove ${escapeHtml(o)}">×</button>`}</span>`).join('')
                || '<span class="text-muted small">No options yet</span>'}</div>`;
        valueSection = `
          <div class="sb-opt-head">
            <label class="form-label mb-0">Options</label>
            <label class="sb-mini-switch" title="Show a friendly name in the run form; the value is still what the playbook receives">
              <input class="form-check-input" type="checkbox" id="sb-f-optnames" ${named ? 'checked' : ''} ${dis}>
              <span>Display names</span>
            </label>
          </div>
          ${named ? '<div class="form-text mt-0 mb-2">Users pick the display name; the playbook gets the value on the right.</div>' : ''}
          ${list}
          ${locked ? '' : `<div class="input-group input-group-sm mt-2">
              ${named ? '<input type="text" class="form-control" id="sb-new-option-label" placeholder="Display name" aria-label="Display name">' : ''}
              <input type="text" class="form-control${named ? ' sb-mono' : ''}" id="sb-new-option" placeholder="${named ? 'Value (e.g. ocid1.image…)' : 'Add an option and press Enter'}" aria-label="Option value">
              <button class="btn btn-outline-secondary" type="button" id="sb-add-option">Add</button></div>
            <div><button type="button" class="btn btn-link btn-sm px-0 mt-1" id="sb-paste-toggle"><i class="bi bi-clipboard-plus me-1"></i>Paste a list…</button></div>
            <div class="sb-paste" id="sb-paste" hidden>
              <textarea class="form-control form-control-sm sb-mono" id="sb-paste-text" rows="5" spellcheck="false"
                placeholder="One per line:\nOracle Linux 9.8 = ocid1.image.oc1...\nUbuntu 24.04 = ocid1.image.oc1...\n(or just a value per line)"></textarea>
              <div class="d-flex align-items-center gap-2 mt-2">
                <span class="form-text m-0">Separators: <code>=</code>, tab, <code>|</code> or <code>,</code>. Existing values get their names updated.</div>
                <button type="button" class="btn btn-sm btn-primary ms-auto" id="sb-paste-add">Add options</button>
              </div>
            </div>`}
          <label class="form-label d-block mt-3" for="sb-f-default">Default</label>
          <select class="form-select form-select-sm" id="sb-f-default" ${dis}>
            <option value="">— none —</option>
            ${opts.map(o => `<option value="${escapeHtml(o)}" ${String(o) === String(f.default ?? '') ? 'selected' : ''}>${escapeHtml(optLabel(f, o))}</option>`).join('')}
          </select>`;
    } else if (t === 'public_key' || t === 'private_key') {
        const fmt = f.key_format || (t === 'private_key' ? 'path' : 'content');
        valueSection = `<div class="text-muted small mb-2">At run time the user picks a key saved in Settings → Credentials &amp; Files, uploads a file or pastes it.
              ${t === 'private_key' ? 'Private keys never reach the browser and are deleted after the run.' : ''}</div>
          <label class="form-label" for="sb-f-keyfmt">The playbook receives</label>
          <select class="form-select form-select-sm" id="sb-f-keyfmt" ${dis}>
            <option value="content" ${fmt === 'content' ? 'selected' : ''}>The key text</option>
            <option value="path" ${fmt === 'path' ? 'selected' : ''}>A path to a temporary key file (0600)</option>
          </select>
          <div class="form-text">${t === 'private_key' ? 'Use a path for <code>ansible_ssh_private_key_file</code>-style variables.' : 'Use the key text for authorized_keys / cloud-init style variables.'}</div>`;
    } else if (t === 'vault') {
        valueSection = '<div class="text-muted small">The user picks a vault and secret key when running the playbook.</div>';
    } else {
        const secret = t === 'password';
        valueSection = `<div class="row g-2">
          <div class="col-md-6">
            <label class="form-label" for="sb-f-default">Default value</label>
            ${t === 'textarea'
                ? `<textarea class="form-control form-control-sm sb-mono" id="sb-f-default" rows="3" ${dis}>${escapeHtml(f.default ?? '')}</textarea>`
                : `<input type="${secret ? 'password' : (t === 'number' ? 'number' : 'text')}" class="form-control form-control-sm" id="sb-f-default"
                          value="${escapeHtml(f.default ?? '')}" autocomplete="new-password" ${dis}>`}
            ${secret ? '<div class="form-text">Stored in the schema file in plain text — prefer leaving it empty; users can type it or pick a vault secret when running.</div>' : ''}
          </div>
          <div class="col-md-6">
            <label class="form-label" for="sb-f-placeholder">Placeholder</label>
            <input type="text" class="form-control form-control-sm" id="sb-f-placeholder" value="${escapeHtml(f.placeholder || '')}" ${dis}>
          </div></div>`;
    }
    if (f.detected_default !== undefined && f.detected_default !== null && f.detected_default !== '' && !isBool) {
        valueSection += `<div class="form-text">Detected in the playbook: <code>${escapeHtml(String(f.detected_default).slice(0, 120))}</code></div>`;
    }

    const mode = sbModeField();
    const showModes = mode && f !== mode && !f.protected;
    const modeRi = showModes ? modeRuleIndex(f, mode) : -1;
    const activeModes = showModes ? (modesOf(f, mode) || mode.options.map(String)) : [];
    const modeHtml = showModes ? `
        <div class="sb-modes">
          <div class="sb-modes-head"><i class="bi bi-toggles2"></i>Show in ${escapeHtml(mode.label || mode.name)}</div>
          <div class="sb-mode-chips" role="group" aria-label="Operation modes">
            ${mode.options.map(o => `<label class="sb-mode-chip">
                <input type="checkbox" data-mode-opt="${escapeHtml(o)}" ${activeModes.includes(String(o)) ? 'checked' : ''} ${dis}>
                <span title="${escapeHtml(o)}">${escapeHtml(optLabel(mode, o))}</span></label>`).join('')}
          </div>
          <div class="form-text">${modeRi < 0 ? 'Visible in every mode.' : 'Hidden in the other modes.'}</div>
        </div>` : '';

    const rules = f.dependencies || [];
    const generic = rules.map((r, ri) => ({ r, ri })).filter(({ ri }) => ri !== modeRi);
    const rulesHtml = generic.length ? generic.map(({ r, ri }) => `
        <div class="sb-rule">
          <select class="form-select form-select-sm" data-rule="${ri}" data-rule-key="action" ${dis}>
            <option value="show" ${r.action !== 'hide' ? 'selected' : ''}>Show</option>
            <option value="hide" ${r.action === 'hide' ? 'selected' : ''}>Hide</option>
          </select>
          <span class="sb-rule-word">when</span>
          <select class="form-select form-select-sm" data-rule="${ri}" data-rule-key="source_field" ${dis}>
            <option value="">field…</option>${fieldNameOptions(sbSelected, r.source_field)}
          </select>
          <select class="form-select form-select-sm sb-rule-op" data-rule="${ri}" data-rule-key="operator" ${dis}>
            <option value="equals" ${!['not_equals', 'in', 'not_in'].includes(r.operator) ? 'selected' : ''}>is</option>
            <option value="not_equals" ${r.operator === 'not_equals' ? 'selected' : ''}>is not</option>
            <option value="in" ${r.operator === 'in' ? 'selected' : ''}>is one of</option>
            <option value="not_in" ${r.operator === 'not_in' ? 'selected' : ''}>is none of</option>
          </select>
          ${ruleValueInput(ri, r)}
          ${locked ? '' : `<button type="button" class="btn btn-sm btn-link sb-rule-del" data-remove-rule="${ri}" title="Remove rule"><i class="bi bi-x-lg"></i></button>`}
        </div>`).join('') : `<div class="text-muted small">${showModes ? 'No other rules.' : 'Always visible.'}</div>`;

    pane.innerHTML = `
      <div class="sb-editor-head">
        <div class="min-w-0">
          <div class="sb-editor-title">${escapeHtml(f.label || f.name)}</div>
          <code class="sb-editor-name">${escapeHtml(f.name)}</code>
        </div>
        <div class="d-flex gap-2 flex-shrink-0">
          ${f.protected ? '<span class="sb-badge"><i class="bi bi-shield-lock me-1"></i>System field</span>'
            : removed ? '<button type="button" class="btn btn-sm btn-outline-secondary" id="sb-restore"><i class="bi bi-arrow-counterclockwise me-1"></i>Restore</button>'
            : '<button type="button" class="btn btn-sm btn-outline-danger" id="sb-remove"><i class="bi bi-trash me-1"></i>Remove</button>'}
        </div>
      </div>
      ${f.protected ? '<div class="alert alert-secondary py-2 small mb-3">Filled automatically from the host picker. This field cannot be changed or removed.</div>' : ''}
      ${removed ? '<div class="alert alert-warning py-2 small mb-3">This field will be removed from the schema when you save.</div>' : ''}

      <section class="sb-section">
        <h6>Basics</h6>
        <div class="row g-2">
          <div class="col-md-6">
            <label class="form-label" for="sb-f-label">Label</label>
            <input type="text" class="form-control form-control-sm" id="sb-f-label" value="${escapeHtml(f.label || '')}" ${dis}>
          </div>
          <div class="col-md-6">
            <label class="form-label" for="sb-f-type">Input type</label>
            <select class="form-select form-select-sm" id="sb-f-type" ${dis}>
              ${SB_TYPES.map(([v, l]) => `<option value="${v}" ${v === t ? 'selected' : ''}>${l}</option>`).join('')}
            </select>
          </div>
          <div class="col-12">
            <label class="form-label" for="sb-f-name">Variable name</label>
            <input type="text" class="form-control form-control-sm sb-mono" id="sb-f-name" value="${escapeHtml(f.name)}"
                   ${nameEditable ? '' : 'readonly'} spellcheck="false">
            ${nameEditable ? '<div class="form-text">Letters, digits and underscores; must match the variable used in the playbook.</div>' : ''}
          </div>
        </div>
      </section>

      <section class="sb-section"><h6>Value</h6>${valueSection}</section>

      <section class="sb-section">
        <h6>Help</h6>
        <label class="form-label" for="sb-f-help">Help text <span class="text-muted fw-normal">(shown on hover)</span></label>
        <textarea class="form-control form-control-sm" id="sb-f-help" rows="2" ${dis}>${escapeHtml(f.help_text || '')}</textarea>
        ${f.description !== undefined && f.description !== '' || f.protected ? `
        <label class="form-label mt-2" for="sb-f-description">Description</label>
        <textarea class="form-control form-control-sm" id="sb-f-description" rows="2" ${dis}>${escapeHtml(f.description || '')}</textarea>` : ''}
      </section>

      <section class="sb-section">
        <h6>Layout</h6>
        <div class="row g-2 mb-3">
          <div class="col-md-7">
            <label class="form-label" for="sb-f-group">Group <span class="text-muted fw-normal">(section in the run form)</span></label>
            <input type="text" class="form-control form-control-sm" id="sb-f-group" list="sb-group-list"
                   value="${escapeHtml(f.group || '')}" placeholder="e.g. Networking — leave empty for General" ${dis}>
            <datalist id="sb-group-list">${[...new Set(schemaData.map(o => o.group).filter(Boolean))]
                .map(g => `<option value="${escapeHtml(g)}">`).join('')}</datalist>
          </div>
        </div>
        <div class="d-flex flex-wrap align-items-center gap-4">
          <div>
            <div class="form-label mb-1">Width</div>
            <div class="btn-group btn-group-sm sb-seg" role="group" aria-label="Field width">
              ${['small', 'medium', 'large'].map(w => `<button type="button" class="btn btn-outline-secondary${w === width ? ' active' : ''}"
                    data-width="${w}" ${dis}>${capitalize(w)}</button>`).join('')}
            </div>
          </div>
          <div class="form-check form-switch mb-0">
            <input class="form-check-input" type="checkbox" id="sb-f-required" ${f.required ? 'checked' : ''} ${dis || (isBool ? 'disabled' : '')}>
            <label class="form-check-label" for="sb-f-required">Required</label>
          </div>
          <div class="form-check form-switch mb-0">
            <input class="form-check-input" type="checkbox" id="sb-f-advanced" ${f.advanced ? 'checked' : ''} ${dis}>
            <label class="form-check-label" for="sb-f-advanced">Advanced option</label>
          </div>
        </div>
      </section>

      <section class="sb-section">
        <div class="d-flex justify-content-between align-items-center">
          <h6 class="mb-0">Visibility rules</h6>
          ${locked ? '' : '<button type="button" class="btn btn-sm btn-outline-secondary" id="sb-add-rule"><i class="bi bi-plus-lg me-1"></i>Add rule</button>'}
        </div>
        ${modeHtml}
        <div class="sb-rules mt-2">${rulesHtml}</div>
        ${rules.length > 1 ? '<div class="form-text">All "Show" rules must match; any matching "Hide" rule hides the field.</div>' : ''}
      </section>`;
}

// ── Editing ──────────────────────────────────────────────────────────────────

function markDirty() { sbDirty = true; }

function updateField(index, property, value) {
    const f = schemaData[index];
    if (!f) return;
    if (value === '' || value === undefined) delete f[property];
    else f[property] = value;
    markDirty();
}

function updateFieldType(index, newType) {
    const f = schemaData[index];
    if (!f) return;
    const oldType = f.type;
    f.type = newType;
    if (oldType === 'select' && newType !== 'select') delete f.options;
    if (!['public_key', 'private_key'].includes(newType)) delete f.key_format;
    if (newType === 'select' && !f.options) f.options = [];
    if (newType === 'checkbox') { f.default = f.default === true || f.default === 'true'; delete f.required; delete f.placeholder; }
    else if (oldType === 'checkbox') delete f.default;
    markDirty();
    renderSchemaBuilder();
}

function bindSchemaBuilder() {
    const modal = document.getElementById('schemaBuilderModal');
    if (!modal || modal.dataset.bound) return;
    modal.dataset.bound = '1';

    document.getElementById('sb-field-list').addEventListener('click', ev => {
        const item = ev.target.closest('.sb-item');
        if (!item) return;
        sbSelected = Number(item.dataset.index);
        renderFieldList();
        renderFieldEditor();
    });
    document.getElementById('schema-search').addEventListener('input', renderFieldList);
    modal.querySelectorAll('[data-sb-filter]').forEach(b => b.addEventListener('click', () => {
        sbFilter = b.dataset.sbFilter;
        renderSchemaBuilder();
    }));

    const editor = document.getElementById('sb-editor');
    const refreshListLater = () => { clearTimeout(editor._t); editor._t = setTimeout(renderFieldList, 150); };
    editor.addEventListener('input', ev => {
        const f = schemaData[sbSelected];
        if (!f) return;
        const id = ev.target.id;
        if (id === 'sb-f-label') { updateField(sbSelected, 'label', ev.target.value); editor.querySelector('.sb-editor-title').textContent = ev.target.value || f.name; refreshListLater(); }
        else if (id === 'sb-f-help') updateField(sbSelected, 'help_text', ev.target.value);
        else if (id === 'sb-f-group') { updateField(sbSelected, 'group', ev.target.value.trim()); refreshListLater(); }
        else if (id === 'sb-f-description') updateField(sbSelected, 'description', ev.target.value);
        else if (id === 'sb-f-placeholder') updateField(sbSelected, 'placeholder', ev.target.value);
        else if (id === 'sb-f-default' && ev.target.tagName !== 'SELECT') updateField(sbSelected, 'default', ev.target.value);
        else if (ev.target.dataset.optLabel !== undefined) {
            const v = f.options[Number(ev.target.dataset.optLabel)];
            f.option_labels = f.option_labels || {};
            const label = ev.target.value.trim();
            if (label && label !== v) f.option_labels[v] = label; else delete f.option_labels[v];
            markDirty();
        }
        else if (id === 'sb-f-name') {
            const v = ev.target.value.trim();
            ev.target.classList.toggle('is-invalid', !SB_NAME_RE.test(v));
            if (SB_NAME_RE.test(v)) {
                const old = f.name;
                f.name = v;
                // keep rules that point at the renamed field working
                schemaData.forEach(o => (o.dependencies || []).forEach(r => { if (r.source_field === old) r.source_field = v; }));
                editor.querySelector('.sb-editor-name').textContent = v;
                markDirty();
                refreshListLater();
            }
        } else if (ev.target.dataset.rule !== undefined && ev.target.tagName === 'INPUT') {
            f.dependencies[Number(ev.target.dataset.rule)][ev.target.dataset.ruleKey] = ev.target.dataset.ruleList
                ? ev.target.value.split(',').map(x => x.trim()).filter(Boolean)
                : ev.target.value;
            markDirty();
        }
    });
    editor.addEventListener('change', ev => {
        const f = schemaData[sbSelected];
        if (!f) return;
        const id = ev.target.id;
        if (id === 'sb-f-type') updateFieldType(sbSelected, ev.target.value);
        else if (id === 'sb-f-default' && ev.target.tagName === 'SELECT') updateField(sbSelected, 'default', ev.target.value);
        else if (id === 'sb-f-default-bool') { f.default = ev.target.checked; markDirty(); }
        else if (id === 'sb-f-keyfmt') {
            const dflt = f.type === 'private_key' ? 'path' : 'content';
            if (ev.target.value === dflt) delete f.key_format; else f.key_format = ev.target.value;
            markDirty();
        }
        else if (id === 'sb-f-required') { f.required = ev.target.checked; markDirty(); renderFieldList(); }
        else if (id === 'sb-f-advanced') { f.advanced = ev.target.checked; markDirty(); renderSchemaBuilder(); }
        else if (id === 'sb-f-optnames') {
            f.option_names = ev.target.checked;
            if (f.option_names) f.option_labels = f.option_labels || {};
            markDirty(); renderFieldEditor();
            if (f.option_names) document.querySelector('#sb-editor [data-opt-label]')?.focus();
        }
        else if (ev.target.dataset.modeOpt !== undefined) {
            const mode = sbModeField();
            if (!mode) return;
            const list = [...editor.querySelectorAll('[data-mode-opt]')].filter(c => c.checked).map(c => c.dataset.modeOpt);
            setModes(f, mode, list);
            markDirty(); renderFieldEditor(); renderFieldList();
        }
        else if (ev.target.dataset.rule !== undefined && ev.target.tagName === 'SELECT') {
            const rule = f.dependencies[Number(ev.target.dataset.rule)];
            const key = ev.target.dataset.ruleKey;
            rule[key] = ev.target.dataset.ruleBool ? ev.target.value === 'true' : ev.target.value;
            if (key === 'operator') {
                const isList = rule.operator === 'in' || rule.operator === 'not_in';
                if (isList && !Array.isArray(rule.value)) rule.value = rule.value == null || rule.value === '' ? [] : [String(rule.value)];
                if (!isList && Array.isArray(rule.value)) rule.value = rule.value[0] ?? '';
                renderFieldEditor();
            }
            if (key === 'source_field') {
                const src = schemaData.find(o => o.name === rule.source_field);
                rule.value = src && src.type === 'checkbox' ? true : (src && src.type === 'select' && src.options?.length ? src.options[0] : '');
                renderFieldEditor();
            }
            markDirty();
            renderFieldList();
        }
    });
    editor.addEventListener('click', ev => {
        const f = schemaData[sbSelected];
        if (!f) return;
        const w = ev.target.closest('[data-width]');
        if (w) { f.field_width = w.dataset.width; markDirty(); renderFieldEditor(); return; }
        if (ev.target.closest('#sb-add-option')) return addOptionFromInput();
        if (ev.target.closest('#sb-paste-toggle')) { const p = document.getElementById('sb-paste'); p.hidden = !p.hidden; if (!p.hidden) document.getElementById('sb-paste-text').focus(); return; }
        if (ev.target.closest('#sb-paste-add')) return addOptionsFromPaste();
        const ro = ev.target.closest('[data-remove-option]');
        if (ro) {
            const removedOpt = f.options.splice(Number(ro.dataset.removeOption), 1)[0];
            if (f.option_labels) delete f.option_labels[removedOpt];
            if (String(f.default) === String(removedOpt)) delete f.default;
            markDirty(); renderFieldEditor(); return;
        }
        if (ev.target.closest('#sb-add-rule')) {
            f.dependencies = f.dependencies || [];
            f.dependencies.push({ action: 'show', source_field: '', operator: 'equals', value: true });
            markDirty(); renderFieldEditor(); renderFieldList(); return;
        }
        const rr = ev.target.closest('[data-remove-rule]');
        if (rr) {
            f.dependencies.splice(Number(rr.dataset.removeRule), 1);
            if (!f.dependencies.length) delete f.dependencies;
            markDirty(); renderFieldEditor(); renderFieldList(); return;
        }
        if (ev.target.closest('#sb-remove')) {
            if (f.isManual && f.status === 'new') schemaData.splice(sbSelected, 1);
            else f.status = 'removed';
            if (!schemaData[sbSelected]) sbSelected = schemaData.length - 1;
            markDirty(); renderSchemaBuilder(); return;
        }
        if (ev.target.closest('#sb-restore')) {
            f.status = f.isManual ? 'new' : 'existing';
            markDirty(); renderSchemaBuilder();
        }
    });
    editor.addEventListener('keydown', ev => {
        if ((ev.target.id === 'sb-new-option' || ev.target.id === 'sb-new-option-label') && ev.key === 'Enter') { ev.preventDefault(); addOptionFromInput(); }
    });

    // closing with unsaved changes asks first
    modal.addEventListener('hide.bs.modal', ev => {
        if (sbDirty && !modal.dataset.saving && !confirm('Discard unsaved schema changes?')) ev.preventDefault();
    });
}

function addOptionFromInput() {
    const f = schemaData[sbSelected];
    const input = document.getElementById('sb-new-option');
    const value = (input?.value || '').trim();
    const label = (document.getElementById('sb-new-option-label')?.value || '').trim();
    if (!f || !value) return;
    f.options = f.options || [];
    if (f.options.includes(value)) { showToast('That option already exists', 'warning'); return; }
    f.options.push(value);
    if (label && label !== value) { f.option_labels = f.option_labels || {}; f.option_labels[value] = label; }
    markDirty();
    renderFieldEditor();
    document.getElementById(f.option_names ? 'sb-new-option-label' : 'sb-new-option')?.focus();
}

function addOptionsFromPaste() {
    const f = schemaData[sbSelected];
    const items = parseOptionLines(document.getElementById('sb-paste-text')?.value);
    if (!f || !items.length) { showToast('Nothing to add', 'warning'); return; }
    f.options = f.options || [];
    f.option_labels = f.option_labels || {};
    let added = 0, named = 0;
    for (const { value, label } of items) {
        if (!f.options.includes(value)) { f.options.push(value); added += 1; }
        if (label && label !== value) { f.option_labels[value] = label; named += 1; }
    }
    if (named) f.option_names = true;
    markDirty();
    renderFieldEditor();
    showToast(`${added} option${added === 1 ? '' : 's'} added${named ? `, ${named} with display names` : ''}`, 'success');
}

// ── Save ─────────────────────────────────────────────────────────────────────

async function saveSchema() {
    hideSchemaError();
    const modalEl = document.getElementById('schemaBuilderModal');
    try {
        const activeFields = schemaData.filter(f => f.status !== 'removed');
        const names = new Set();
        for (const field of activeFields) {
            if (!field.name || !SB_NAME_RE.test(field.name)) throw new Error(`Invalid variable name: "${field.name || ''}"`);
            if (names.has(field.name)) throw new Error(`Duplicate variable name: ${field.name}`);
            names.add(field.name);
            const badOpt = field.type === 'select' ? (field.options || []).find(o => /[\t\r\n]|^[\s=|,]|[\s=|,]$/.test(String(o))) : undefined;
            if (badOpt !== undefined) throw new Error(`"${field.label || field.name}" has an option value with stray separators or tabs: ${JSON.stringify(String(badOpt).slice(0, 60))}. Remove it and add it again.`);
            if (field.type === 'select' && !(field.options || []).length) {
                throw new Error(`Dropdown "${field.label || field.name}" needs at least one option`);
            }
        }
        for (const field of activeFields) {
            for (const r of field.dependencies || []) {
                if (!r.source_field) throw new Error(`A visibility rule on "${field.label || field.name}" has no field selected`);
                if (!names.has(r.source_field)) throw new Error(`"${field.label || field.name}" depends on "${r.source_field}", which is not in the schema`);
            }
        }

        const basic = activeFields.filter(f => !f.advanced).map(cleanField);
        const advanced = activeFields.filter(f => f.advanced).map(cleanField);
        let yamlContent = `---
# UI Schema for ${PLAYBOOK_NAME}
# Managed by the Schema Builder — last updated ${new Date().toISOString()}

uploads_enabled: ${schemaUploadsEnabled ? 'true' : 'false'}
`;
        if (schemaUploadsDestinationDir) yamlContent += `uploads_destination_dir: ${yamlScalar(schemaUploadsDestinationDir)}\n`;
        if (schemaUploadsAllowedTags.length) {
            yamlContent += 'uploads_allowed_tags:\n' + schemaUploadsAllowedTags.map(t => `  - ${yamlScalar(t)}\n`).join('');
        } else if (schemaUploadsEnabled) {
            yamlContent += 'uploads_allowed_tags: []\n';
        }
        yamlContent += '\nfields:' + (basic.length ? '\n' + basic.map(fieldToYaml).join('') : ' []\n');
        yamlContent += '\nadvanced_fields:' + (advanced.length ? '\n' + advanced.map(fieldToYaml).join('') : ' []\n');

        const response = await fetch(`/api/playbooks/${encodeURIComponent(PLAYBOOK_NAME)}/ui_schema`, {
            method: 'POST', headers: { 'Content-Type': 'text/yaml' }, body: yamlContent,
        });
        if (!response.ok) throw new Error((await response.json()).detail || 'Failed to save schema');

        sbDirty = false;
        modalEl.dataset.saving = '1';
        bootstrap.Modal.getInstance(modalEl).hide();
        delete modalEl.dataset.saving;
        showToast('Schema saved — reloading the form', 'success');
        setTimeout(() => location.reload(), 800);
    } catch (error) {
        showSchemaError(error.message);
    }
}

/** Fields for output: drop builder-only properties and empty values; keep everything else. */
function cleanField(field) {
    const out = {};
    for (const [k, v] of Object.entries(field)) {
        if (SB_TRANSIENT.has(k)) continue;
        if (v === undefined || v === null || v === '') continue;
        if (Array.isArray(v) && !v.length) continue;
        out[k] = v;
    }
    if (out.type === 'checkbox') {
        if (out.default === true || out.default === 'true') out.default = true; else delete out.default;
        delete out.required;
    } else if (typeof out.default === 'string' && !out.default.trim()) {
        delete out.default;
    }
    if (out.required !== true) delete out.required;
    if (out.field_width === 'medium') delete out.field_width;       // medium is the default
    if (out.type !== 'select') delete out.options;
    else if (field.option_names && out.options) {
        const labels = field.option_labels || {};
        out.options = out.options.map(v => (labels[v] ? { value: v, label: labels[v] } : { value: v }));
    }
    return out;
}

/** YAML scalar: JSON strings/numbers/booleans are valid YAML and round-trip exactly. */
function yamlScalar(v) {
    if (typeof v === 'boolean' || typeof v === 'number') return String(v);
    return JSON.stringify(String(v));
}

function yamlBlock(key, value, indent) {
    const pad = ' '.repeat(indent);
    if (typeof value === 'string' && value.includes('\n')) {
        return `${pad}${key}: |\n` + value.split('\n').map(l => `${pad}  ${l}`).join('\n') + '\n';
    }
    if (Array.isArray(value)) {
        if (value.every(x => x === null || typeof x !== 'object')) {
            return `${pad}${key}:\n` + value.map(x => `${pad}  - ${yamlScalar(x)}\n`).join('');
        }
        // list of mappings (e.g. dependencies)
        return `${pad}${key}:\n` + value.map(item => {
            const entries = Object.entries(item || {});
            if (!entries.length) return `${pad}  - {}\n`;
            return entries.map(([k, v], i) => `${pad}  ${i === 0 ? '- ' : '  '}${k}: ${typeof v === 'object' && v !== null ? JSON.stringify(v) : yamlScalar(v)}\n`).join('');
        }).join('');
    }
    if (value !== null && typeof value === 'object') return `${pad}${key}: ${JSON.stringify(value)}\n`;
    return `${pad}${key}: ${yamlScalar(value)}\n`;
}

function fieldToYaml(field) {
    const keys = [...SB_ORDER.filter(k => k in field), ...Object.keys(field).filter(k => !SB_ORDER.includes(k))];
    return keys.map((k, i) => {
        if (i === 0) return `  - ${k}: ${k === 'name' ? field.name : yamlScalar(field[k])}\n`;
        if (k === 'type') return `    type: ${field.type}\n`;
        return yamlBlock(k, field[k], 4);
    }).join('');
}

// ── Utilities ────────────────────────────────────────────────────────────────

function setSchemaStats(text) {
    const el = document.getElementById('schema-stats');
    if (el) el.textContent = text;
}

function showSchemaError(msg) {
    const el = document.getElementById('schema-builder-error');
    if (!el) return;
    el.textContent = msg;
    el.classList.remove('d-none');
}

function hideSchemaError() {
    document.getElementById('schema-builder-error')?.classList.add('d-none');
}

function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = text == null ? '' : String(text);
    return div.innerHTML.replace(/"/g, '&quot;');
}

function capitalize(str) {
    return str ? str.charAt(0).toUpperCase() + str.slice(1) : '';
}

document.addEventListener('DOMContentLoaded', bindSchemaBuilder);
