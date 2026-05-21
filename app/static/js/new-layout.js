// ============================================================
// New Layout JavaScript - Enhanced
// ============================================================

const AppState = {
    sidebar: {
        state: 'expanded',
        mobileOpen: false
    },
    view: 'playbooks', // 'playbooks' or 'roles'
    grouping: 'application', // 'application', 'tags', 'type', 'team'
    filter: 'all', // 'all', 'recent', 'favorites'
    theme: 'light', // 'light' or 'dark'
    data: {
        apps: [],
        playbooks: [],
        roles: [],
        favorites: {
            playbooks: [],
            roles: []
        },
        recent: []
    },
    activePage: '',
    activeItem: ''
};

// ============================================================
// Initialization
// ============================================================

document.addEventListener('DOMContentLoaded', function() {
    initializeLayout();
    initializeTheme();
    loadInitialData();
    restoreSidebarState();
    pollApprovalCount();
    setupKeyboardShortcuts();
});

function initializeLayout() {
    const activePage = document.body.dataset.activePage || '';
    const activeItem = document.body.dataset.activeItem || '';
    AppState.activePage = activePage;
    AppState.activeItem = activeItem;
}

function initializeTheme() {
    const savedTheme = localStorage.getItem('theme') || 'light';
    setTheme(savedTheme, false);
}

async function loadInitialData() {
    await Promise.all([
        loadApplications(),
        loadRoles(),
        loadFavorites(),
        loadRecent()
    ]);
}

function setupKeyboardShortcuts() {
    document.addEventListener('keydown', function(e) {
        // Ctrl+K for search
        if ((e.ctrlKey || e.metaKey) && e.key === 'k') {
            e.preventDefault();
            document.getElementById('globalSearchTop').focus();
        }
    });
}

if (typeof window.showToast !== 'function') {
    window.showToast = function(message, type = 'info') {
        const toastEl = document.getElementById('notification-toast');
        if (!toastEl) {
            return;
        }

        const toastTitle = document.getElementById('toast-title');
        const toastBody = document.getElementById('toast-body');
        const toastIcon = document.getElementById('toast-icon');

        if (toastBody) {
            toastBody.textContent = message;
        }

        if (toastTitle && toastIcon) {
            if (type === 'success') {
                toastIcon.className = 'bi bi-check-circle-fill me-2 text-success';
                toastTitle.textContent = 'Success';
            } else if (type === 'error') {
                toastIcon.className = 'bi bi-x-circle-fill me-2 text-danger';
                toastTitle.textContent = 'Error';
            } else if (type === 'warning') {
                toastIcon.className = 'bi bi-exclamation-triangle-fill me-2 text-warning';
                toastTitle.textContent = 'Warning';
            } else {
                toastIcon.className = 'bi bi-info-circle-fill me-2 text-info';
                toastTitle.textContent = 'Info';
            }
        }

        bootstrap.Toast.getOrCreateInstance(toastEl, { autohide: true, delay: 4000 }).show();
    };
}

if (typeof window.showLoading !== 'function') {
    window.showLoading = function(message = 'Loading...') {
        const overlay = document.getElementById('loading-overlay');
        const messageEl = document.getElementById('loading-message');
        if (!overlay) {
            return;
        }
        if (messageEl) {
            messageEl.textContent = message;
        }
        overlay.style.display = 'flex';
    };
}

if (typeof window.hideLoading !== 'function') {
    window.hideLoading = function() {
        const overlay = document.getElementById('loading-overlay');
        if (overlay) {
            overlay.style.display = 'none';
        }
    };
}

// ============================================================
// Global Dialog Helpers
// ============================================================

function showActionDialog({ title = 'Completed', message = '', okText = 'OK', closeText = 'Close', onOk = null }) {
    const modalEl = document.getElementById('actionAckModal');
    if (!modalEl) {
        if (typeof onOk === 'function') onOk();
        return;
    }

    document.getElementById('actionAckTitle').textContent = title;
    document.getElementById('actionAckBody').innerHTML = message;
    document.getElementById('actionAckOkBtn').textContent = okText;
    document.getElementById('actionAckCloseBtn').textContent = closeText;

    const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
    const okBtn = document.getElementById('actionAckOkBtn');

    okBtn.onclick = () => {
        modal.hide();
        if (typeof onOk === 'function') onOk();
    };

    modal.show();
}

function showConfirmDialog({ title = 'Please Confirm', message = '', yesText = 'Yes', cancelText = 'Cancel', onYes = null }) {
    const modalEl = document.getElementById('actionConfirmModal');
    if (!modalEl) {
        const answer = window.confirm(message || title);
        if (answer && typeof onYes === 'function') onYes();
        return;
    }

    document.getElementById('actionConfirmTitle').textContent = title;
    document.getElementById('actionConfirmBody').innerHTML = message;
    document.getElementById('actionConfirmYesBtn').textContent = yesText;
    document.getElementById('actionConfirmCancelBtn').textContent = cancelText;

    const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
    const yesBtn = document.getElementById('actionConfirmYesBtn');

    yesBtn.onclick = () => {
        modal.hide();
        if (typeof onYes === 'function') onYes();
    };

    modal.show();
}

async function forceScanPlaybooks() {
    showLoading('Scanning playbooks, roles, and inventory...');
    try {
        const response = await fetch('/api/settings/scan', { method: 'POST' });
        const result = await response.json();

        if (!response.ok || !result.success) {
            const msg = result.detail || result.message || 'Scan failed';
            showActionDialog({ title: 'Scan Failed', message: msg, okText: 'OK' });
            return;
        }

        if (typeof loadApplications === 'function') await loadApplications();
        if (typeof loadRoles === 'function') await loadRoles();

        showActionDialog({
            title: 'Scan Completed',
            message: `Mode: <strong>${result.mode}</strong><br>Playbooks: <strong>${result.playbooks_found}</strong><br>Roles: <strong>${result.roles_found}</strong><br>Hosts: <strong>${result.hosts_found}</strong>`,
            okText: 'OK'
        });
    } catch (error) {
        showActionDialog({ title: 'Scan Error', message: error.message || 'Failed to scan', okText: 'OK' });
    } finally {
        hideLoading();
    }
}

// ============================================================
// Theme Toggle
// ============================================================

function setTheme(theme, save = true) {
    AppState.theme = theme;
    document.documentElement.setAttribute('data-theme', theme);
    
    // Update theme buttons
    document.querySelectorAll('.theme-btn').forEach(btn => {
        const btnTheme = btn.getAttribute('data-theme');
        if (btnTheme === theme) {
            btn.classList.add('active');
        } else {
            btn.classList.remove('active');
        }
    });
    
    if (save) {
        localStorage.setItem('theme', theme);
        logAction('theme_changed', { 
            theme, 
            timestamp: new Date().toISOString(),
            user: document.querySelector('.user-name')?.textContent || 'unknown'
        });
    }
}

// ============================================================
// View Switching (Playbooks/Roles)
// ============================================================

function switchView(view) {
    AppState.view = view;
    
    // Update view tabs
    document.querySelectorAll('.view-tab').forEach(tab => {
        if (tab.getAttribute('data-view') === view) {
            tab.classList.add('active');
        } else {
            tab.classList.remove('active');
        }
    });
    
    // Update sidebar attribute
    document.getElementById('leftSidebar').setAttribute('data-active-view', view);
    
    // Show/hide sidebar content
    document.getElementById('sidebar-playbooks').style.display = view === 'playbooks' ? 'block' : 'none';
    document.getElementById('sidebar-roles').style.display = view === 'roles' ? 'block' : 'none';
    
    logAction('view_switched', { 
        view, 
        timestamp: new Date().toISOString() 
    });
}

// ============================================================
// Grouping Mode Switching
// ============================================================

function switchGrouping(mode) {
    AppState.grouping = mode;
    
    // Update dropdown selection
    const select = document.getElementById('groupingSelect');
    if (select) {
        select.value = mode;
    }
    
    // Reload applications with new grouping
    loadApplications();
    
    logAction('grouping_changed', { mode, timestamp: new Date().toISOString() });
}

// ============================================================
// Filter Items
// ============================================================

function filterItems(filter) {
    AppState.filter = filter;
    
    // Update filter chips
    document.querySelectorAll('.filter-chip').forEach(chip => {
        if (chip.getAttribute('data-filter') === filter) {
            chip.classList.add('active');
        } else {
            chip.classList.remove('active');
        }
    });
    
    // Apply filter
    applyFilter();
    
    logAction('filter_changed', { filter });
}

function applyFilter() {
    const listId = AppState.view === 'playbooks' ? 'applications-list' : 'roles-list';
    const items = document.querySelectorAll(`#${listId} .menu-item`);
    
    items.forEach(item => {
        const itemName = item.getAttribute('data-name');
        if (!itemName) return;
        
        let show = true;
        
        if (AppState.filter === 'recent') {
            show = isRecentItem(AppState.view, itemName);
        } else if (AppState.filter === 'favorites') {
            show = isFavoriteItem(AppState.view, itemName);
        }
        
        item.style.display = show ? 'flex' : 'none';
    });
}

function isRecentItem(type, name) {
    return AppState.data.recent.some(item => item.type === type && item.name === name);
}

function isFavoriteItem(type, name) {
    if (type === 'playbook' || type === 'playbooks') {
        return AppState.data.favorites.playbooks.includes(name);
    } else if (type === 'role' || type === 'roles') {
        return AppState.data.favorites.roles.includes(name);
    }
    return false;
}

// ============================================================
// Sidebar Toggle
// ============================================================

function toggleSidebar() {
    const sidebar = document.getElementById('leftSidebar');
    const currentState = sidebar.getAttribute('data-state');
    const newState = currentState === 'expanded' ? 'collapsed' : 'expanded';
    
    sidebar.setAttribute('data-state', newState);
    AppState.sidebar.state = newState;
    
    localStorage.setItem('sidebarState', newState);
    logAction('sidebar_toggled', { state: newState });
}

function restoreSidebarState() {
    const savedState = localStorage.getItem('sidebarState');
    if (savedState === 'collapsed') {
        const sidebar = document.getElementById('leftSidebar');
        sidebar.setAttribute('data-state', 'collapsed');
        AppState.sidebar.state = 'collapsed';
    }
}

// ============================================================
// Load Applications
// ============================================================

async function loadApplications() {
    const container = document.getElementById('applications-list');
    if (!container) return;
    
    try {
        const response = await fetch('/api/rbac/apps');
        const data = await response.json();
        const apps = data.apps || [];
        AppState.data.apps = apps;
        
        // Fetch playbooks
        const playbooksResponse = await fetch('/api/playbooks');
        const playbooks = await playbooksResponse.json();
        AppState.data.playbooks = playbooks;
        
        // Group playbooks based on current grouping mode
        const grouped = groupPlaybooks(playbooks, apps);
        
        // Render
        renderGroupedPlaybooks(grouped, container);
        
    } catch (error) {
        console.error('Error loading applications:', error);
        container.innerHTML = '<li class="loading-item text-danger"><i class="bi bi-exclamation-circle me-2"></i>Error loading</li>';
    }
}

function groupPlaybooks(playbooks, apps) {
    const groups = {};
    
    if (AppState.grouping === 'application') {
        // Group by application
        apps.forEach(app => {
            groups[app.name] = {
                id: app.id,
                icon: app.icon || 'bi-app',
                color: app.color || '#667eea',
                playbooks: []
            };
        });
        
        playbooks.forEach(p => {
            const app = apps.find(a => a.id === p.app_id);
            const groupName = app ? app.name : 'Uncategorized';
            
            if (!groups[groupName]) {
                groups[groupName] = {
                    id: null,
                    icon: 'bi-folder',
                    color: '#94a3b8',
                    playbooks: []
                };
            }
            
            groups[groupName].playbooks.push(p);
        });
    } else if (AppState.grouping === 'type') {
        // Group by type (auto-detect from name)
        playbooks.forEach(p => {
            const type = detectType(p.name);
            if (!groups[type]) {
                groups[type] = {
                    icon: getTypeIcon(type),
                    color: getTypeColor(type),
                    playbooks: []
                };
            }
            groups[type].playbooks.push(p);
        });
    } else if (AppState.grouping === 'team') {
        // Group by team (extract from name)
        playbooks.forEach(p => {
            const team = extractTeam(p.name);
            if (!groups[team]) {
                groups[team] = {
                    icon: 'bi-people',
                    color: '#6366f1',
                    playbooks: []
                };
            }
            groups[team].playbooks.push(p);
        });
    } else if (AppState.grouping === 'tags') {
        // Group by tags (if available)
        playbooks.forEach(p => {
            const tags = p.tags || ['Untagged'];
            tags.forEach(tag => {
                if (!groups[tag]) {
                    groups[tag] = {
                        icon: 'bi-tag',
                        color: '#8b5cf6',
                        playbooks: []
                    };
                }
                if (!groups[tag].playbooks.find(pb => pb.name === p.name)) {
                    groups[tag].playbooks.push(p);
                }
            });
        });
    }
    
    return groups;
}

function detectType(name) {
    const lower = name.toLowerCase();
    if (lower.includes('deploy')) return 'Deployment';
    if (lower.includes('backup')) return 'Backup';
    if (lower.includes('config') || lower.includes('setup')) return 'Configuration';
    if (lower.includes('monitor')) return 'Monitoring';
    if (lower.includes('security') || lower.includes('audit')) return 'Security';
    return 'Other';
}

function getTypeIcon(type) {
    const icons = {
        'Deployment': 'bi-rocket',
        'Backup': 'bi-archive',
        'Configuration': 'bi-gear',
        'Monitoring': 'bi-activity',
        'Security': 'bi-shield-check',
        'Other': 'bi-file-code'
    };
    return icons[type] || 'bi-file-code';
}

function getTypeColor(type) {
    const colors = {
        'Deployment': '#10b981',
        'Backup': '#f59e0b',
        'Configuration': '#3b82f6',
        'Monitoring': '#8b5cf6',
        'Security': '#ef4444',
        'Other': '#6b7280'
    };
    return colors[type] || '#6b7280';
}

function extractTeam(name) {
    // Extract team from naming pattern like "IAM_create_user" -> "IAM"
    const match = name.match(/^([A-Z]+)_/);
    return match ? match[1] : 'General';
}

function renderGroupedPlaybooks(groups, container) {
    let html = '';
    
    Object.keys(groups).forEach(groupName => {
        const group = groups[groupName];
        const groupId = groupName.replace(/\s+/g, '-').toLowerCase();
        
        html += `
            <li>
                <div class="menu-item collapsible" onclick="toggleGroup(event, '${groupId}')">
                    <i class="bi ${group.icon}" style="color: ${group.color}"></i>
                    <span class="item-text">${groupName}</span>
                    <span class="item-badge">${group.playbooks.length}</span>
                    <i class="bi bi-chevron-down section-arrow"></i>
                </div>
                <ul class="sidebar-menu" id="group-${groupId}" style="display: none;">
                    ${group.playbooks.map(p => `
                        <li>
                            <a href="/playbook/${p.name}" class="menu-item menu-item-nested ${AppState.activeItem === p.name ? 'active' : ''}" 
                               data-name="${p.name}"
                               onclick="navigate(event, '/playbook/${p.name}')">
                                <i class="bi bi-play-circle"></i>
                                <span class="item-text">${p.name}</span>
                                <button class="favorite-btn ${isFavoritePlaybook(p.name) ? 'active' : ''}" 
                                        onclick="toggleFavorite(event, 'playbook', '${p.name}')" 
                                        title="Favorite">
                                    <i class="bi ${isFavoritePlaybook(p.name) ? 'bi-star-fill' : 'bi-star'}"></i>
                                </button>
                            </a>
                        </li>
                    `).join('')}
                </ul>
            </li>
        `;
    });
    
    container.innerHTML = html || '<li class="loading-item"><i class="bi bi-inbox me-2"></i>No playbooks found</li>';
    
    // Auto-expand if on a playbook page
    if (AppState.activePage === 'playbook' && AppState.activeItem) {
        setTimeout(() => {
            const activeItem = container.querySelector('.menu-item.active');
            if (activeItem) {
                const parent = activeItem.closest('ul[id^="group-"]');
                if (parent) {
                    const groupHeader = container.querySelector(`[onclick*="${parent.id}"]`);
                    if (groupHeader) {
                        groupHeader.click();
                    }
                }
            }
        }, 100);
    }
}

function toggleGroup(event, groupId) {
    event.preventDefault();
    event.stopPropagation();
    
    const header = event.currentTarget;
    const list = document.getElementById(`group-${groupId}`);
    
    if (!list) return;
    
    const isOpen = list.style.display !== 'none';
    
    if (isOpen) {
        list.style.display = 'none';
        header.classList.remove('open');
    } else {
        list.style.display = 'block';
        header.classList.add('open');
    }
}

// ============================================================
// Load Roles
// ============================================================

async function loadRoles() {
    const container = document.getElementById('roles-list');
    if (!container) return;
    
    try {
        const response = await fetch('/api/roles');
        const roles = await response.json();
        AppState.data.roles = roles;
        
        if (roles.length === 0) {
            container.innerHTML = '<li class="loading-item"><i class="bi bi-inbox me-2"></i>No roles found</li>';
            return;
        }
        
        const html = roles.map(role => `
            <li>
                <a href="/role/${role.name}" class="menu-item ${AppState.activeItem === role.name ? 'active' : ''}" 
                   onclick="navigate(event, '/role/${role.name}')">
                    <i class="bi bi-puzzle"></i>
                    <span class="item-text">${role.name}</span>
                    <button class="favorite-btn ${isFavoriteRole(role.name) ? 'active' : ''}" 
                            onclick="toggleFavorite(event, 'role', '${role.name}')" 
                            title="Favorite">
                        <i class="bi ${isFavoriteRole(role.name) ? 'bi-star-fill' : 'bi-star'}"></i>
                    </button>
                </a>
            </li>
        `).join('');
        
        container.innerHTML = html;
        
    } catch (error) {
        console.error('Error loading roles:', error);
        container.innerHTML = '<li class="loading-item text-danger"><i class="bi bi-exclamation-circle me-2"></i>Error loading roles</li>';
    }
}

// ============================================================
// Favorites System
// ============================================================

async function loadFavorites() {
    try {
        const favorites = JSON.parse(localStorage.getItem('favorites') || '{"playbooks":[],"roles":[]}');
        AppState.data.favorites = favorites;
    } catch (error) {
        console.error('Error loading favorites:', error);
        AppState.data.favorites = { playbooks: [], roles: [] };
    }
}

function isFavoritePlaybook(name) {
    return AppState.data.favorites.playbooks?.includes(name) || false;
}

function isFavoriteRole(name) {
    return AppState.data.favorites.roles?.includes(name) || false;
}

async function toggleFavorite(event, type, name) {
    event.preventDefault();
    event.stopPropagation();
    
    const btn = event.currentTarget;
    const icon = btn.querySelector('i');
    
    if (type === 'playbook') {
        const index = AppState.data.favorites.playbooks.indexOf(name);
        if (index > -1) {
            AppState.data.favorites.playbooks.splice(index, 1);
            btn.classList.remove('active');
            icon.className = 'bi bi-star';
        } else {
            AppState.data.favorites.playbooks.push(name);
            btn.classList.add('active');
            icon.className = 'bi bi-star-fill';
        }
    } else if (type === 'role') {
        const index = AppState.data.favorites.roles.indexOf(name);
        if (index > -1) {
            AppState.data.favorites.roles.splice(index, 1);
            btn.classList.remove('active');
            icon.className = 'bi bi-star';
        } else {
            AppState.data.favorites.roles.push(name);
            btn.classList.add('active');
            icon.className = 'bi bi-star-fill';
        }
    }
    
    // Save to localStorage
    localStorage.setItem('favorites', JSON.stringify(AppState.data.favorites));
}

// ============================================================
// Recent Items
// ============================================================

async function loadRecent() {
    try {
        const recent = JSON.parse(localStorage.getItem('recent') || '[]');
        AppState.data.recent = recent.slice(0, 10); // Keep last 10
    } catch (error) {
        console.error('Error loading recent:', error);
        AppState.data.recent = [];
    }
}

function trackRecent(type, name) {
    const item = { type, name, timestamp: Date.now() };
    
    // Remove if already exists
    AppState.data.recent = AppState.data.recent.filter(i => !(i.type === type && i.name === name));
    
    // Add to front
    AppState.data.recent.unshift(item);
    
    // Keep only 10
    AppState.data.recent = AppState.data.recent.slice(0, 10);
    
    // Save
    localStorage.setItem('recent', JSON.stringify(AppState.data.recent));
    
    logAction('recent_item_tracked', { type, name });
}

// ============================================================
// Application Management
// ============================================================

function showAddApplicationModal() {
    const modal = new bootstrap.Modal(document.getElementById('addApplicationModal'));
    const form = document.getElementById('addApplicationForm');
    
    if (form) {
        form.reset();
    }
    
    modal.show();
    logAction('application_modal_opened');
}

async function createApplication() {
    const name = document.getElementById('app-name')?.value;
    const description = document.getElementById('app-description')?.value;
    const icon = document.getElementById('app-icon')?.value;
    const color = document.getElementById('app-color')?.value;
    
    if (!name) {
        showError('add-app-error', 'Application name is required');
        return;
    }
    
    try {
        const response = await fetch('/api/rbac/apps', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                name: name,
                display_name: name,
                description: description || '',
                icon: icon || 'bi-app',
                color: color || '#667eea'
            })
        });
        
        const data = await response.json();
        
        if (response.ok) {
            if (typeof showActionDialog === 'function') {
                showActionDialog({
                    title: 'Application Added',
                    message: `Application <strong>${name}</strong> created successfully.`,
                    okText: 'OK'
                });
            } else {
                showToast('Application created successfully', 'success');
            }
            const modalEl = document.getElementById('addApplicationModal');
            const modal = bootstrap.Modal.getInstance(modalEl);
            if (modal) modal.hide();
            
            loadApplications();
            
            logAction('application_created', { 
                name, 
                description, 
                icon, 
                color,
                success: true
            });
        } else {
            showError('add-app-error', data.detail || 'Failed to create application');
            logAction('application_create_failed', { name, error: data.detail });
        }
    } catch (error) {
        console.error('Error creating application:', error);
        showError('add-app-error', 'Failed to create application');
        logAction('application_create_error', { name, error: error.message });
    }
}

function showAddRoleModal() {
    const modal = bootstrap.Modal.getInstance(document.getElementById('createRoleModal'));
    if (modal) {
        modal.show();
        logAction('role_modal_opened');
    }
}

// ============================================================
// Views
// ============================================================

function showView(event, viewType) {
    event.preventDefault();
    
    // TODO: Implement view filtering
    console.log('Show view:', viewType);
}

// ============================================================
// Global Search
// ============================================================

function performGlobalSearch(query) {
    const clearBtn = document.querySelector('.search-clear');
    
    if (query.trim()) {
        clearBtn.style.display = 'flex';
        // TODO: Filter sidebar items
        console.log('Search:', query);
    } else {
        clearBtn.style.display = 'none';
        // TODO: Clear filter
    }
}

function clearGlobalSearch() {
    const input = document.getElementById('globalSearch');
    input.value = '';
    document.querySelector('.search-clear').style.display = 'none';
    // TODO: Clear filter
}

// ============================================================
// Navigation
// ============================================================

function navigate(event, url) {
    event.preventDefault();
    window.location.href = url;
}

function navigateHome(event) {
    navigate(event, '/');
}

// ============================================================
// Approval Count Polling
// ============================================================

async function pollApprovalCount() {
    try {
        const response = await fetch('/api/approvals/count');
        const data = await response.json();
        const count = data.pending || 0;
        
        const badge = document.getElementById('approval-count');
        if (badge) {
            if (count > 0) {
                badge.textContent = count;
                badge.style.display = '';
            } else {
                badge.style.display = 'none';
            }
        }
    } catch (error) {
        console.error('Error polling approval count:', error);
    }
    
    // Poll every 30 seconds
    setTimeout(pollApprovalCount, 30000);
}

// ============================================================
// Mobile
// ============================================================

function logAction(action, data = {}) {
    const logEntry = {
        action,
        ...data,
        timestamp: data.timestamp || new Date().toISOString(),
        user: data.user || document.querySelector('.user-name')?.textContent || 'unknown',
        userAgent: navigator.userAgent,
        page: window.location.pathname
    };
    
    // Console logging for development
    console.log('[Action]', logEntry);
    
    // Store in localStorage for offline tracking
    try {
        const logs = JSON.parse(localStorage.getItem('actionLogs') || '[]');
        logs.push(logEntry);
        
        // Keep only last 100 entries
        if (logs.length > 100) {
            logs.shift();
        }
        
        localStorage.setItem('actionLogs', JSON.stringify(logs));
    } catch (error) {
        console.error('Failed to store action log:', error);
    }
    
    // TODO: Send to backend logging API
    // Uncomment when backend endpoint is ready
    /*
    fetch('/api/logs/actions', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(logEntry)
    }).catch(err => console.error('Failed to send log to backend:', err));
    */
}

// Mobile Sidebar
function toggleMobileSidebar() {
    const sidebar = document.getElementById('leftSidebar');
    sidebar.classList.toggle('mobile-open');
    AppState.sidebar.mobileOpen = !AppState.sidebar.mobileOpen;
    
    logAction('mobile_sidebar_toggled', { 
        open: AppState.sidebar.mobileOpen 
    });
}
