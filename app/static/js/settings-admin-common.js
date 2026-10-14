/**
 * Shared helpers for the administrative Settings tabs
 * (Python Packages, Roles & Collections, Credentials & Files).
 */
(function () {
    'use strict';

    function esc(s) {
        return s == null ? '' : String(s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }

    /** fetch() wrapper: JSON in/out, throws Error(detail) on HTTP errors. */
    async function api(url, { method = 'GET', body, form } = {}) {
        const opts = { method, headers: {} };
        if (form) {
            opts.body = form;
        } else if (body !== undefined) {
            opts.headers['Content-Type'] = 'application/json';
            opts.body = JSON.stringify(body);
        }
        const resp = await fetch(url, opts);
        let data = null;
        const ct = resp.headers.get('content-type') || '';
        if (ct.includes('application/json')) data = await resp.json().catch(() => null);
        if (!resp.ok) {
            let detail = data && data.detail;
            if (Array.isArray(detail)) detail = detail.map(d => `${(d.loc || []).slice(-1)[0]}: ${d.msg}`).join('; ');
            if (resp.status === 401) detail = 'Your session expired — sign in again';
            if (resp.status === 403 && !detail) detail = 'Administrator privileges required';
            const err = new Error(detail || `Request failed (HTTP ${resp.status})`);
            err.status = resp.status;
            throw err;
        }
        return data;
    }

    function fmtBytes(n) {
        if (n == null) return '—';
        if (n < 1024) return `${n} B`;
        if (n < 1048576) return `${(n / 1024).toFixed(1)} KB`;
        return `${(n / 1048576).toFixed(1)} MB`;
    }

    function fmtDate(iso) {
        if (!iso) return '—';
        const d = new Date(iso);
        return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
    }

    function setBusy(btn, busy, label) {
        if (!btn) return;
        if (busy) {
            btn.dataset.label = btn.innerHTML;
            btn.disabled = true;
            btn.innerHTML = `<span class="spinner-border spinner-border-sm me-1" aria-hidden="true"></span>${esc(label || 'Working…')}`;
        } else {
            btn.disabled = false;
            if (btn.dataset.label) btn.innerHTML = btn.dataset.label;
        }
    }

    /**
     * Confirmation dialog. Resolves true/false.
     * opts: { title, html, confirmText, danger, requireText }
     * requireText: the user must type this exact value to enable the confirm button.
     */
    function confirmDialog(opts) {
        const modalEl = document.getElementById('adminConfirmModal');
        const titleEl = modalEl.querySelector('[data-role="title"]');
        const bodyEl = modalEl.querySelector('[data-role="body"]');
        const inputWrap = modalEl.querySelector('[data-role="input-wrap"]');
        const input = modalEl.querySelector('[data-role="input"]');
        const inputLabel = modalEl.querySelector('[data-role="input-label"]');
        const okBtn = modalEl.querySelector('[data-role="ok"]');

        titleEl.textContent = opts.title || 'Please confirm';
        bodyEl.innerHTML = opts.html || '';
        okBtn.textContent = opts.confirmText || 'Confirm';
        okBtn.className = 'btn ' + (opts.danger ? 'btn-danger' : 'btn-primary');
        input.value = '';
        if (opts.requireText) {
            inputWrap.hidden = false;
            inputLabel.innerHTML = `Type <code>${esc(opts.requireText)}</code> to confirm`;
            okBtn.disabled = true;
            input.oninput = () => { okBtn.disabled = input.value !== opts.requireText; };
        } else {
            inputWrap.hidden = true;
            okBtn.disabled = false;
            input.oninput = null;
        }

        const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
        return new Promise(resolve => {
            let result = false;
            okBtn.onclick = () => { result = true; modal.hide(); };
            modalEl.addEventListener('hidden.bs.modal', () => resolve(result), { once: true });
            modal.show();
            if (opts.requireText) setTimeout(() => input.focus(), 300);
        });
    }

    /**
     * Single-value prompt. Resolves the entered/selected value, or null when dismissed.
     * opts: { title, html, label, value, pattern (RegExp), patternMessage, options: [{value,label}], confirmText }
     */
    function promptDialog(opts) {
        const modalEl = document.getElementById('adminPromptModal');
        const q = sel => modalEl.querySelector(sel);
        q('[data-role="title"]').textContent = opts.title || 'Enter a value';
        q('[data-role="body"]').innerHTML = opts.html || '';
        q('[data-role="label"]').textContent = opts.label || '';
        const input = q('[data-role="input"]');
        const select = q('[data-role="select"]');
        const feedback = q('[data-role="feedback"]');
        const okBtn = q('[data-role="ok"]');
        okBtn.textContent = opts.confirmText || 'OK';
        input.classList.remove('is-invalid');
        const useSelect = Array.isArray(opts.options);
        input.hidden = useSelect;
        select.hidden = !useSelect;
        if (useSelect) {
            select.innerHTML = opts.options.map(o => `<option value="${esc(o.value)}">${esc(o.label)}</option>`).join('');
            select.value = opts.value || opts.options[0].value;
        } else {
            input.value = opts.value || '';
        }
        const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
        return new Promise(resolve => {
            let result = null;
            const submit = () => {
                const v = useSelect ? select.value : input.value.trim();
                if (!useSelect && opts.pattern && !opts.pattern.test(v)) {
                    feedback.textContent = opts.patternMessage || 'Invalid value';
                    input.classList.add('is-invalid');
                    return;
                }
                result = v;
                modal.hide();
            };
            okBtn.onclick = submit;
            input.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); submit(); } };
            modalEl.addEventListener('hidden.bs.modal', () => resolve(result), { once: true });
            modal.show();
            setTimeout(() => (useSelect ? select : input).focus(), 300);
        });
    }

    /**
     * Live log widget for a background job (pip / ansible-galaxy).
     * new JobLog({ logEl, statusEl, cancelBtn, onEnd })
     */
    class JobLog {
        constructor({ kind, logEl, statusEl, cancelBtn, onEnd }) {
            this.kind = kind;
            this.logEl = logEl;
            this.statusEl = statusEl;
            this.cancelBtn = cancelBtn;
            this.onEnd = onEnd;
            this.es = null;
            this.job = null;
            this.following = true;
            logEl.addEventListener('scroll', () => {
                this.following = logEl.scrollHeight - logEl.scrollTop - logEl.clientHeight < 24;
            }, { passive: true });
            if (cancelBtn) cancelBtn.addEventListener('click', () => this.cancel());
        }

        /** Follow a job. The floating log opens for running jobs or when reveal is set. */
        attach(job, { reveal = false } = {}) {
            if (this.es) this.es.close();
            this.job = job;
            if (window.OpLog && (reveal || job.status === 'running' || job.status === 'queued')) window.OpLog.show(this.kind);
            this.logEl.textContent = '';
            this.following = true;
            this.setStatus(job.status, `${job.action} ${job.target}`);
            const es = new EventSource(`/api/admin/jobs/${encodeURIComponent(job.id)}/stream`);
            this.es = es;
            es.addEventListener('hello', ev => {
                const j = JSON.parse(ev.data);
                this.setStatus(j.status, `${j.action} ${j.target}`, j.duration);
            });
            es.addEventListener('chunk', ev => {
                // output means the command is executing, even if the hello said "queued"
                if (this.job && this.job.status === 'queued') {
                    this.job = { ...this.job, status: 'running' };
                    this.setStatus('running', `${this.job.action} ${this.job.target}`);
                }
                this.append(JSON.parse(ev.data));
            });
            es.addEventListener('end', ev => {
                es.close();
                this.es = null;
                const final = JSON.parse(ev.data);
                this.job = final;
                this.setStatus(final.status, `${final.action} ${final.target}`, final.duration);
                if (this.onEnd) this.onEnd(final);
            });
            es.onerror = () => {
                if (es.readyState === EventSource.CLOSED) {
                    this.setStatus('failed', 'Lost connection to the job stream');
                }
            };
        }

        append(items) {
            const frag = document.createDocumentFragment();
            for (const [stream, text] of items) {
                const span = document.createElement('span');
                if (stream === 's') span.className = 'jl-sys';
                else if (/^(ERROR|error:|\[ERROR\])/m.test(text)) span.className = 'jl-err';
                else if (/^(WARNING|\[WARNING\])/m.test(text)) span.className = 'jl-warn';
                else if (/^Successfully (installed|uninstalled)|was installed successfully|- .* was removed/.test(text)) span.className = 'jl-ok';
                span.textContent = text;
                frag.appendChild(span);
            }
            this.logEl.appendChild(frag);
            if (this.following) this.logEl.scrollTop = this.logEl.scrollHeight;
        }

        setStatus(status, label, duration) {
            const labels = { queued: 'Queued', running: 'Running', success: 'Succeeded', failed: 'Failed',
                             cancelled: 'Cancelled', timeout: 'Timed out' };
            const dotStatus = { timeout: 'terminated' }[status] || status;
            if (this.statusEl) {
                this.statusEl.innerHTML = `<span class="xc-dot" data-status="${esc(dotStatus)}"></span>` +
                    `<strong>${esc(labels[status] || status)}</strong>` +
                    `<span class="text-muted">${esc(label || '')}${duration != null ? ' · ' + esc(duration) + 's' : ''}</span>`;
            }
            if (this.cancelBtn) this.cancelBtn.hidden = !(status === 'running' || status === 'queued');
            if (window.OpLog) window.OpLog.setStatus(this.kind, status, label);
        }

        async cancel() {
            if (!this.job) return;
            const ok = await confirmDialog({
                title: 'Cancel operation?',
                html: `<p class="mb-0">Stop <code>${esc(this.job.action)} ${esc(this.job.target)}</code>? ` +
                      'A partially completed installation may need to be repeated.</p>',
                confirmText: 'Cancel operation', danger: true,
            });
            if (!ok) return;
            try { await api(`/api/admin/jobs/${encodeURIComponent(this.job.id)}/cancel`, { method: 'POST' }); }
            catch (e) { showToast(e.message, 'error'); }
        }
    }

    function renderJobHistory(listEl, jobs, onSelect) {
        if (!jobs.length) {
            listEl.innerHTML = '<div class="list-group-item text-muted">No operations yet</div>';
            return;
        }
        listEl.innerHTML = jobs.map(j => `
            <div class="list-group-item d-flex align-items-center gap-2" data-job="${esc(j.id)}" role="button" tabindex="0">
              <span class="xc-dot" data-status="${esc({ timeout: 'terminated' }[j.status] || j.status)}"></span>
              <span class="text-truncate flex-grow-1"><strong>${esc(j.action)}</strong> ${esc(j.target)}</span>
              <span class="text-muted text-nowrap">${esc(fmtDate(j.created_at))}</span>
            </div>`).join('');
        listEl.querySelectorAll('[data-job]').forEach(item => {
            const job = jobs.find(j => j.id === item.dataset.job);
            item.addEventListener('click', () => onSelect(job));
            item.addEventListener('keydown', e => { if (e.key === 'Enter') onSelect(job); });
        });
    }

    window.AdminUI = { esc, api, fmtBytes, fmtDate, setBusy, confirmDialog, promptDialog, JobLog, renderJobHistory };
})();
