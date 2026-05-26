/**
 * Playbook Metadata - Load and display comprehensive playbook information
 */

let metadataData = null;
let classificationState = {
    apps: [],
    selectedApp: null,
    tags: []
};

/**
 * Load playbook metadata
 */
async function loadMetadata() {
    try {
        const response = await fetch(`/api/playbooks/${encodeURIComponent(PLAYBOOK_NAME)}/metadata`);
        
        if (!response.ok) {
            console.error('Failed to load metadata');
            return;
        }
        
        metadataData = await response.json();
        displayMetadata(metadataData);
        
        // Show metadata panel
        document.getElementById('metadata-panel').style.display = '';
        
    } catch (error) {
        console.error('Error loading metadata:', error);
    }
}

async function loadClassificationEditor() {
    const appSelect = document.getElementById('meta-app-select');
    const tagsInput = document.getElementById('meta-custom-tags');
    const statusEl = document.getElementById('meta-classification-status');

    if (!appSelect || !tagsInput || !statusEl) return;

    try {
        const [appsResponse, classificationResponse] = await Promise.all([
            fetch('/api/rbac/apps'),
            fetch(`/api/rbac/playbooks/${encodeURIComponent(PLAYBOOK_NAME)}/classification`)
        ]);

        if (!appsResponse.ok || !classificationResponse.ok) {
            throw new Error('Failed to load classification data');
        }

        const appsPayload = await appsResponse.json();
        const classificationPayload = await classificationResponse.json();

        classificationState.apps = Array.isArray(appsPayload.apps) ? appsPayload.apps : [];
        classificationState.selectedApp = classificationPayload?.app?.name || 'default';
        classificationState.tags = Array.isArray(classificationPayload?.tags) ? classificationPayload.tags : [];

        // If apps list is empty for this user, still show the current assignment.
        if (classificationState.apps.length === 0) {
            const fallbackAppName = classificationState.selectedApp || 'default';
            const fallbackDisplay = classificationPayload?.app?.display_name || fallbackAppName;
            classificationState.apps = [{
                name: fallbackAppName,
                display_name: fallbackDisplay
            }];
            statusEl.textContent = 'Limited application list for this user';
        }

        appSelect.innerHTML = classificationState.apps.map(app =>
            `<option value="${escapeHtmlAttr(app.name)}">${escapeHtml(app.display_name || app.name)}</option>`
        ).join('');

        appSelect.value = classificationState.selectedApp;
        tagsInput.value = classificationState.tags.join(', ');
        statusEl.textContent = 'Classification loaded';
    } catch (error) {
        console.error('Error loading classification editor:', error);
        statusEl.textContent = 'Failed to load classification controls';
    }
}

async function savePlaybookClassification() {
    const appSelect = document.getElementById('meta-app-select');
    const tagsInput = document.getElementById('meta-custom-tags');
    const statusEl = document.getElementById('meta-classification-status');

    if (!appSelect || !tagsInput || !statusEl) return;

    const selectedApp = appSelect.value;
    const tags = tagsInput.value
        .split(',')
        .map(tag => tag.trim())
        .filter(tag => tag.length > 0);

    statusEl.textContent = 'Saving...';

    try {
        const [assignResponse, tagsResponse] = await Promise.all([
            fetch('/api/rbac/playbooks/assign-app', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                credentials: 'same-origin',
                body: JSON.stringify({
                    app_name: selectedApp,
                    playbook_names: [PLAYBOOK_NAME]
                })
            }),
            fetch(`/api/rbac/playbooks/${encodeURIComponent(PLAYBOOK_NAME)}/tags`, {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                credentials: 'same-origin',
                body: JSON.stringify({ tags })
            })
        ]);

        // Check for session expiry — server returns 401 JSON for API routes
        if (assignResponse.status === 401 || tagsResponse.status === 401) {
            statusEl.textContent = 'Session expired — please reload and log in again';
            return;
        }
        if (!assignResponse.ok || !tagsResponse.ok) {
            const errText = await (assignResponse.ok ? tagsResponse : assignResponse).text();
            throw new Error('Failed to save classification: ' + errText);
        }
        // Validate response is JSON (guards against redirect-to-login returning HTML)
        const assignContentType = assignResponse.headers.get('content-type') || '';
        if (!assignContentType.includes('application/json')) {
            throw new Error('Unexpected response — session may have expired');
        }

        statusEl.textContent = 'Saved';
        if (typeof window.showToast === 'function') {
            window.showToast('Playbook classification updated', 'success');
        }
    } catch (error) {
        console.error('Error saving classification:', error);
        statusEl.textContent = 'Failed to save';
        if (typeof window.showToast === 'function') {
            window.showToast('Failed to update playbook classification', 'error');
        }
    }
}

/**
 * Display metadata in the UI
 */
function displayMetadata(data) {
    // Basic Info
    document.getElementById('meta-last-modified').textContent = formatDateTime(data.last_modified);
    document.getElementById('meta-file-size').textContent = formatFileSize(data.file_size);
    document.getElementById('meta-task-count').textContent = data.task_count;
    
    // Variables Summary
    document.getElementById('meta-var-total').textContent = data.variables.total;
    document.getElementById('meta-var-mapped').textContent = data.variables.schema_mapped;
    document.getElementById('meta-var-unmapped').innerHTML = data.variables.unmapped > 0 
        ? `<span class="text-warning">${data.variables.unmapped}</span>` 
        : data.variables.unmapped;
    
    // Variable sources breakdown
    const sourcesDiv = document.getElementById('meta-var-sources');
    if (Object.keys(data.variables.by_source).length > 0) {
        const sourcesHTML = Object.entries(data.variables.by_source).map(([source, count]) => {
            const badge = getSourceBadgeForDisplay(source);
            return `<div class="small mb-1">${badge}: <strong>${count}</strong></div>`;
        }).join('');
        sourcesDiv.innerHTML = sourcesHTML;
    } else {
        sourcesDiv.innerHTML = '';
    }
    
    // Roles
    const rolesDiv = document.getElementById('meta-roles-list');
    if (data.roles && data.roles.length > 0) {
        rolesDiv.innerHTML = data.roles.map(role => 
            `<a href="/role/${encodeURIComponent(role)}" class="badge bg-info text-decoration-none me-1 mb-1">${role}</a>`
        ).join('');
    } else {
        rolesDiv.innerHTML = '<span class="text-muted small">No roles detected</span>';
    }
    
    // Tags
    const tagsDiv = document.getElementById('meta-tags-list');
    if (data.tags && data.tags.length > 0) {
        tagsDiv.innerHTML = data.tags.map(tag => 
            `<span class="badge bg-secondary me-1 mb-1">${tag}</span>`
        ).join('');
    } else {
        tagsDiv.innerHTML = '<span class="text-muted small">No tags detected</span>';
    }
    
    // Warnings
    if (data.warnings && data.warnings.length > 0) {
        document.getElementById('meta-warnings-section').style.display = '';
        const warningsDiv = document.getElementById('meta-warnings-list');
        warningsDiv.innerHTML = data.warnings.map(warning => {
            const icon = warning.type === 'risky_tasks' ? 'exclamation-triangle' : 'info-circle';
            const color = warning.type === 'risky_tasks' ? 'warning' : 'info';
            return `
                <div class="alert alert-${color} py-2 px-3 mb-2 small">
                    <i class="bi bi-${icon} me-2"></i>${warning.message}
                </div>
            `;
        }).join('');
    } else {
        document.getElementById('meta-warnings-section').style.display = 'none';
    }
    
    // Vault Usage
    if (data.vault_usage && data.vault_usage.uses_vault) {
        document.getElementById('meta-vault-section').style.display = '';
        const vaultDiv = document.getElementById('meta-vault-info');
        const details = [];
        if (data.vault_usage.inline_vault) {
            details.push('<span class="badge bg-info">Inline Vault Variables</span>');
        }
        if (data.vault_usage.vault_file_ref) {
            details.push('<span class="badge bg-info">Vault File References</span>');
        }
        vaultDiv.innerHTML = details.join(' ');
    } else {
        document.getElementById('meta-vault-section').style.display = 'none';
    }
}

/**
 * Toggle metadata body visibility
 */
function toggleMetadataBody() {
    const body = document.getElementById('metadata-body');
    const chevron = document.getElementById('metadata-chevron');
    
    if (body.style.display === 'none') {
        body.style.display = '';
        chevron.classList.remove('bi-chevron-down');
        chevron.classList.add('bi-chevron-up');
    } else {
        body.style.display = 'none';
        chevron.classList.remove('bi-chevron-up');
        chevron.classList.add('bi-chevron-down');
    }
}

/**
 * Format datetime for display
 */
function formatDateTime(isoString) {
    if (!isoString) return '-';
    const date = new Date(isoString);
    return date.toLocaleString();
}

/**
 * Format file size for display
 */
function formatFileSize(bytes) {
    if (!bytes) return '-';
    if (bytes < 1024) return bytes + ' B';
    if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB';
    return (bytes / (1024 * 1024)).toFixed(1) + ' MB';
}

/**
 * Get source badge HTML for display
 */
function getSourceBadgeForDisplay(source) {
    if (source === 'playbook') {
        return '<span class="badge bg-primary">Playbook</span>';
    } else if (source.startsWith('role:')) {
        const parts = source.split(':');
        const roleName = parts[1];
        const type = parts[2] || '';
        return `<span class="badge bg-info">${roleName}:${type}</span>`;
    }
    return `<span class="badge bg-secondary">${source}</span>`;
}

function escapeHtml(text) {
    return String(text ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function escapeHtmlAttr(text) {
    return String(text ?? '').replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

// Auto-load metadata when page loads
document.addEventListener('DOMContentLoaded', function() {
    // Load metadata after a short delay to let other components load first
    setTimeout(loadMetadata, 500);
    setTimeout(loadClassificationEditor, 600);
});
