/**
 * Floating "Operation log" window for Settings → Python Packages / Roles & Collections.
 *
 *   OpLog.show(kind)            open (kind: 'pip' | 'galaxy'), also when nothing runs
 *   OpLog.minimize() / close()
 *   OpLog.setStatus(kind, status, label)   called by AdminUI.JobLog
 *
 * The window opens automatically when an operation starts. Minimising (or
 * closing while an operation runs) leaves a pill at the bottom of the page.
 * Position, size and open/minimised state survive page reloads.
 */
(function () {
    'use strict';

    const GEOMETRY_KEY = 'oplog.geometry.v1';
    const STATE_KEY = 'oplog.state.v1';
    const ACTIVE = new Set(['queued', 'running']);
    const LABELS = { pip: 'Python packages', galaxy: 'Roles & Collections' };
    const LOADERS = {
        pip: () => window.SettingsPackages && window.SettingsPackages.init(),
        galaxy: () => window.SettingsGalaxy && window.SettingsGalaxy.init(),
    };

    let win = null, dock = null;
    let pane = 'pip';
    let state = 'closed';                 // closed | normal | minimized
    let geometry = null;
    const status = { pip: null, galaxy: null };   // { st, label }

    const store = {
        get(s, k, d) { try { const v = s.getItem(k); return v ? JSON.parse(v) : d; } catch (e) { return d; } },
        set(s, k, v) { try { s.setItem(k, JSON.stringify(v)); } catch (e) { /* ignore */ } },
    };
    const dotStatus = st => ({ timeout: 'terminated', queued: 'running' }[st] || st || '');
    const cssPx = (name, fb) => {
        const v = parseFloat(getComputedStyle(document.documentElement).getPropertyValue(name));
        return Number.isFinite(v) ? v : fb;
    };

    // ── Geometry ──────────────────────────────────────────────────────────
    function bounds() {
        return { top: cssPx('--navbar-height', 52) + 8, bottom: window.innerHeight - cssPx('--footer-height', 0) - 8,
                 left: 8, right: window.innerWidth - 8 };
    }
    function defaultGeometry() {
        const b = bounds();
        const width = Math.min(820, b.right - b.left);
        const height = Math.min(400, b.bottom - b.top);
        return { left: b.right - width - 8, top: b.bottom - height - 8, width, height };
    }
    function applyGeometry() {
        const b = bounds();
        const g = geometry || defaultGeometry();
        g.width = Math.min(Math.max(420, g.width), b.right - b.left);
        g.height = Math.min(Math.max(240, g.height), b.bottom - b.top);
        g.left = Math.min(Math.max(b.left, g.left), b.right - g.width);
        g.top = Math.min(Math.max(b.top, g.top), b.bottom - g.height);
        geometry = g;
        Object.assign(win.style, { left: g.left + 'px', top: g.top + 'px', width: g.width + 'px', height: g.height + 'px' });
    }

    function setupDrag() {
        const bar = win.querySelector('[data-role="titlebar"]');
        let start = null;
        bar.addEventListener('pointerdown', e => {
            if (e.button !== 0 || e.target.closest('button') || window.innerWidth < 768) return;
            start = { x: e.clientX, y: e.clientY, left: geometry.left, top: geometry.top };
            bar.setPointerCapture(e.pointerId);
            win.classList.add('xc-dragging');
        });
        bar.addEventListener('pointermove', e => {
            if (!start) return;
            geometry.left = start.left + e.clientX - start.x;
            geometry.top = start.top + e.clientY - start.y;
            applyGeometry();
        });
        const end = () => {
            if (!start) return;
            start = null;
            win.classList.remove('xc-dragging');
            store.set(localStorage, GEOMETRY_KEY, geometry);
        };
        bar.addEventListener('pointerup', end);
        bar.addEventListener('pointercancel', end);
        // the window is resizable with CSS (resize: both); remember the size
        new ResizeObserver(() => {
            if (state !== 'normal' || win.hidden || window.innerWidth < 768) return;
            geometry.width = win.offsetWidth;
            geometry.height = win.offsetHeight;
            store.set(localStorage, GEOMETRY_KEY, geometry);
        }).observe(win);
    }

    // ── State ─────────────────────────────────────────────────────────────
    function persist() { store.set(sessionStorage, STATE_KEY, { state, pane }); }

    function select(kind, load = true) {
        if (!LABELS[kind]) return;
        pane = kind;
        win.querySelectorAll('.op-pane').forEach(p => { p.hidden = p.dataset.pane !== kind; });
        win.querySelectorAll('.xc-tab[data-pane]').forEach(t => {
            t.classList.toggle('active', t.dataset.pane === kind);
            t.setAttribute('aria-selected', String(t.dataset.pane === kind));
        });
        if (load) LOADERS[kind]();          // loads the recent-operation list (idempotent)
        renderTitle();
        persist();
    }

    function show(kind) {
        if (!win) return;
        select(kind || pane);
        state = 'normal';
        win.hidden = false;
        applyGeometry();
        renderDock();
        persist();
    }

    function minimize() {
        win.hidden = true;
        state = 'minimized';
        renderDock();
        persist();
    }

    function close() {
        win.hidden = true;
        state = 'closed';
        renderDock();
        persist();
        if (Object.values(status).some(s => s && ACTIVE.has(s.st))) {
            window.showToast && window.showToast('The operation keeps running — reopen the log from the pill below.', 'info');
        }
    }

    function setStatus(kind, st, label) {
        status[kind] = { st, label };
        if (!win) return;
        const dot = win.querySelector(`[data-role="dot-${kind}"]`);
        if (dot) dot.dataset.status = dotStatus(st);
        renderTitle();
        renderDock();
    }

    function renderTitle() {
        const s = status[pane];
        win.dataset.status = s ? dotStatus(s.st) : '';
        win.querySelector('[data-role="dot"]').dataset.status = s ? dotStatus(s.st) : '';
        win.querySelector('[data-role="subtitle"]').textContent =
            s && s.label ? `${LABELS[pane]} · ${s.label}` : 'pip and ansible-galaxy operations';
    }

    function renderDock() {
        dock.textContent = '';
        const running = Object.keys(status).find(k => status[k] && ACTIVE.has(status[k].st));
        if (!(state === 'minimized' || (state === 'closed' && running))) return;
        const kind = running || pane;
        const s = status[kind];
        const pill = document.createElement('div');
        pill.className = 'xc-pill';
        pill.setAttribute('role', 'button');
        pill.tabIndex = 0;
        pill.title = 'Show the operation log';
        const dot = document.createElement('span');
        dot.className = 'xc-dot';
        dot.dataset.status = s ? dotStatus(s.st) : '';
        const label = document.createElement('span');
        label.className = 'xc-pill-label';
        label.textContent = s && ACTIVE.has(s.st) ? `Operation log · ${s.label}` : 'Operation log';
        pill.append(dot, label);
        const open = () => show(kind);
        pill.addEventListener('click', open);
        pill.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(); } });
        dock.appendChild(pill);
    }

    document.addEventListener('DOMContentLoaded', () => {
        win = document.getElementById('opLogWindow');
        dock = document.getElementById('opLogDock');
        if (!win || !dock) return;
        geometry = store.get(localStorage, GEOMETRY_KEY, null);
        win.addEventListener('click', e => {
            const act = e.target.closest('[data-act]');
            if (act && act.dataset.act === 'minimize') minimize();
            else if (act && act.dataset.act === 'close') close();
            const tab = e.target.closest('.xc-tab[data-pane]');
            if (tab) select(tab.dataset.pane);
        });
        setupDrag();
        window.addEventListener('resize', () => { if (state === 'normal') applyGeometry(); });

        const saved = store.get(sessionStorage, STATE_KEY, null);
        pane = saved && LABELS[saved.pane] ? saved.pane : 'pip';
        select(pane, false);
        if (saved && saved.state === 'normal') show(pane);
        else if (saved && saved.state === 'minimized') minimize();
    });

    window.OpLog = { show, minimize, close, setStatus };
})();
