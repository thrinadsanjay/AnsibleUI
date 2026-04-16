/**
 * Playbook Metadata - Load and display comprehensive playbook information
 */

let metadataData = null;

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

// Auto-load metadata when page loads
document.addEventListener('DOMContentLoaded', function() {
    // Load metadata after a short delay to let other components load first
    setTimeout(loadMetadata, 500);
});
