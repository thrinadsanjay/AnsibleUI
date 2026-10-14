/**
 * Task bubble — one floating button for every minimised console
 * (playbook executions: exec-console.js, pip / Galaxy: settings-oplog.js).
 *
 *   TaskDock.set(sourceId, {
 *       title, icon,                       // group heading in the list
 *       visible,                           // show this source in the bubble
 *       items: [{ id, label, sub, status, running }],
 *       open(itemId), dismiss?(itemId), openAll?()
 *   })
 *
 * The badge counts running tasks. One item → clicking the bubble opens it;
 * several → a small list pops up above the bubble.
 */
(function () {
    'use strict';

    const sources = new Map();
    let root = null, bubble = null, panel = null, open = false, timer = 0;

    const esc = v => String(v ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

    function ensure() {
        if (root) return;
        root = document.createElement('div');
        root.className = 'td-root';
        root.innerHTML = `
          <div class="td-panel" role="dialog" aria-label="Background tasks" hidden></div>
          <button type="button" class="td-bubble" aria-haspopup="dialog" aria-expanded="false">
            <span class="td-ring" aria-hidden="true"></span>
            <i class="bi bi-terminal" aria-hidden="true"></i>
            <span class="td-count" aria-hidden="true"></span>
          </button>`;
        document.body.appendChild(root);
        bubble = root.querySelector('.td-bubble');
        panel = root.querySelector('.td-panel');
        bubble.addEventListener('click', onBubble);
        panel.addEventListener('click', onPanel);
        document.addEventListener('pointerdown', e => { if (open && !root.contains(e.target)) toggle(false); });
        document.addEventListener('keydown', e => { if (open && e.key === 'Escape') { toggle(false); bubble.focus(); } });
    }

    function visibleItems() {
        const out = [];
        for (const [sid, src] of sources) if (src.visible) for (const it of src.items || []) out.push({ sid, src, it });
        return out;
    }

    function onBubble() {
        const all = visibleItems();
        if (all.length === 1) { all[0].src.open(all[0].it.id); toggle(false); return; }
        toggle(!open);
    }

    function onPanel(e) {
        const dismiss = e.target.closest('[data-dismiss]');
        if (dismiss) {
            e.stopPropagation();
            sources.get(dismiss.dataset.src)?.dismiss?.(dismiss.dataset.dismiss);
            return;
        }
        const all = e.target.closest('[data-open-all]');
        if (all) { sources.get(all.dataset.openAll)?.openAll?.(); toggle(false); return; }
        const row = e.target.closest('[data-item]');
        if (row) { sources.get(row.dataset.src)?.open(row.dataset.item); toggle(false); }
    }

    function toggle(on) {
        open = on && visibleItems().length > 1;
        panel.hidden = !open;
        bubble.setAttribute('aria-expanded', String(open));
        if (open) renderPanel();
    }

    function renderPanel() {
        const groups = [];
        for (const [sid, src] of sources) {
            if (!src.visible || !(src.items || []).length) continue;
            groups.push(`<div class="td-group">
                <div class="td-group-head"><i class="bi ${esc(src.icon || 'bi-terminal')}"></i><span>${esc(src.title)}</span>
                  ${src.openAll && src.items.length > 1 ? `<button type="button" class="td-link" data-open-all="${esc(sid)}">Open console</button>` : ''}</div>
                ${src.items.map(it => `<div class="td-item" role="button" tabindex="0" data-src="${esc(sid)}" data-item="${esc(it.id)}">
                    <span class="xc-dot" data-status="${esc(it.status || '')}"></span>
                    <span class="td-item-text"><span class="td-item-label">${esc(it.label)}</span><span class="td-item-sub">${esc(it.sub || '')}</span></span>
                    ${!it.running && src.dismiss ? `<button type="button" class="td-x" data-src="${esc(sid)}" data-dismiss="${esc(it.id)}" title="Dismiss" aria-label="Dismiss ${esc(it.label)}">×</button>` : ''}
                  </div>`).join('')}
              </div>`);
        }
        panel.innerHTML = groups.join('');
        panel.querySelectorAll('.td-item').forEach(r => r.addEventListener('keydown', e => {
            if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); r.click(); }
        }));
    }

    function render() {
        timer = 0;
        ensure();
        const all = visibleItems();
        const running = all.filter(x => x.it.running).length;
        root.hidden = !all.length;
        if (!all.length) { toggle(false); return; }
        root.classList.toggle('td-running', running > 0);
        const failed = all.some(x => ['failed', 'error', 'terminated'].includes(x.it.status));
        root.classList.toggle('td-failed', !running && failed);
        const count = root.querySelector('.td-count');
        count.textContent = running ? String(running) : (failed ? '!' : '✓');
        const icon = root.querySelector('.td-bubble > .bi');
        const kinds = new Set(all.map(x => x.sid));
        icon.className = `bi ${kinds.size === 1 ? (all[0].src.icon || 'bi-terminal') : 'bi-stack'}`;
        const desc = running ? `${running} running task${running === 1 ? '' : 's'}` : `${all.length} finished task${all.length === 1 ? '' : 's'}`;
        bubble.title = all.length === 1 ? `${all[0].it.label} — ${all[0].it.sub || ''}`.trim() : `${desc} — show`;
        bubble.setAttribute('aria-label', all.length === 1 ? `Show ${all[0].it.label}` : `${desc}. Show list`);
        if (open && !panel.contains(document.activeElement)) renderPanel();
    }

    window.TaskDock = {
        set(id, src) {
            sources.set(id, src);
            if (!timer) timer = requestAnimationFrame(render);
        },
        remove(id) { sources.delete(id); if (!timer) timer = requestAnimationFrame(render); },
    };
})();
