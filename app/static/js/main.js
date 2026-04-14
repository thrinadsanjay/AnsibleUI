/**
 * Ansible Playbook Manager - Navigation & Main JavaScript
 * Handles dual-state sidebar, secondary panel, and global functionality
 */

// ============================================================
// Global State
// ============================================================
const AppState = {
    sidebar: {
        state: 'wide',          // 'wide' or 'compact'
        mobileOpen: false
    },
    secondaryPanel: {
        visible: false,
        activePanel: null       // 'playbooks', 'roles', or null
    },
    data: {
        playbooks: [],
        roles: []
    },
    activePage: null,
    activeItem: null
};

// ============================================================
// Initialization
// ============================================================
document.addEventListener('DOMContentLoaded', function() {
    restoreNavigationState();
});

/**
 * Initialize navigation based on current page
 */
function initializeNavigation(activePage, activeItem = '') {
    AppState.activePage = activePage;
    AppState.activeItem = activeItem;
    
    // If on playbook or role page, open the corresponding panel
    if (activePage === 'playbook' || activePage === 'playbooks') {
        openSecondaryPanel('playbooks', false);
        loadPlaybooks();
    } else if (activePage === 'role' || activePage === 'roles') {
        openSecondaryPanel('roles', false);
        loadRoles();
    } else {
        // Preload data for quick access
        loadPlaybooks();
        loadRoles();
    }
    
    // Highlight active panel item
    setTimeout(() => highlightActiveItem(), 100);
}

/**
 * Restore navigation state from localStorage
 */
function restoreNavigationState() {
    const savedState = localStorage.getItem('sidebarState');
    if (savedState === 'compact') {
        setSidebarState('compact', false);
    }
}

/**
 * Save navigation state to localStorage
 */
function saveNavigationState() {
    localStorage.setItem('sidebarState', AppState.sidebar.state);
}

// ============================================================
// Primary Sidebar
// ============================================================

/**
 * Toggle primary sidebar between wide and compact modes
 */
function togglePrimarySidebar() {
    const newState = AppState.sidebar.state === 'wide' ? 'compact' : 'wide';
    setSidebarState(newState, true);
}

/**
 * Set sidebar state
 */
function setSidebarState(state, animate = true) {
    AppState.sidebar.state = state;
    
    const sidebar = document.getElementById('primary-sidebar');
    if (sidebar) {
        sidebar.setAttribute('data-state', state);
    }
    
    saveNavigationState();
}

/**
 * Toggle mobile sidebar
 */
function toggleMobileSidebar() {
    const sidebar = document.getElementById('primary-sidebar');
    const overlay = document.getElementById('mobile-overlay');
    
    if (AppState.sidebar.mobileOpen) {
        sidebar.classList.remove('mobile-open');
        overlay.classList.remove('active');
    } else {
        sidebar.classList.add('mobile-open');
        overlay.classList.add('active');
    }
    
    AppState.sidebar.mobileOpen = !AppState.sidebar.mobileOpen;
}

/**
 * Close mobile sidebar
 */
function closeMobileSidebar() {
    const sidebar = document.getElementById('primary-sidebar');
    const overlay = document.getElementById('mobile-overlay');
    
    sidebar.classList.remove('mobile-open');
    overlay.classList.remove('active');
    AppState.sidebar.mobileOpen = false;
}

// ============================================================
// Secondary Panel
// ============================================================

/**
 * Toggle secondary panel visibility
 */
function toggleSecondaryPanel(event, panelType) {
    event.preventDefault();
    
    if (AppState.secondaryPanel.visible && AppState.secondaryPanel.activePanel === panelType) {
        // Close panel if clicking same item
        closeSecondaryPanel();
    } else {
        // Open or switch panel
        openSecondaryPanel(panelType, true);
    }
}

/**
 * Open secondary panel
 */
function openSecondaryPanel(panelType, collapseMainSidebar = true) {
    const panel = document.getElementById('secondary-panel');
    
    // Hide all panel contents
    document.querySelectorAll('.panel-content').forEach(p => {
        p.style.display = 'none';
    });
    
    // Show selected panel content
    const targetPanel = document.getElementById(`panel-${panelType}`);
    if (targetPanel) {
        targetPanel.style.display = 'flex';
    }
    
    // Update panel visibility
    panel.setAttribute('data-visible', 'true');
    AppState.secondaryPanel.visible = true;
    AppState.secondaryPanel.activePanel = panelType;

    // Do NOT auto-collapse the sidebar — user controls it manually

    // Load data if needed
    if (panelType === 'playbooks' && AppState.data.playbooks.length === 0) {
        loadPlaybooks();
    } else if (panelType === 'roles' && AppState.data.roles.length === 0) {
        loadRoles();
    }
    
    // Update nav link active states
    updateNavActiveStates(panelType);
}

/**
 * Close secondary panel
 */
function closeSecondaryPanel() {
    const panel = document.getElementById('secondary-panel');
    panel.setAttribute('data-visible', 'false');
    
    AppState.secondaryPanel.visible = false;
    AppState.secondaryPanel.activePanel = null;
    
    // Update nav link active states
    updateNavActiveStates(null);
}

/**
 * Close panels and navigate to URL
 */
function closePanelsAndNavigate(event, url) {
    // Don't prevent default - let the link work normally
    closeSecondaryPanel();
    // Sidebar state is preserved — user controls it manually
}

/**
 * Update navigation active states
 */
function updateNavActiveStates(activePanel) {
    // Remove active from panel nav items
    document.querySelectorAll('.nav-link[data-panel]').forEach(link => {
        if (activePanel && link.getAttribute('data-panel') === activePanel) {
            link.classList.add('active');
        } else if (!AppState.activePage || 
                   (AppState.activePage !== 'playbook' && AppState.activePage !== 'role')) {
            link.classList.remove('active');
        }
    });
}

// ============================================================
// Panel Data Loading
// ============================================================

/**
 * Load playbooks into the panel
 */
async function loadPlaybooks() {
    const listEl = document.getElementById('playbooks-list');
    if (!listEl) return;
    
    try {
        const response = await fetch('/api/playbooks');
        const playbooks = await response.json();
        AppState.data.playbooks = playbooks;
        
        renderPanelList('playbooks', playbooks);
    } catch (error) {
        console.error('Error loading playbooks:', error);
        listEl.innerHTML = `
            <li class="panel-item">
                <div class="empty-state">
                    <i class="bi bi-exclamation-circle empty-state-icon"></i>
                    <p class="empty-state-text">Failed to load playbooks</p>
                </div>
            </li>
        `;
    }
}

/**
 * Load roles into the panel
 */
async function loadRoles() {
    const listEl = document.getElementById('roles-list');
    if (!listEl) return;
    
    try {
        const response = await fetch('/api/roles');
        if (!response.ok) {
            throw new Error('Roles API not available');
        }
        const roles = await response.json();
        AppState.data.roles = roles;
        
        renderPanelList('roles', roles);
    } catch (error) {
        console.error('Error loading roles:', error);
        listEl.innerHTML = `
            <li class="panel-item">
                <div class="empty-state">
                    <i class="bi bi-puzzle empty-state-icon"></i>
                    <p class="empty-state-text">No roles found</p>
                </div>
            </li>
        `;
    }
}

/**
 * Render panel list items
 */
function renderPanelList(type, items) {
    const listEl = document.getElementById(`${type}-list`);
    if (!listEl) return;
    
    if (!items || items.length === 0) {
        const emptyIcon = type === 'playbooks' ? 'bi-journal-code' : 'bi-puzzle';
        listEl.innerHTML = `
            <li class="panel-item">
                <div class="empty-state">
                    <i class="bi ${emptyIcon} empty-state-icon"></i>
                    <p class="empty-state-text">No ${type} found</p>
                </div>
            </li>
        `;
        return;
    }
    
    const currentPath = window.location.pathname;
    const icon = type === 'playbooks' ? 'bi-journal-code' : 'bi-puzzle';
    
    // Group items by directory/category
    const grouped = {};
    items.forEach(item => {
        const name = item.name;
        const parts = name.split('/');
        const category = parts.length > 1 ? parts[0] : 'Main';
        if (!grouped[category]) grouped[category] = [];
        grouped[category].push(item);
    });
    
    // Render grouped items
    let html = '';
    const categories = Object.keys(grouped).sort();
    
    categories.forEach(category => {
        // Add category header if more than one category
        if (categories.length > 1) {
            html += `
                <li class="panel-group-header">
                    <i class="bi bi-folder2-open me-2"></i>${escapeHtml(category)}
                </li>
            `;
        }
        
        // Add items in this category
        grouped[category].forEach(item => {
            const name = item.name;
            const displayName = categories.length > 1 && name.includes('/') ? name.split('/').slice(1).join('/') : name;
            const url = type === 'playbooks' 
                ? `/playbook/${encodeURIComponent(name)}`
                : `/role/${encodeURIComponent(name)}`;
            const isActive = currentPath === url;
            const hasSchema = item.has_schema || item.hasSchema;
            const description = item.description || '';
            
            html += `
                <li class="panel-item">
                    <a href="${url}" class="panel-item-link ${isActive ? 'active' : ''} ${hasSchema ? 'has-schema' : ''}"
                       title="${description || name}">
                        <div class="panel-item-icon">
                            <i class="bi ${icon}"></i>
                        </div>
                        <div class="panel-item-info">
                            <div class="panel-item-name">${escapeHtml(displayName)}</div>
                            ${description ? `<div class="panel-item-meta">${escapeHtml(description.substring(0, 40))}${description.length > 40 ? '...' : ''}</div>` : ''}
                        </div>
                        ${hasSchema ? '<span class="panel-item-badge">UI</span>' : ''}
                    </a>
                </li>
            `;
        });
    });
    
    listEl.innerHTML = html;
}

/**
 * Filter panel items based on search
 */
function filterPanelItems(type) {
    const searchInput = document.getElementById(`${type}-search`);
    const listEl = document.getElementById(`${type}-list`);
    
    if (!searchInput || !listEl) return;
    
    const query = searchInput.value.toLowerCase().trim();
    const items = type === 'playbooks' ? AppState.data.playbooks : AppState.data.roles;
    
    if (!query) {
        renderPanelList(type, items);
        return;
    }
    
    const filtered = items.filter(item => 
        item.name.toLowerCase().includes(query) ||
        (item.description && item.description.toLowerCase().includes(query))
    );
    
    renderPanelList(type, filtered);
}

/**
 * Refresh playbooks
 */
async function refreshPlaybooks() {
    try {
        await fetch('/api/playbooks/refresh');
        await loadPlaybooks();
        showToast('Playbooks refreshed', 'success');
    } catch (error) {
        console.error('Error refreshing playbooks:', error);
        showToast('Failed to refresh playbooks', 'error');
    }
}

/**
 * Refresh roles
 */
async function refreshRoles() {
    try {
        await fetch('/api/roles/refresh');
        await loadRoles();
        showToast('Roles refreshed', 'success');
    } catch (error) {
        console.error('Error refreshing roles:', error);
        showToast('Failed to refresh roles', 'error');
    }
}

/**
 * Highlight active item in panel
 */
function highlightActiveItem() {
    const currentPath = window.location.pathname;
    document.querySelectorAll('.panel-item-link').forEach(link => {
        if (link.getAttribute('href') === currentPath) {
            link.classList.add('active');
        }
    });
}

// ============================================================
// Utility Functions
// ============================================================

/**
 * Escape HTML entities
 */
function escapeHtml(text) {
    if (!text) return '';
    const div = document.createElement('div');
    div.textContent = text;
    return div.innerHTML;
}

/**
 * Show loading overlay
 */
function showLoading(message = 'Loading...') {
    const overlay = document.getElementById('loading-overlay');
    const messageEl = document.getElementById('loading-message');
    
    if (overlay) {
        if (messageEl) messageEl.textContent = message;
        overlay.style.display = 'flex';
    }
}

/**
 * Hide loading overlay
 */
function hideLoading() {
    const overlay = document.getElementById('loading-overlay');
    if (overlay) {
        overlay.style.display = 'none';
    }
}

/**
 * Show toast notification
 */
function showToast(message, type = 'info') {
    const toastEl = document.getElementById('notification-toast');
    if (!toastEl) return;
    
    const toastTitle = document.getElementById('toast-title');
    const toastBody = document.getElementById('toast-body');
    const toastIcon = document.getElementById('toast-icon');
    
    toastBody.textContent = message;
    
    switch (type) {
        case 'success':
            toastIcon.className = 'bi bi-check-circle-fill me-2 text-success';
            toastTitle.textContent = 'Success';
            break;
        case 'error':
            toastIcon.className = 'bi bi-x-circle-fill me-2 text-danger';
            toastTitle.textContent = 'Error';
            break;
        case 'warning':
            toastIcon.className = 'bi bi-exclamation-triangle-fill me-2 text-warning';
            toastTitle.textContent = 'Warning';
            break;
        default:
            toastIcon.className = 'bi bi-info-circle-fill me-2 text-info';
            toastTitle.textContent = 'Info';
    }
    
    const toast = new bootstrap.Toast(toastEl, { autohide: true, delay: 4000 });
    toast.show();
}

/**
 * Format date string
 */
function formatDate(isoString) {
    if (!isoString) return '-';
    const date = new Date(isoString);
    return date.toLocaleString();
}

/**
 * Format duration
 */
function formatDuration(seconds) {
    if (!seconds) return '-';
    if (seconds < 60) return seconds.toFixed(1) + 's';
    const minutes = Math.floor(seconds / 60);
    const secs = (seconds % 60).toFixed(0);
    return `${minutes}m ${secs}s`;
}

/**
 * Get status badge class
 */
function getStatusBadgeClass(status) {
    switch (status) {
        case 'success': return 'bg-success';
        case 'failed': return 'bg-danger';
        case 'running': return 'bg-warning';
        case 'pending': return 'bg-secondary';
        case 'cancelled': return 'bg-dark';
        default: return 'bg-secondary';
    }
}

/**
 * Copy text to clipboard
 */
async function copyToClipboard(text) {
    try {
        await navigator.clipboard.writeText(text);
        showToast('Copied to clipboard', 'success');
    } catch (error) {
        console.error('Failed to copy:', error);
        showToast('Failed to copy to clipboard', 'error');
    }
}

/**
 * Debounce function
 */
function debounce(func, wait) {
    let timeout;
    return function executedFunction(...args) {
        const later = () => {
            clearTimeout(timeout);
            func(...args);
        };
        clearTimeout(timeout);
        timeout = setTimeout(later, wait);
    };
}

/**
 * API helper function
 */
async function api(endpoint, options = {}) {
    const defaultOptions = {
        headers: {
            'Content-Type': 'application/json',
        },
    };
    
    const mergedOptions = {
        ...defaultOptions,
        ...options,
        headers: {
            ...defaultOptions.headers,
            ...options.headers,
        },
    };
    
    if (mergedOptions.body && typeof mergedOptions.body === 'object') {
        mergedOptions.body = JSON.stringify(mergedOptions.body);
    }
    
    const response = await fetch(endpoint, mergedOptions);
    
    if (!response.ok) {
        const error = await response.json().catch(() => ({ detail: 'Unknown error' }));
        throw new Error(error.detail || 'Request failed');
    }
    
    return response.json();
}

// ============================================================
// Legacy Support (for existing templates)
// ============================================================

/**
 * Legacy: Toggle sidebar (maps to new function)
 */
function toggleSidebar() {
    togglePrimarySidebar();
}

/**
 * Legacy: Load playbooks sidebar (maps to new function)
 */
async function loadPlaybooksSidebar() {
    await loadPlaybooks();
}
