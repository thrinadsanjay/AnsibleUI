/**
 * Notification centre — every notification in the app goes through here.
 *
 *   showToast(message, type[, { context }])  type: success | error | warning | info
 *   AppNotify.push({ message, type, title, context })
 *
 * Every notification records where it came from: the playbook (or role) when
 * raised on its page, otherwise the page (Settings › tab, History, …). Callers
 * can name it explicitly with `context` — a playbook name or {kind, name, url}.
 *
 * Notifications pop up as small cards directly under the navbar bell (never
 * over page content at the bottom of the screen) and are kept in the bell's
 * dropdown with an unread count. History is stored per user in localStorage;
 * a notification raised right before a page reload/navigation pops up again on
 * the next page.
 */
(function () {
    'use strict';

    const MAX_ITEMS = 50;
    const MAX_VISIBLE = 3;
    const DURATION = { success: 4500, info: 4500, warning: 6500, error: 9000 };
    const ICONS = { success: 'bi-check-circle-fill', error: 'bi-x-circle-fill', warning: 'bi-exclamation-triangle-fill', info: 'bi-info-circle-fill' };
    const TITLES = { success: 'Success', error: 'Error', warning: 'Warning', info: 'Info' };

    const user = () => (typeof window.APP_USER === 'string' && window.APP_USER) || 'anon';
    const storeKey = () => `app.notifications.v1.${user()}`;
    const PENDING_KEY = 'app.notifications.pending.v1';

    let items = [];
    let stack = null;
    let bell = null;
    let menu = null;

    const store = {
        get(s, k, d) { try { const v = s.getItem(k); return v ? JSON.parse(v) : d; } catch (e) { return d; } },
        set(s, k, v) { try { s.setItem(k, JSON.stringify(v)); } catch (e) { /* ignore */ } },
    };

    function normType(t) {
        t = String(t || 'info').toLowerCase();
        if (t === 'danger') return 'error';
        return ICONS[t] ? t : 'info';
    }

    function plain(text) {
        // messages from older code may contain HTML; show them as text
        const d = document.createElement('div');
        d.innerHTML = String(text ?? '');
        return (d.textContent || '').trim();
    }

    function save() { store.set(localStorage, storeKey(), items.slice(0, MAX_ITEMS)); }

    // ── Where a notification comes from ──────────────────────────────────
    const PAGE_LABELS = {
        dashboard: 'Dashboard', history: 'Execution History', inventory: 'Inventory', variables: 'Variables',
        vault: 'Vault', schedules: 'Schedules', approvals: 'Approvals', notifications: 'Notification Settings',
        users: 'Users', access_control: 'Access Control', rbac: 'RBAC', roles: 'Roles', profile: 'Profile',
        settings: 'Settings',
    };
    const KIND_ICONS = { Playbook: 'bi-file-earmark-code', Role: 'bi-diagram-2', Page: 'bi-window' };

    /** Context of the current page: {kind, name, url}. */
    function pageContext() {
        const pg = window.APP_PAGE || {};
        const item = pg.item || '';
        if (pg.page === 'playbook' && item) return { kind: 'Playbook', name: item, url: `/playbook/${encodeURIComponent(item)}` };
        if (pg.page === 'role' && item) return { kind: 'Role', name: item, url: `/role/${encodeURIComponent(item)}` };
        let name = PAGE_LABELS[pg.page] || (document.title || '').split(' - ')[0] || location.pathname;
        if (pg.page === 'settings') {
            const tab = document.querySelector('#settingsTabs .nav-link.active');
            if (tab && tab.textContent.trim()) name = `Settings › ${tab.textContent.trim()}`;
        }
        return { kind: 'Page', name, url: location.pathname + location.hash };
    }

    /** Explicit context: a playbook name string, or {kind, name, url}. */
    function contextFrom(opt) {
        const c = opt.context;
        if (!c) return pageContext();
        if (typeof c === 'string') return { kind: 'Playbook', name: c, url: `/playbook/${encodeURIComponent(c)}` };
        return { kind: c.kind || 'Page', name: String(c.name || ''), url: c.url || '' };
    }

    function contextLabel(ctx) {
        if (!ctx || !ctx.name) return '';
        return ctx.kind === 'Page' ? ctx.name : `${ctx.kind} · ${ctx.name}`;
    }

    // ── Public API ────────────────────────────────────────────────────────
    function push(input, typeArg, extra) {
        const opt = typeof input === 'object' && input !== null ? input : { message: input, type: typeArg, ...(extra || {}) };
        const type = normType(opt.type);
        const message = plain(opt.message);
        if (!message) return null;
        const item = {
            id: Date.now().toString(36) + Math.random().toString(36).slice(2, 7),
            type, message,
            title: opt.title ? plain(opt.title) : TITLES[type],
            ctx: contextFrom(opt),
            ts: Date.now(),
            read: false,
        };
        // collapse identical messages fired in quick succession
        const last = items[0];
        if (last && last.message === item.message && last.type === item.type && contextLabel(last.ctx) === contextLabel(item.ctx)
            && item.ts - last.ts < 2000) {
            last.ts = item.ts;
            last.read = false;
        } else {
            items.unshift(item);
            items = items.slice(0, MAX_ITEMS);
        }
        save();
        // shown on this page; if the page unloads first, the next page shows it
        store.set(sessionStorage, PENDING_KEY, [...store.get(sessionStorage, PENDING_KEY, []), item.id].slice(-5));
        renderBadge();
        renderMenu();
        popup(item);
        return item;
    }

    function markAllRead(ev) {
        if (ev) { ev.preventDefault(); ev.stopPropagation(); }
        items.forEach(i => { i.read = true; });
        save();
        renderBadge();
        renderMenu();
    }

    function clearAll(ev) {
        if (ev) { ev.preventDefault(); ev.stopPropagation(); }
        items = [];
        save();
        renderBadge();
        renderMenu();
    }

    // ── Pop-up cards under the bell ───────────────────────────────────────
    function anchor() {
        if (!stack || !bell) return;
        const r = bell.getBoundingClientRect();
        if (!r.width) {           // bell hidden (e.g. very small screens): use the top-right corner
            stack.style.top = '64px';
            stack.style.right = '12px';
            stack.style.setProperty('--notify-caret-right', '24px');
            return;
        }
        const right = Math.max(8, window.innerWidth - r.right - 8);
        stack.style.top = `${r.bottom + 10}px`;
        stack.style.right = `${right}px`;
        // caret points at the middle of the bell
        stack.style.setProperty('--notify-caret-right', `${Math.max(14, window.innerWidth - right - (r.left + r.width / 2) - 7)}px`);
    }

    function popup(item) {
        if (!stack) return;
        if (menu && menu.classList.contains('show')) { dismissPending(item.id); return; }   // the open list shows it
        anchor();
        const card = document.createElement('div');
        card.className = `notify-card notify-${item.type}`;
        card.setAttribute('role', item.type === 'error' ? 'alert' : 'status');
        card.innerHTML = `<i class="bi ${ICONS[item.type]} notify-icon" aria-hidden="true"></i>
            <div class="notify-text"><div class="notify-title"></div><div class="notify-msg"></div><div class="notify-ctx"></div></div>
            <button type="button" class="notify-close" aria-label="Dismiss"><i class="bi bi-x-lg"></i></button>`;
        card.querySelector('.notify-title').textContent = item.title;
        card.querySelector('.notify-msg').textContent = item.message;
        fillContext(card.querySelector('.notify-ctx'), item.ctx);
        stack.prepend(card);
        stack.classList.add('has-items');
        while (stack.children.length > MAX_VISIBLE) stack.lastElementChild.remove();

        let remaining = DURATION[item.type];
        let started = Date.now();
        let timer = setTimeout(close, remaining);
        card.addEventListener('mouseenter', () => { clearTimeout(timer); remaining -= Date.now() - started; });
        card.addEventListener('mouseleave', () => { started = Date.now(); timer = setTimeout(close, Math.max(1200, remaining)); });
        card.querySelector('.notify-close').addEventListener('click', close);
        requestAnimationFrame(() => card.classList.add('in'));

        function close() {
            clearTimeout(timer);
            dismissPending(item.id);   // seen: do not pop up again on the next page
            card.classList.remove('in');
            card.classList.add('out');
            setTimeout(() => {
                card.remove();
                if (!stack.children.length) stack.classList.remove('has-items');
            }, 180);
        }
    }

    function fillContext(el, ctx) {
        if (!el) return;
        if (!ctx || !ctx.name) { el.remove(); return; }
        el.innerHTML = `<i class="bi ${KIND_ICONS[ctx.kind] || KIND_ICONS.Page}" aria-hidden="true"></i>`;
        const t = document.createElement('span');
        t.textContent = contextLabel(ctx);
        el.appendChild(t);
        el.title = contextLabel(ctx);
    }

    function isHere(ctx) {
        return !ctx || !ctx.url || ctx.url === location.pathname + location.hash || ctx.url === location.pathname;
    }

    function dismissPending(id) {
        store.set(sessionStorage, PENDING_KEY, store.get(sessionStorage, PENDING_KEY, []).filter(x => x !== id));
    }

    // ── Bell dropdown list ────────────────────────────────────────────────
    function timeAgo(ts) {
        const s = Math.round((Date.now() - ts) / 1000);
        if (s < 45) return 'just now';
        if (s < 3600) return `${Math.round(s / 60)} min ago`;
        if (s < 86400) return `${Math.round(s / 3600)} h ago`;
        return new Date(ts).toLocaleDateString();
    }

    function renderBadge() {
        const badge = document.getElementById('notification-count');
        if (!badge) return;
        const unread = items.filter(i => !i.read).length;
        badge.textContent = unread > 99 ? '99+' : String(unread);
        badge.style.display = unread ? '' : 'none';
        if (bell) bell.setAttribute('aria-label', unread ? `Notifications, ${unread} unread` : 'Notifications');
    }

    function renderMenu() {
        if (!menu) return;
        menu.innerHTML = '';
        const head = document.createElement('li');
        head.className = 'notify-menu-head';
        head.innerHTML = `<span class="notify-menu-title">Notifications</span>
            <span class="notify-menu-actions">
              <button type="button" class="notify-link" data-act="read" ${items.some(i => !i.read) ? '' : 'disabled'}>Mark all read</button>
              <button type="button" class="notify-link" data-act="clear" ${items.length ? '' : 'disabled'}>Clear</button>
            </span>`;
        menu.appendChild(head);
        if (!items.length) {
            const empty = document.createElement('li');
            empty.className = 'notify-empty';
            empty.innerHTML = '<i class="bi bi-bell-slash"></i><div>No notifications</div>';
            menu.appendChild(empty);
            return;
        }
        const list = document.createElement('li');
        list.className = 'notify-list';
        for (const it of items) {
            const link = it.ctx && it.ctx.url && !isHere(it.ctx);
            const row = document.createElement(link ? 'a' : 'div');
            row.className = `notify-row notify-${it.type}${it.read ? '' : ' unread'}${link ? ' notify-row-link' : ''}`;
            if (link) { row.href = it.ctx.url; row.title = `Open ${contextLabel(it.ctx)}`; }
            row.innerHTML = `<i class="bi ${ICONS[it.type]} notify-icon" aria-hidden="true"></i>
                <div class="notify-text"><div class="notify-ctx"></div><div class="notify-msg"></div><div class="notify-time"></div></div>
                ${link ? '<i class="bi bi-chevron-right notify-go" aria-hidden="true"></i>' : ''}`;
            fillContext(row.querySelector('.notify-ctx'), it.ctx);
            row.querySelector('.notify-msg').textContent = it.message;
            row.querySelector('.notify-time').textContent = `${it.title} · ${timeAgo(it.ts)}`;
            list.appendChild(row);
        }
        menu.appendChild(list);
    }

    // ── Setup ─────────────────────────────────────────────────────────────
    function init() {
        items = store.get(localStorage, storeKey(), []);
        bell = document.getElementById('notifBellBtn');
        menu = document.getElementById('notifMenu');
        stack = document.createElement('div');
        stack.className = 'notify-stack';
        stack.setAttribute('aria-live', 'polite');
        document.body.appendChild(stack);

        if (menu) {
            menu.addEventListener('click', ev => {
                const btn = ev.target.closest('[data-act]');
                if (!btn) {
                    if (!ev.target.closest('a.notify-row-link')) ev.stopPropagation();   // keep the menu open while reading
                    return;
                }
                if (btn.dataset.act === 'read') markAllRead(ev);
                if (btn.dataset.act === 'clear') clearAll(ev);
            });
        }
        if (bell) {
            bell.addEventListener('shown.bs.dropdown', () => {
                stack.innerHTML = '';
                stack.classList.remove('has-items');
                renderMenu();
                // opening the list marks everything as read
                setTimeout(() => { items.forEach(i => { i.read = true; }); save(); renderBadge(); }, 1200);
            });
            bell.addEventListener('hidden.bs.dropdown', renderMenu);
        }
        window.addEventListener('resize', anchor);
        window.addEventListener('scroll', anchor, { passive: true });
        renderBadge();
        renderMenu();

        // pop up notifications raised just before the previous page unloaded
        const pending = store.get(sessionStorage, PENDING_KEY, []);
        store.set(sessionStorage, PENDING_KEY, []);
        items.filter(i => pending.includes(i.id) && Date.now() - i.ts < 30000).reverse().forEach(popup);

        // other tabs keep the list in sync
        window.addEventListener('storage', ev => {
            if (ev.key === storeKey()) { items = store.get(localStorage, storeKey(), []); renderBadge(); renderMenu(); }
        });
    }

    window.AppNotify = { push, markAllRead, clear: clearAll, list: () => items.slice() };
    /** showToast(message, type, { context }) — context: playbook name or {kind, name, url}; defaults to this page. */
    window.showToast = function (message, type, opts) { push(message, type, opts); };
    window.markAllRead = markAllRead;

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();
})();
