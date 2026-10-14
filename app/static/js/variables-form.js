/**
 * Playbook page → Variables form
 *
 * Works on the markup from templates/components/playbook/_variable_field.html:
 *   - show/hide rules from the Schema Builder (data-deps); hidden fields are
 *     disabled so their values are not sent to the run
 *   - "changed" tracking against the defaults, with per-field and full reset
 *   - filter box, required/missing/changed counters
 *   - required-field validation before a run (VarsForm.validate())
 *   - reveal toggle for password fields, quiet source badges (vars / global)
 *
 * VarsForm.init() is called once the merged defaults have been applied
 * (loadMergedVariables in playbook.js); before that the form still works.
 */
(function () {
    'use strict';

    const fields = new Map();          // name -> { el, input, type, required, deps, baseline }
    let initialised = false;

    const $ = id => document.getElementById(id);

    function readValue(f) {
        if (!f.input) return '';
        return f.input.type === 'checkbox' ? f.input.checked : f.input.value;
    }

    function writeValue(f, value) {
        if (!f.input) return;
        if (f.input.type === 'checkbox') f.input.checked = value === true || value === 'true';
        else f.input.value = value == null ? '' : value;
        f.input.dispatchEvent(new Event('change', { bubbles: true }));
    }

    function isEmpty(f) {
        const v = readValue(f);
        return v === '' || v == null || (typeof v === 'string' && !v.trim());
    }

    // ── Dependencies ──────────────────────────────────────────────────────
    function sourceValue(name) {
        const src = fields.get(name);
        if (src) return readValue(src);
        const input = document.querySelector(`#playbook-form [name="${CSS.escape(name)}"]`);
        if (!input) return undefined;
        return input.type === 'checkbox' ? input.checked : input.value;
    }

    function matches(rule) {
        const actual = sourceValue(rule.source_field);
        let expected = rule.value;
        if (rule.operator === 'in' || rule.operator === 'not_in') {
            const list = (Array.isArray(expected) ? expected : [expected]).map(v => String(v));
            const hit = list.includes(String(actual ?? ''));
            return rule.operator === 'in' ? hit : !hit;
        }
        let equal;
        if (typeof actual === 'boolean') {
            equal = actual === (expected === true || String(expected).toLowerCase() === 'true');
        } else {
            equal = String(actual ?? '') === String(expected ?? '');
        }
        return rule.operator === 'not_equals' ? !equal : equal;
    }

    function isShown(f) {
        if (!f.deps.length) return true;
        const shows = f.deps.filter(r => r.action === 'show');
        const hides = f.deps.filter(r => r.action === 'hide');
        if (shows.length && !shows.every(matches)) return false;
        if (hides.some(matches)) return false;
        return true;
    }

    function applyDependencies() {
        for (const f of fields.values()) {
            const shown = isShown(f);
            f.el.classList.toggle('vf-dep-hidden', !shown);
            // disabled inputs are skipped by getFormVariables(), so hidden values are not sent
            f.el.querySelectorAll('input, select, textarea').forEach(n => { n.disabled = !shown; });
            if (!shown) f.el.classList.remove('vf-invalid');
        }
        updateGroups();
        updateStats();
    }

    /** Hide a group (and its heading) when none of its fields are visible. */
    function updateGroups() {
        document.querySelectorAll('#variables-section .vf-group').forEach(g => {
            g.hidden = !g.querySelector('.vf-field:not(.vf-dep-hidden):not(.vf-filtered)');
        });
        // collapsible sections: hide when empty, show "N missing" / "N required"
        document.querySelectorAll('#variables-section details[data-section]').forEach(sec => {
            const visible = [...sec.querySelectorAll('.vf-field:not(.vf-dep-hidden)')];
            sec.hidden = !sec.querySelector('.vf-field:not(.vf-dep-hidden):not(.vf-filtered)');
            let required = 0, missing = 0;
            for (const el of visible) {
                const f = fields.get(el.dataset.varName);
                if (!f || !f.required) continue;
                required += 1;
                if (isEmpty(f)) missing += 1;
            }
            const status = sec.querySelector('[data-role="status"]');
            if (!status) return;
            status.hidden = !required;
            status.classList.toggle('is-missing', missing > 0);
            status.innerHTML = missing
                ? `<i class="bi bi-exclamation-circle"></i>${missing} missing`
                : `${required} required`;
            const count = sec.querySelector('.vf-section-count');
            if (count) count.textContent = visible.length;
        });
    }

    /**
     * Secrets are never displayed: password inputs are native; multi-line
     * secrets (private keys) use CSS text-security, with a fallback that hides
     * the text entirely. Copying or dragging a secret out is blocked.
     */
    function initSecrets() {
        const supported = window.CSS && (CSS.supports('-webkit-text-security', 'disc') || CSS.supports('text-security', 'disc'));
        document.querySelectorAll('textarea.vf-masked').forEach(ta => {
            if (!supported) {
                ta.classList.add('vf-masked-fallback');
                const count = document.createElement('div');
                count.className = 'vf-masked-count';
                const update = () => { count.textContent = ta.value ? `${ta.value.length} characters entered (hidden)` : ''; };
                ta.addEventListener('input', update);
                ta.insertAdjacentElement('afterend', count);
                update();
            }
        });
        document.querySelectorAll('textarea.vf-masked, #variables-section input[type=password], #ssh-creds input[type=password]').forEach(el => {
            ['copy', 'cut', 'dragstart'].forEach(evt => el.addEventListener(evt, e => e.preventDefault()));
        });
    }

    /** Operation-mode bar: segmented buttons drive the (hidden) mode select. */
    function initModeBar() {
        const bar = $('pb-mode-bar');
        if (!bar) return;
        const select = bar.querySelector('select');
        if (!select) return;
        const buttons = [...bar.querySelectorAll('.pb-mode-btn')];
        const sync = () => buttons.forEach(b => {
            const on = b.dataset.mode === select.value;
            b.classList.toggle('active', on);
            b.setAttribute('aria-checked', String(on));
            b.tabIndex = on || (!select.value && b === buttons[0]) ? 0 : -1;
        });
        buttons.forEach((b, i) => {
            b.addEventListener('click', () => {
                select.value = b.dataset.mode;
                select.dispatchEvent(new Event('change', { bubbles: true }));
            });
            b.addEventListener('keydown', ev => {      // arrow keys move within the radio group
                const step = ev.key === 'ArrowRight' || ev.key === 'ArrowDown' ? 1 : ev.key === 'ArrowLeft' || ev.key === 'ArrowUp' ? -1 : 0;
                if (!step) return;
                ev.preventDefault();
                const next = buttons[(i + step + buttons.length) % buttons.length];
                next.focus();
                next.click();
            });
        });
        select.addEventListener('change', sync);
        bar.addEventListener('vf-sync', sync);
        bar.classList.toggle('many', buttons.length > 6);   // long lists keep the plain select
        const fieldEl = select.closest('.vf-field');
        if (fieldEl) {                                       // mirror validation state onto the bar
            new MutationObserver(() => bar.classList.toggle('is-invalid', fieldEl.classList.contains('vf-invalid')))
                .observe(fieldEl, { attributes: true, attributeFilter: ['class'] });
        }
        sync();
    }

    function initTooltips() {
        if (!window.bootstrap || !bootstrap.Tooltip) return;
        document.querySelectorAll('#variables-section [data-bs-toggle="tooltip"]').forEach(el => {
            bootstrap.Tooltip.getOrCreateInstance(el, {
                customClass: 'vf-tooltip', container: 'body', trigger: 'hover focus', placement: 'top',
            });
        });
    }

    // ── Changed tracking ──────────────────────────────────────────────────
    function isModified(f) {
        if (f.type === 'vault' || f.type === 'file') return false;
        return String(readValue(f)) !== String(f.baseline);
    }

    function refreshField(f) {
        const modified = isModified(f);
        f.el.classList.toggle('vf-modified', modified);
        const reset = f.el.querySelector('.vf-reset');
        if (reset) reset.hidden = !modified;
        if (f.el.classList.contains('vf-invalid') && !isEmpty(f)) f.el.classList.remove('vf-invalid');
    }

    function updateStats() {
        let required = 0, missing = 0, modified = 0;
        for (const f of fields.values()) {
            if (f.el.classList.contains('vf-dep-hidden')) continue;
            if (f.required) {
                required += 1;
                if (isEmpty(f)) missing += 1;
            }
            if (isModified(f)) modified += 1;
        }
        const set = (id, n, hideWhenZero) => {
            const el = $(id);
            if (!el) return;
            el.querySelector('span').textContent = n;
            if (hideWhenZero) el.hidden = n === 0;
        };
        set('vf-stat-required', required, true);
        set('vf-stat-missing', missing, true);
        set('vf-stat-modified', modified, true);
        const req = $('vf-stat-required');
        if (req) req.hidden = required === 0;
        updateGroups();
    }

    // ── Filter ────────────────────────────────────────────────────────────
    function applyFilter() {
        const q = ($('vf-filter')?.value || '').trim().toLowerCase();
        let visible = 0;
        const hitSections = new Set();
        for (const f of fields.values()) {
            const hit = !q || (f.el.dataset.search || '').includes(q);
            f.el.classList.toggle('vf-filtered', !hit);
            if (hit && !f.el.classList.contains('vf-dep-hidden')) {
                visible += 1;
                const sec = f.el.closest('details[data-section], details.vf-advanced');
                if (q && sec) hitSections.add(sec);
            }
        }
        updateGroups();
        hitSections.forEach(sec => { sec.open = true; });   // reveal matches in collapsed sections
        const none = $('vf-no-match');
        if (none) none.hidden = visible > 0 || !q;
    }

    // ── Validation ────────────────────────────────────────────────────────
    function validate() {
        let first = null;
        for (const f of fields.values()) {
            const active = !f.el.classList.contains('vf-dep-hidden');
            const bad = active && f.required && isEmpty(f);
            f.el.classList.toggle('vf-invalid', bad);
            if (bad && !first) first = f;
        }
        updateStats();
        if (!first) return true;
        const section = $('variables-section');
        if (section && section.classList.contains('collapsed') && typeof toggleSection === 'function') {
            toggleSection('variables-section');
        }
        const adv = first.el.closest('details');
        if (adv) adv.open = true;
        if ($('vf-filter') && $('vf-filter').value) { $('vf-filter').value = ''; applyFilter(); }
        first.el.scrollIntoView({ behavior: 'smooth', block: 'center' });
        const modeBar = first.el.closest('#pb-mode-bar');
        if (modeBar) {
            modeBar.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
            setTimeout(() => modeBar.querySelector('.pb-mode-btn')?.focus(), 200);
            return false;
        }
        const focusable = first.el.querySelector('input:not([type=hidden]), select, textarea');
        if (focusable) setTimeout(() => focusable.focus({ preventScroll: true }), 300);
        return false;
    }

    // ── Source badges ─────────────────────────────────────────────────────
    function setSource(name, source) {
        const f = fields.get(name);
        const el = f ? f.el.querySelector('.var-source-badge') : null;
        if (!el || !source) return;
        // the usual source (this playbook's vars) gets no badge; global defaults are worth flagging
        if (String(source).startsWith('global:')) {
            const scope = String(source).slice(7);
            el.innerHTML = '<span class="vf-source vf-source-global"></span>';
            el.firstChild.textContent = 'global';
            el.firstChild.title = `Default from global variables${scope ? ` (${scope})` : ''}`;
        }
    }

    // ── Setup ─────────────────────────────────────────────────────────────
    function collect() {
        fields.clear();
        document.querySelectorAll('#variables-section .vf-field').forEach(el => {
            const name = el.dataset.varName;
            let deps = [];
            try { deps = JSON.parse(el.dataset.deps || '[]'); } catch (e) { deps = []; }
            fields.set(name, {
                el,
                name,
                input: el.querySelector(`[name="${CSS.escape(name)}"]`),
                type: el.dataset.type,
                required: el.dataset.required === 'true',
                deps: Array.isArray(deps) ? deps : [],
                baseline: '',
            });
        });
    }

    function captureBaseline() {
        for (const f of fields.values()) {
            f.baseline = readValue(f);
            refreshField(f);
        }
        $('pb-mode-bar')?.dispatchEvent(new Event('vf-sync'));
        updateStats();
    }

    function bind() {
        const form = $('variables-section');
        if (!form) return;
        const onChange = ev => {
            const fieldEl = ev.target.closest('.vf-field');
            if (fieldEl) {
                const f = fields.get(fieldEl.dataset.varName);
                if (f) refreshField(f);
            }
            applyDependencies();
        };
        form.addEventListener('input', onChange);
        form.addEventListener('change', onChange);
        form.addEventListener('click', ev => {
            const reset = ev.target.closest('.vf-reset');
            if (reset) {
                const f = fields.get(reset.closest('.vf-field').dataset.varName);
                if (f) { writeValue(f, f.baseline); refreshField(f); applyDependencies(); }
            }
        });
        $('vf-filter')?.addEventListener('input', applyFilter);
        // dependencies may reference controls outside this section (e.g. check mode)
        document.getElementById('playbook-form')?.addEventListener('change', applyDependencies);
    }

    function resetAll() {
        for (const f of fields.values()) {
            if (f.type === 'vault' || f.type === 'file') continue;
            writeValue(f, f.baseline);
            f.el.classList.remove('vf-invalid');
            refreshField(f);
        }
        applyDependencies();
    }

    function init() {
        if (!initialised) {
            collect();
            bind();
            initialised = true;
        }
        captureBaseline();
        applyDependencies();
        applyFilter();
    }

    document.addEventListener('DOMContentLoaded', () => {
        // usable immediately; init() runs again after the merged defaults load
        collect();
        bind();
        initTooltips();
        initSecrets();
        initModeBar();
        initialised = true;
        captureBaseline();
        applyDependencies();
    });

    window.VarsForm = { init, validate, resetAll, setSource, applyDependencies };
})();
