/**
 * Floating Execution Console
 * ----------------------------------------------------------------------------
 * A draggable / resizable terminal window that follows playbook output live
 * over Server-Sent Events (GET /api/execute/stream/{id}).
 *
 *   ExecConsole.open(executionId, meta?, { onFinish(final), onRerun() })
 *
 * - Several executions can be open at once (one tab each); output never mixes
 *   because every session has its own EventSource and output element.
 * - Closing or minimising the window never cancels a run; running executions
 *   stay in the task bubble (task-dock.js) and are re-attached after a page refresh.
 * - Auto-scroll follows new output until the user scrolls up; a
 *   "Jump to latest" button then appears and following resumes at the bottom.
 * - Output is rendered once per animation frame and the DOM is capped at
 *   MAX_DOM_LINES per session, so large or bursty logs stay responsive.
 */
(function () {
    'use strict';

    const MAX_DOM_LINES = 5000;
    const TRIM_BATCH = 500;
    const MAX_TEXT_CHARS = 5 * 1024 * 1024;
    const MAX_SESSIONS = 6;
    const BOTTOM_THRESHOLD = 32;      // px from the bottom that still counts as "at bottom"
    const USER_INTENT_MS = 600;       // scroll events this soon after user input are user scrolls
    const STORE_KEY = 'xc.sessions.v1';
    const GEOMETRY_KEY = 'xc.geometry.v1';
    const FINAL_STATUSES = new Set(['success', 'failed', 'cancelled', 'terminated']);
    const STATUS_LABELS = {
        running: 'Running', success: 'Successful', failed: 'Failed', cancelled: 'Cancelled',
        terminated: 'Terminated', pending_approval: 'Awaiting approval', connecting: 'Connecting',
    };

    const sessions = new Map();     // id -> session
    let activeId = null;
    let win = null;                 // DOM refs
    let state = 'closed';           // closed | normal | minimized | maximized
    let geometry = null;
    let tickTimer = null;

    // ── Utilities ──────────────────────────────────────────────────────────
    const storage = {
        get(store, key, fallback) {
            try { const v = store.getItem(key); return v ? JSON.parse(v) : fallback; } catch (e) { return fallback; }
        },
        set(store, key, value) { try { store.setItem(key, JSON.stringify(value)); } catch (e) { /* ignore */ } },
    };

    function cssPx(name, fallback) {
        const v = parseFloat(getComputedStyle(document.documentElement).getPropertyValue(name));
        return Number.isFinite(v) ? v : fallback;
    }

    function el(tag, cls, text) {
        const node = document.createElement(tag);
        if (cls) node.className = cls;
        if (text != null) node.textContent = text;
        return node;
    }

    function fmtDuration(seconds) {
        if (seconds == null || !Number.isFinite(seconds)) return '—';
        seconds = Math.max(0, Math.round(seconds));
        const h = Math.floor(seconds / 3600), m = Math.floor((seconds % 3600) / 60), s = seconds % 60;
        const pad = n => String(n).padStart(2, '0');
        return h ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
    }

    function fmtTime(iso) {
        if (!iso) return '—';
        const d = new Date(iso);
        return Number.isNaN(d.getTime()) ? iso : d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
    }

    function toast(msg, type, context) {
        if (typeof window.showToast === 'function') window.showToast(msg, type || 'info', context ? { context } : undefined);
    }

    function displayStatus(meta) {
        if (!meta) return 'connecting';
        const reason = meta.termination_reason;
        if (meta.status === 'failed' && (reason === 'timeout' || reason === 'server_restart')) return 'terminated';
        return meta.status || 'connecting';
    }

    function targetLabel(meta) {
        if (!meta) return '';
        if (meta.hosts && meta.hosts.length) return meta.hosts.join(', ');
        if (meta.group) return meta.group;
        return 'all hosts';
    }

    // ── Line classification ────────────────────────────────────────────────
    function classify(line, session) {
        if (/^PLAY RECAP\b/.test(line)) { session.inRecap = true; return 'xc-l-recaphead'; }
        if (/^PLAY \[/.test(line)) { session.inRecap = false; return 'xc-l-play'; }
        if (/^(TASK|RUNNING HANDLER) \[/.test(line)) {
            session.progress.tasks += 1;
            const m = line.match(/^(?:TASK|RUNNING HANDLER) \[(.*)\]/);
            session.progress.current = m ? m[1] : '';
            return 'xc-l-task';
        }
        if (session.inRecap && /^\S+\s+:\s+ok=\d+/.test(line)) {
            return /(failed|unreachable)=[1-9]/.test(line) ? 'xc-l-recap has-failures' : 'xc-l-recap';
        }
        if (/^(fatal|failed):|FAILED!|^ERROR!|^\[ERROR\]|UNREACHABLE!/.test(line)) { session.progress.failed += 1; return 'xc-l-fatal'; }
        if (/^\[(WARNING|DEPRECATION WARNING)\]/.test(line)) return 'xc-l-warn';
        if (/^changed:/.test(line)) { session.progress.changed += 1; return 'xc-l-changed'; }
        if (/^ok:/.test(line)) { session.progress.ok += 1; return 'xc-l-ok'; }
        if (/^skipping:/.test(line)) return 'xc-l-skip';
        if (/^(included:|\.\.\.ignoring)/.test(line)) return 'xc-l-muted';
        return '';
    }

    // ── Window construction ────────────────────────────────────────────────
    function ensureDom() {
        if (win) return;
        const root = el('div', 'xc-window');
        root.setAttribute('role', 'dialog');
        root.setAttribute('aria-label', 'Playbook execution console');
        root.hidden = true;
        root.innerHTML = `
          <div class="xc-titlebar">
            <i class="bi bi-terminal xc-title-icon" aria-hidden="true"></i>
            <span class="xc-dot" data-role="dot"></span>
            <div class="xc-title">
              <span class="xc-title-main" data-role="title">Execution console</span>
              <span class="xc-title-sub" data-role="subtitle"></span>
            </div>
            <div class="xc-controls">
              <button type="button" class="xc-btn xc-btn-danger" data-act="cancel" hidden title="Cancel this execution">
                <i class="bi bi-stop-circle"></i><span class="xc-btn-label">Cancel</span></button>
              <button type="button" class="xc-btn" data-act="rerun" hidden title="Run again with the same inputs">
                <i class="bi bi-arrow-repeat"></i><span class="xc-btn-label">Rerun</span></button>
              <button type="button" class="xc-btn" data-act="wrap" title="Toggle line wrapping" aria-pressed="false"><i class="bi bi-text-wrap"></i></button>
              <button type="button" class="xc-btn" data-act="copy" title="Copy log"><i class="bi bi-clipboard"></i></button>
              <button type="button" class="xc-btn" data-act="download" title="Download full log"><i class="bi bi-download"></i></button>
              <span class="xc-sep" aria-hidden="true"></span>
              <button type="button" class="xc-btn" data-act="minimize" title="Minimize"><i class="bi bi-dash-lg"></i></button>
              <button type="button" class="xc-btn" data-act="maximize" title="Maximize"><i class="bi bi-arrows-angle-expand"></i></button>
              <button type="button" class="xc-btn" data-act="close" title="Close (the run keeps going)"><i class="bi bi-x-lg"></i></button>
            </div>
          </div>
          <div class="xc-tabs" data-role="tabs" role="tablist"></div>
          <div class="xc-meta" data-role="meta"></div>
          <div class="xc-body" data-role="body">
            <button type="button" class="xc-jump" data-act="jump" hidden><i class="bi bi-arrow-down"></i><span data-role="jumplabel">Jump to latest</span></button>
          </div>
          <div class="xc-resize" data-role="resize" title="Resize"></div>`;
        document.body.appendChild(root);

        const q = sel => root.querySelector(sel);
        win = {
            root,
            titlebar: q('.xc-titlebar'),
            dot: q('[data-role="dot"]'),
            title: q('[data-role="title"]'),
            subtitle: q('[data-role="subtitle"]'),
            tabs: q('[data-role="tabs"]'),
            meta: q('[data-role="meta"]'),
            body: q('[data-role="body"]'),
            jump: q('[data-act="jump"]'),
            jumpLabel: q('[data-role="jumplabel"]'),
            resize: q('[data-role="resize"]'),
            btn: name => q(`[data-act="${name}"]`),
        };

        root.addEventListener('click', onWindowClick);
        // scrollbar drags end anywhere on the page
        window.addEventListener('pointerup', () => { for (const s of sessions.values()) s.pointerDown = false; });
        setupDrag();
        setupResize();
        window.addEventListener('resize', () => { if (state === 'normal') applyGeometry(); else if (state === 'maximized') applyMaximized(); });


        geometry = storage.get(localStorage, GEOMETRY_KEY, null);
    }

    function onWindowClick(e) {
        const btn = e.target.closest('[data-act]');
        if (!btn) return;
        const act = btn.dataset.act;
        const s = sessions.get(activeId);
        if (act === 'minimize') return minimize();
        if (act === 'maximize') return toggleMaximize();
        if (act === 'close') return closeWindow();
        if (act === 'jump' && s) return jumpToLatest(s);
        if (act === 'copy' && s) return copyLog(s);
        if (act === 'download' && s) return downloadLog(s);
        if (act === 'cancel' && s) return requestCancel(s, btn);
        if (act === 'rerun' && s && s.options.onRerun) return s.options.onRerun();
        if (act === 'wrap' && s) {
            s.wrap = !s.wrap;
            s.output.classList.toggle('xc-wrap', s.wrap);
            btn.setAttribute('aria-pressed', String(s.wrap));
            if (s.following) scrollToBottom(s);
        }
    }

    // ── Geometry: drag, resize, maximize ───────────────────────────────────
    function bounds() {
        const top = cssPx('--navbar-height', 52) + 8;
        const bottom = window.innerHeight - cssPx('--footer-height', 0) - 8;
        return { top, bottom, left: 8, right: window.innerWidth - 8 };
    }

    function defaultGeometry() {
        const b = bounds();
        const width = Math.min(900, Math.max(480, Math.round(window.innerWidth * 0.55)));
        const height = Math.min(520, Math.max(300, Math.round((b.bottom - b.top) * 0.6)));
        return { left: b.right - width - 8, top: b.bottom - height - 8, width, height };
    }

    function clampGeometry(g) {
        const b = bounds();
        const width = Math.min(Math.max(420, g.width), b.right - b.left);
        const height = Math.min(Math.max(240, g.height), b.bottom - b.top);
        // keep the title bar reachable: fully inside horizontally, never above the navbar
        const left = Math.min(Math.max(b.left, g.left), b.right - width);
        const top = Math.min(Math.max(b.top, g.top), b.bottom - height);
        return { left, top, width, height };
    }

    function applyGeometry() {
        geometry = clampGeometry(geometry || defaultGeometry());
        const st = win.root.style;
        st.left = geometry.left + 'px';
        st.top = geometry.top + 'px';
        st.width = geometry.width + 'px';
        st.height = geometry.height + 'px';
    }

    function applyMaximized() {
        const b = bounds();
        const st = win.root.style;
        st.left = b.left + 'px';
        st.top = b.top + 'px';
        st.width = (b.right - b.left) + 'px';
        st.height = (b.bottom - b.top) + 'px';
    }

    function saveGeometry() { storage.set(localStorage, GEOMETRY_KEY, geometry); }

    function setupDrag() {
        let start = null;
        win.titlebar.addEventListener('pointerdown', e => {
            if (e.button !== 0 || state !== 'normal' || e.target.closest('button') || window.innerWidth < 768) return;
            start = { x: e.clientX, y: e.clientY, left: geometry.left, top: geometry.top };
            win.titlebar.setPointerCapture(e.pointerId);
            win.root.classList.add('xc-dragging');
        });
        win.titlebar.addEventListener('pointermove', e => {
            if (!start) return;
            geometry.left = start.left + (e.clientX - start.x);
            geometry.top = start.top + (e.clientY - start.y);
            applyGeometry();
        });
        const end = () => {
            if (!start) return;
            start = null;
            win.root.classList.remove('xc-dragging');
            saveGeometry();
        };
        win.titlebar.addEventListener('pointerup', end);
        win.titlebar.addEventListener('pointercancel', end);
        win.titlebar.addEventListener('dblclick', e => { if (!e.target.closest('button')) toggleMaximize(); });
    }

    function setupResize() {
        let start = null;
        win.resize.addEventListener('pointerdown', e => {
            if (e.button !== 0 || state !== 'normal') return;
            start = { x: e.clientX, y: e.clientY, width: geometry.width, height: geometry.height };
            win.resize.setPointerCapture(e.pointerId);
            win.root.classList.add('xc-resizing');
            e.preventDefault();
        });
        win.resize.addEventListener('pointermove', e => {
            if (!start) return;
            geometry.width = start.width + (e.clientX - start.x);
            geometry.height = start.height + (e.clientY - start.y);
            applyGeometry();
        });
        const end = () => {
            if (!start) return;
            start = null;
            win.root.classList.remove('xc-resizing');
            saveGeometry();
            const s = sessions.get(activeId);
            if (s && s.following) scrollToBottom(s);
        };
        win.resize.addEventListener('pointerup', end);
        win.resize.addEventListener('pointercancel', end);
    }

    // ── Window state ───────────────────────────────────────────────────────
    function show() {
        ensureDom();
        if (state === 'maximized') { applyMaximized(); } else { state = 'normal'; applyGeometry(); }
        win.root.hidden = false;
        renderDock();
        const s = sessions.get(activeId);
        if (s && s.following) requestAnimationFrame(() => scrollToBottom(s));
        persist();
    }

    function minimize() {
        if (!win) return;
        win.root.hidden = true;
        state = 'minimized';
        renderDock();
        persist();
    }

    function toggleMaximize() {
        if (state === 'maximized') {
            state = 'normal';
            win.root.classList.remove('xc-maximized');
            applyGeometry();
        } else {
            state = 'maximized';
            win.root.classList.add('xc-maximized');
            applyMaximized();
        }
        const icon = win.btn('maximize').querySelector('i');
        icon.className = state === 'maximized' ? 'bi bi-arrows-angle-contract' : 'bi bi-arrows-angle-expand';
        win.btn('maximize').title = state === 'maximized' ? 'Restore' : 'Maximize';
        const s = sessions.get(activeId);
        if (s && s.following) requestAnimationFrame(() => scrollToBottom(s));
        persist();
    }

    function closeWindow() {
        if (!win) return;
        let stillRunning = 0;
        for (const s of [...sessions.values()]) {
            if (s.finished) removeSession(s.id, { silent: true });
            else stillRunning += 1;
        }
        win.root.hidden = true;
        state = 'closed';
        renderDock();
        persist();
        if (stillRunning) toast(`${stillRunning} execution(s) still running in the background — reopen from the bubble at the bottom right.`, 'info');
    }

    // ── Sessions ───────────────────────────────────────────────────────────
    function createSession(id, meta, options) {
        const output = el('div', 'xc-output');
        output.setAttribute('role', 'log');
        output.setAttribute('aria-live', 'off');
        output.tabIndex = 0;
        output.hidden = true;
        const s = {
            id, meta: meta || null, options: options || {},
            output, es: null, lastSeq: 0, finished: false, final: null,
            pending: [], partial: '', partialStream: 'o', frame: 0,
            lineCount: 0, trimmed: 0, trimNotice: null,
            text: [], textChars: 0, textTruncated: false,
            following: true, newLines: 0, lastIntent: 0, pointerDown: false,
            progress: { tasks: 0, current: '', ok: 0, changed: 0, failed: 0 },
            inRecap: false, wrap: false, connection: 'connecting', startedAtMs: Date.now(), cancelArmed: null,
        };
        attachScrollTracking(s);
        win.body.insertBefore(output, win.jump);
        sessions.set(id, s);
        return s;
    }

    function removeSession(id, { silent } = {}) {
        const s = sessions.get(id);
        if (!s) return;
        if (s.es) s.es.close();
        if (s.frame) cancelAnimationFrame(s.frame);
        s.output.remove();
        sessions.delete(id);
        if (activeId === id) {
            const next = [...sessions.keys()].pop();
            activeId = next || null;
            if (next) activate(next);
        }
        if (!silent) { renderTabs(); renderDock(); renderMeta(); persist(); }
        if (!sessions.size && win) { win.root.hidden = true; state = 'closed'; renderDock(); }
    }

    function activate(id) {
        const s = sessions.get(id);
        if (!s) return;
        activeId = id;
        for (const other of sessions.values()) other.output.hidden = other.id !== id;
        win.btn('wrap').setAttribute('aria-pressed', String(s.wrap));
        renderTabs();
        renderMeta();
        updateJump(s);
        if (s.following) requestAnimationFrame(() => scrollToBottom(s));
        persist();
    }

    function evictIfNeeded() {
        if (sessions.size < MAX_SESSIONS) return;
        const victim = [...sessions.values()].find(s => s.finished && s.id !== activeId);
        if (victim) removeSession(victim.id, { silent: true });
    }

    // ── Streaming ──────────────────────────────────────────────────────────
    function connect(s) {
        if (s.es) s.es.close();
        const url = `/api/execute/stream/${encodeURIComponent(s.id)}` + (s.lastSeq ? `?after=${s.lastSeq}` : '');
        const es = new EventSource(url);
        s.es = es;
        s.connection = 'connecting';

        es.addEventListener('hello', ev => {
            s.meta = { ...(s.meta || {}), ...JSON.parse(ev.data) };
            if (s.meta.status === 'running') s.sawRunning = true;   // completion toasts only for runs we watched
            s.connection = 'live';
            if (s.meta.started_at) s.startedAtMs = new Date(s.meta.started_at).getTime() || s.startedAtMs;
            refreshCancelPermission(s);
            renderAll(s);
        });
        es.addEventListener('chunk', ev => {
            const items = JSON.parse(ev.data);
            s.lastSeq = parseInt(ev.lastEventId, 10) || s.lastSeq;
            for (const [stream, text] of items) s.pending.push([stream, text]);
            schedule(s);
        });
        es.addEventListener('gap', ev => {
            const { dropped } = JSON.parse(ev.data);
            s.pending.push(['s', `[${dropped} earlier line(s) are no longer held in memory — download the full log]\n`]);
            schedule(s);
        });
        es.addEventListener('end', ev => {
            const final = JSON.parse(ev.data);
            es.close();
            s.es = null;
            s.connection = 'closed';
            finish(s, final);
        });
        es.onerror = () => {
            if (s.finished) return;
            if (es.readyState === EventSource.CLOSED) {
                // HTTP error (403/404/401) — EventSource will not retry by itself
                s.connection = 'lost';
                renderMeta();
                recoverAfterError(s);
            } else {
                s.connection = 'reconnecting';
                renderMeta();
            }
        };
    }

    async function recoverAfterError(s) {
        try {
            const r = await fetch(`/api/execute/meta/${encodeURIComponent(s.id)}`);
            if (r.status === 401) { s.pending.push(['s', '[session expired — sign in again to keep following this run]\n']); schedule(s); return; }
            if (r.status === 403 || r.status === 404) {
                const msg = r.status === 403 ? 'you are not allowed to view this execution' : 'execution not found';
                s.pending.push(['s', `[${msg}]\n`]);
                schedule(s);
                finish(s, { status: s.meta?.status === 'running' ? 'failed' : (s.meta?.status || 'failed') });
                return;
            }
        } catch (e) { /* network down — retry below */ }
        setTimeout(() => { if (!s.finished && sessions.has(s.id)) connect(s); }, 3000);
    }

    async function refreshCancelPermission(s) {
        if (!s.meta || s.meta.status !== 'running') { s.canCancel = false; return; }
        try {
            const r = await fetch(`/api/execute/meta/${encodeURIComponent(s.id)}`);
            if (r.ok) { s.canCancel = !!(await r.json()).can_cancel; renderMeta(); }
        } catch (e) { /* ignore */ }
    }

    function finish(s, final) {
        flush(s);
        if (s.partial) { appendLines(s, [[s.partialStream, s.partial]]); s.partial = ''; }
        s.finished = true;
        s.final = final || {};
        s.meta = { ...(s.meta || {}), ...s.final };
        renderAll(s);
        if (s.following) scrollToBottom(s);
        persist();
        if (typeof s.options.onFinish === 'function') {
            try { s.options.onFinish(s.final, s.meta); } catch (e) { console.error(e); }
        }
        const st = displayStatus(s.meta);
        if (s.sawRunning && !s.restored) {
            const pb = s.meta.playbook_name || '';
            const what = `Run #${s.id}`;
            if (st === 'success') toast(`${what} completed successfully`, 'success', pb);
            else if (st === 'cancelled') toast(`${what} was cancelled`, 'warning', pb);
            else if (st === 'terminated') toast(`${what} was terminated (${String(s.meta.termination_reason || '').replace('_', ' ')})`, 'error', pb);
            else if (st === 'failed') toast(`${what} failed`, 'error', pb);
        }
    }

    // ── Rendering ──────────────────────────────────────────────────────────
    function schedule(s) {
        if (!s.frame) s.frame = requestAnimationFrame(() => { s.frame = 0; flush(s); });
    }

    function flush(s) {
        if (s.frame) { cancelAnimationFrame(s.frame); s.frame = 0; }
        if (!s.pending.length) return;
        const items = s.pending;
        s.pending = [];
        appendLines(s, items);
    }

    function appendLines(s, items) {
        const frag = document.createDocumentFragment();
        let added = 0;
        for (const [stream, text] of items) {
            rememberText(s, text);
            let chunk = text;
            if (s.partial && stream === s.partialStream) { chunk = s.partial + chunk; s.partial = ''; }
            else if (s.partial) { frag.appendChild(makeLine(s, s.partialStream, s.partial)); added++; s.partial = ''; }
            const parts = chunk.split('\n');
            const tail = parts.pop();
            for (const line of parts) { frag.appendChild(makeLine(s, stream, line)); added++; }
            if (tail) { s.partial = tail; s.partialStream = stream; }
        }
        if (!added) return;
        const empty = s.output.querySelector('.xc-empty');
        if (empty) empty.remove();
        s.output.appendChild(frag);
        s.lineCount += added;
        trim(s);
        if (s.following) {
            scrollToBottom(s);
        } else {
            s.newLines += added;
            updateJump(s);
        }
        if (s.id === activeId) renderMetaProgress(s);
        renderDock();
    }

    function makeLine(s, stream, text) {
        const line = el('div', 'xc-line');
        const cls = stream === 's' ? 'xc-sys' : classify(text, s);
        if (cls) line.className += ' ' + cls;
        if (stream === 'e') line.classList.add('xc-stderr');
        line.textContent = text.replace(/\r$/, '');
        return line;
    }

    function trim(s) {
        const excess = s.lineCount - MAX_DOM_LINES;
        if (excess <= 0) return;
        const remove = Math.max(excess, Math.min(TRIM_BATCH, s.lineCount));
        const prevHeight = s.output.scrollHeight;
        let removed = 0;
        let node = s.trimNotice ? s.trimNotice.nextSibling : s.output.firstChild;
        while (node && removed < remove) {
            const next = node.nextSibling;
            if (node.classList && node.classList.contains('xc-line')) { node.remove(); removed++; }
            node = next;
        }
        s.lineCount -= removed;
        s.trimmed += removed;
        if (!s.trimNotice) {
            s.trimNotice = el('div', 'xc-trimmed');
            s.output.insertBefore(s.trimNotice, s.output.firstChild);
        }
        s.trimNotice.textContent = `${s.trimmed.toLocaleString()} earlier line(s) hidden to keep the console fast — use Download for the full log.`;
        if (!s.following) s.output.scrollTop -= (prevHeight - s.output.scrollHeight);  // keep the reader's place
    }

    function rememberText(s, text) {
        if (s.textChars + text.length > MAX_TEXT_CHARS) {
            s.textTruncated = true;
            while (s.text.length && s.textChars + text.length > MAX_TEXT_CHARS) s.textChars -= s.text.shift().length;
        }
        s.text.push(text);
        s.textChars += text.length;
    }

    function renderAll(s) {
        if (s.id === activeId) { renderTitle(s); renderMeta(); }
        renderTabs();
        renderDock();
    }

    function renderTitle(s) {
        const meta = s.meta || {};
        const status = displayStatus(meta);
        win.root.dataset.status = status;
        win.dot.dataset.status = status;
        win.title.textContent = meta.playbook_name ? `${meta.playbook_name}${meta.playbook_file && meta.playbook_file !== 'main.yml' ? ' / ' + meta.playbook_file : ''}` : 'Execution console';
        const bits = [`#${s.id}`, targetLabel(meta)];
        if (meta.inventory) bits.push(meta.inventory.split('/').slice(-2).join('/'));
        if (meta.user) bits.push(`by ${meta.user}`);
        win.subtitle.textContent = bits.filter(Boolean).join(' · ');
        win.subtitle.title = meta.inventory ? `Inventory: ${meta.inventory}` : '';
        const running = !s.finished && meta.status === 'running';
        win.btn('cancel').hidden = !(running && s.canCancel);
        win.btn('rerun').hidden = !(s.finished && typeof s.options.onRerun === 'function');
        win.btn('download').disabled = !meta.playbook_name;
    }

    function renderMeta() {
        if (!win) return;
        const s = sessions.get(activeId);
        win.meta.textContent = '';
        if (!s) return;
        renderTitle(s);
        const meta = s.meta || {};
        const status = displayStatus(meta);

        const badge = el('span', 'xc-badge');
        badge.dataset.status = status;
        badge.appendChild(el('span', 'xc-dot')).dataset.status = status;
        badge.appendChild(document.createTextNode(STATUS_LABELS[status] || status));
        win.meta.appendChild(badge);

        const item = (icon, label, value, extraCls) => {
            const node = el('span', 'xc-meta-item' + (extraCls ? ' ' + extraCls : ''));
            node.innerHTML = `<i class="bi ${icon}" aria-hidden="true"></i>`;
            node.appendChild(document.createTextNode(label + ' '));
            const b = el('b', null, value);
            node.appendChild(b);
            win.meta.appendChild(node);
            return b;
        };
        item('bi-clock', 'Started', fmtTime(meta.started_at));
        s.elapsedEl = item('bi-stopwatch', s.finished ? 'Duration' : 'Elapsed', elapsedText(s));
        if (meta.check_mode) item('bi-eye', 'Mode', 'check');
        if (s.finished && meta.return_code != null) item('bi-hash', 'Exit', String(meta.return_code));
        if (meta.termination_reason && meta.termination_reason !== 'cancelled') item('bi-exclamation-octagon', 'Reason', meta.termination_reason.replace('_', ' '));

        if (s.finished && meta.recap && meta.recap._totals) {
            const t = meta.recap._totals;
            const box = el('span', 'xc-recap');
            for (const k of ['ok', 'changed', 'unreachable', 'failed', 'skipped']) {
                const chip = el('span', `xc-chip ${k}${t[k] ? '' : ' zero'}`, `${k}=${t[k] || 0}`);
                box.appendChild(chip);
            }
            win.meta.appendChild(box);
        } else if (!s.finished) {
            s.taskEl = item('bi-list-task', 'Task', progressText(s), 'xc-meta-task');
        }
        if (s.connection === 'reconnecting' || s.connection === 'lost') {
            const c = el('span', 'xc-meta-item xc-conn');
            c.innerHTML = '<i class="bi bi-wifi-off" aria-hidden="true"></i>';
            c.appendChild(document.createTextNode(s.connection === 'lost' ? 'Connection lost — retrying' : 'Reconnecting…'));
            win.meta.appendChild(c);
        }
    }

    function progressText(s) {
        const p = s.progress;
        const counts = `${p.tasks} task(s) · ok ${p.ok} · changed ${p.changed}` + (p.failed ? ` · failed ${p.failed}` : '');
        return p.current ? `${p.current} — ${counts}` : counts;
    }

    function renderMetaProgress(s) {
        if (s.taskEl) s.taskEl.textContent = progressText(s);
    }

    function elapsedText(s) {
        const meta = s.meta || {};
        if (s.finished && meta.duration != null) return fmtDuration(meta.duration);
        return fmtDuration((Date.now() - s.startedAtMs) / 1000);
    }

    function renderTabs() {
        if (!win) return;
        win.tabs.textContent = '';
        if (sessions.size < 2) return;
        for (const s of sessions.values()) {
            const tab = el('button', 'xc-tab' + (s.id === activeId ? ' active' : ''));
            tab.type = 'button';
            tab.setAttribute('role', 'tab');
            tab.setAttribute('aria-selected', String(s.id === activeId));
            tab.appendChild(el('span', 'xc-dot')).dataset.status = displayStatus(s.meta);
            tab.appendChild(el('span', 'xc-tab-label', `${s.meta?.playbook_name || s.id} #${s.id}`));
            const close = el('span', 'xc-tab-close', '×');
            close.title = s.finished ? 'Remove from console' : 'Hide (keeps running)';
            close.addEventListener('click', ev => { ev.stopPropagation(); hideOrRemove(s); });
            tab.appendChild(close);
            tab.addEventListener('click', () => activate(s.id));
            win.tabs.appendChild(tab);
        }
    }

    function hideOrRemove(s) {
        if (s.finished) return removeSession(s.id);
        // a running session cannot be discarded silently: keep it in the dock
        s.hidden = true;
        if (activeId === s.id) {
            const next = [...sessions.values()].find(o => !o.hidden && o.id !== s.id);
            if (next) activate(next.id); else minimize();
        }
        renderTabs();
        renderDock();
        persist();
    }

    /** Minimised / hidden runs live in the shared task bubble (static/js/task-dock.js). */
    function renderDock() {
        if (!window.TaskDock) return;
        const windowVisible = win && !win.root.hidden;
        const items = [];
        for (const s of sessions.values()) {
            if (windowVisible && !s.hidden) continue;
            const st = displayStatus(s.meta);
            items.push({
                id: s.id,
                label: s.meta?.playbook_name || s.id,
                sub: s.finished ? `#${s.id} · ${st} · ${elapsedText(s)}` : `#${s.id} · running ${elapsedText(s)}`,
                status: st,
                running: !s.finished,
            });
        }
        window.TaskDock.set('exec', {
            title: 'Playbook executions', icon: 'bi-terminal',
            visible: items.length > 0, items,
            open: id => { const s = sessions.get(id); if (!s) return; s.hidden = false; show(); activate(id); },
            openAll: () => { for (const s of sessions.values()) s.hidden = false; show(); renderTabs(); },
            dismiss: id => removeSession(id),
        });
    }

    function tick() {
        let docked = false;
        for (const s of sessions.values()) {
            if (s.finished) continue;
            const t = elapsedText(s);
            if (s.id === activeId && s.elapsedEl) s.elapsedEl.textContent = t;
            if (!win || win.root.hidden || s.hidden) docked = true;
        }
        if (docked) renderDock();              // elapsed time in the bubble list
    }

    /** Runs this user starts in another tab or page show up here as tabs while the page is open. */
    async function pollActive() {
        if (document.hidden) return;
        try {
            const r = await fetch('/api/execute/active');
            if (!r.ok) return;
            const { executions } = await r.json();
            const me = window.APP_USER || '';
            let added = false;
            for (const meta of executions || []) {
                if (sessions.has(meta.execution_id) || (me && meta.user !== me)) continue;
                ensureDom();
                evictIfNeeded();
                const s = createSession(meta.execution_id, meta, {});
                s.hidden = win.root.hidden;      // a visible console shows it as a new tab right away
                connect(s);
                if (!activeId) activate(s.id);
                added = true;
            }
            if (added) { renderTabs(); renderDock(); persist(); }
        } catch (e) { /* offline — try again later */ }
    }

    // ── Auto-scroll ────────────────────────────────────────────────────────
    function atBottom(out) {
        return out.scrollHeight - out.scrollTop - out.clientHeight <= BOTTOM_THRESHOLD;
    }

    function scrollToBottom(s) {
        s.output.scrollTop = s.output.scrollHeight;
        s.newLines = 0;
        updateJump(s);
    }

    function jumpToLatest(s) {
        s.following = true;
        scrollToBottom(s);
        s.output.focus({ preventScroll: true });
    }

    function updateJump(s) {
        if (!win || s.id !== activeId) return;
        const show = !s.following && s.newLines > 0;
        win.jump.hidden = !show;
        if (show) win.jumpLabel.textContent = `Jump to latest · ${s.newLines.toLocaleString()} new line${s.newLines === 1 ? '' : 's'}`;
    }

    function attachScrollTracking(s) {
        const out = s.output;
        const intent = () => { s.lastIntent = performance.now(); };
        out.addEventListener('wheel', intent, { passive: true });
        out.addEventListener('touchstart', intent, { passive: true });
        out.addEventListener('touchmove', intent, { passive: true });
        out.addEventListener('pointerdown', () => { s.pointerDown = true; intent(); });
        out.addEventListener('keydown', e => {
            if (['ArrowUp', 'ArrowDown', 'PageUp', 'PageDown', 'Home', 'End', ' '].includes(e.key)) intent();
        });
        out.addEventListener('scroll', () => {
            if (atBottom(out)) {
                if (!s.following) { s.following = true; s.newLines = 0; updateJump(s); }
                return;
            }
            // Only a scroll caused by the user (wheel, touch, keys, scrollbar drag) stops following;
            // layout shifts from appended lines must not.
            if (s.pointerDown || performance.now() - s.lastIntent < USER_INTENT_MS) {
                if (s.following) { s.following = false; updateJump(s); }
            } else if (s.following) {
                scrollToBottom(s);
            }
        }, { passive: true });
    }

    // ── Actions ────────────────────────────────────────────────────────────
    function copyText(text) {
        if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text);
        return new Promise((resolve, reject) => {
            const ta = el('textarea');
            ta.value = text;
            ta.setAttribute('readonly', '');
            ta.style.cssText = 'position:fixed;top:-1000px;opacity:0';
            document.body.appendChild(ta);
            ta.select();
            try { document.execCommand('copy') ? resolve() : reject(new Error('copy failed')); }
            catch (e) { reject(e); } finally { ta.remove(); }
        });
    }

    async function copyLog(s) {
        const text = s.text.join('') + (s.partial || '');
        if (!text) return toast('Nothing to copy yet', 'warning');
        try {
            await copyText(text);
            toast(s.textTruncated ? 'Copied the most recent 5 MB of the log — download for the full log' : 'Log copied to clipboard', 'success');
        } catch (e) {
            toast('Copy failed — use Download instead', 'error');
        }
    }

    function downloadLog(s) {
        const a = el('a');
        a.href = `/api/execute/log/${encodeURIComponent(s.id)}/download`;
        a.download = '';
        document.body.appendChild(a);
        a.click();
        a.remove();
    }

    async function requestCancel(s, btn) {
        if (!s.cancelArmed) {
            btn.classList.add('xc-confirm');
            btn.querySelector('.xc-btn-label').textContent = 'Confirm cancel';
            s.cancelArmed = setTimeout(() => resetCancel(s, btn), 4000);
            return;
        }
        resetCancel(s, btn);
        btn.disabled = true;
        try {
            const r = await fetch(`/api/execute/cancel/${encodeURIComponent(s.id)}`, { method: 'POST' });
            const body = await r.json().catch(() => ({}));
            if (!r.ok) throw new Error(body.detail || `HTTP ${r.status}`);
            toast('Cancellation requested', 'warning');
        } catch (e) {
            toast('Cancel failed: ' + e.message, 'error');
        } finally {
            btn.disabled = false;
        }
    }

    function resetCancel(s, btn) {
        clearTimeout(s.cancelArmed);
        s.cancelArmed = null;
        btn.classList.remove('xc-confirm');
        btn.querySelector('.xc-btn-label').textContent = 'Cancel';
    }

    // ── Persistence across page loads ──────────────────────────────────────
    function persist() {
        const list = [...sessions.values()].map(s => ({ id: s.id, hidden: !!s.hidden, playbook: s.meta?.playbook_name || '' }));
        storage.set(sessionStorage, STORE_KEY, { sessions: list, active: activeId, state });
    }

    async function restore() {
        const saved = storage.get(sessionStorage, STORE_KEY, null);
        const known = new Set();
        if (saved && Array.isArray(saved.sessions) && saved.sessions.length) {
            ensureDom();
            for (const item of saved.sessions) {
                if (!/^[A-Za-z0-9_-]{1,64}$/.test(item.id || '')) continue;
                const s = createSession(item.id, { playbook_name: item.playbook }, {});
                s.hidden = !!item.hidden;
                s.restored = true;
                known.add(item.id);
                connect(s);
            }
            if (sessions.size) {
                activate(sessions.has(saved.active) ? saved.active : [...sessions.keys()].pop());
                if (saved.state === 'normal' || saved.state === 'maximized') {
                    state = 'normal';
                    show();
                    if (saved.state === 'maximized') toggleMaximize();
                } else {
                    state = saved.state === 'minimized' ? 'minimized' : 'closed';
                    renderDock();
                }
            }
        }
        // Runs this user started elsewhere (other tab, before a crash) appear in the dock
        try {
            const r = await fetch('/api/execute/active');
            if (!r.ok) return;
            const { executions } = await r.json();
            const me = window.APP_USER || '';
            for (const meta of executions || []) {
                if (known.has(meta.execution_id) || sessions.has(meta.execution_id) || (me && meta.user !== me)) continue;
                ensureDom();
                const s = createSession(meta.execution_id, meta, {});
                s.hidden = true;
                s.restored = true;
                connect(s);
                if (!activeId) activate(s.id);
            }
            renderDock();
        } catch (e) { /* ignore */ }
    }

    // ── Public API ─────────────────────────────────────────────────────────
    function open(executionId, meta, options) {
        if (!/^[A-Za-z0-9_-]{1,64}$/.test(String(executionId || ''))) throw new Error('Invalid execution id');
        ensureDom();
        let s = sessions.get(executionId);
        if (!s) {
            evictIfNeeded();
            s = createSession(executionId, meta ? { status: 'running', ...meta } : null, options);
            const empty = el('div', 'xc-empty');
            empty.innerHTML = '<span class="spinner-border spinner-border-sm" aria-hidden="true"></span>';
            empty.appendChild(document.createTextNode(' Waiting for output…'));
            s.output.appendChild(empty);
            connect(s);
        } else if (options) {
            s.options = { ...s.options, ...options };
        }
        s.hidden = false;
        show();
        activate(executionId);
        return s;
    }

    window.ExecConsole = {
        open,
        minimize,
        close: closeWindow,
        isOpen: id => sessions.has(id),
        running: () => [...sessions.values()].filter(s => !s.finished).map(s => s.id),
    };

    document.addEventListener('DOMContentLoaded', () => {
        tickTimer = setInterval(tick, 1000);
        restore().then(() => setInterval(pollActive, 15000));
        document.addEventListener('visibilitychange', () => { if (!document.hidden) pollActive(); });
    });
})();
