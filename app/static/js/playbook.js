/**
 * Playbook Page JavaScript
 * Handles playbook execution, inventory management, and console output
 */

// ============================================================================
// Global Variables (set from template)
// ============================================================================
// PLAYBOOK_NAME and PLAYBOOK_MAIN_FILE are set in the template
let inventoryInfo = null;
let mergedVariables = null;
let variableDefaults = {};
let isExecuting = false;
let consoleExpanded = false;
let abortController = null;
let currentExecutionId = null;

// ============================================================================
// Initialization
// ============================================================================
document.addEventListener('DOMContentLoaded', async function() {
    await loadInventoryInfo();
    await loadInventorySelectors();
    loadMergedVariables();
    updateTargetsPreview();
});

// ============================================================================
// Section Toggle
// ============================================================================

function toggleSection(sectionId) {
    const section = document.getElementById(sectionId);
    section.classList.toggle('collapsed');
}

function collapseAllSections() {
    document.querySelectorAll('.section-card:not(.console-section)').forEach(section => {
        section.classList.add('collapsed');
    });
}

function expandAllSections() {
    document.querySelectorAll('.section-card').forEach(section => {
        section.classList.remove('collapsed');
    });
}

function toggleFormVisibility() {
    const sections = document.querySelectorAll('.section-card:not(.console-section)');
    const allCollapsed = Array.from(sections).every(s => s.classList.contains('collapsed'));
    
    if (allCollapsed) {
        expandAllSections();
        document.getElementById('toggle-form-btn').innerHTML = '<i class="bi bi-eye-slash me-1"></i>Hide Inputs';
    } else {
        collapseAllSections();
        document.getElementById('toggle-form-btn').innerHTML = '<i class="bi bi-pencil-square me-1"></i>Edit Inputs';
    }
}

// ============================================================================
// Inventory Management
// ============================================================================

async function loadInventoryInfo() {
    try {
        const response = await fetch(`/api/variables/playbook/${PLAYBOOK_NAME}/inventory`);
        inventoryInfo = await response.json();
        
        const dot = document.getElementById('inventory-dot');
        
        if (inventoryInfo.has_local_inventory) {
            dot.className = 'inventory-indicator local';
            dot.setAttribute('data-tooltip', 'Using Playbook Inventory');
        } else {
            dot.className = 'inventory-indicator master';
            dot.setAttribute('data-tooltip', 'Using Master Inventory');
            document.getElementById('use-master-inventory').checked = true;
            document.getElementById('use-master-inventory').disabled = true;
        }
        
    } catch (error) {
        console.error('Error loading inventory info:', error);
    }
}

function toggleInventorySource() {
    const useMaster = document.getElementById('use-master-inventory').checked;
    const dot = document.getElementById('inventory-dot');
    
    if (useMaster) {
        dot.className = 'inventory-indicator master';
        dot.setAttribute('data-tooltip', 'Using Master Inventory (Override)');
    } else if (inventoryInfo?.has_local_inventory) {
        dot.className = 'inventory-indicator local';
        dot.setAttribute('data-tooltip', 'Using Playbook Inventory');
    }
    
    loadInventorySelectors();
}

async function loadInventorySelectors() {
    try {
        const useMaster = document.getElementById('use-master-inventory')?.checked;
        const hasLocalInventory = inventoryInfo?.has_local_inventory;
        
        let inventory;
        
        if (!useMaster && hasLocalInventory) {
            const response = await fetch(`/api/inventory/playbook/${PLAYBOOK_NAME}`);
            const data = await response.json();
            
            inventory = {
                hosts: data.hosts.map(h => ({ name: h.name, ...h })),
                groups: data.groups.map(g => ({ 
                    name: g.name, 
                    host_count: g.hosts.length,
                    hosts: g.hosts
                }))
            };
        } else {
            inventory = await fetch('/api/inventory').then(r => r.json());
        }
        
        // Store inventory globally for preview access
        window.currentInventory = inventory;
        
        // Populate groups dropdown
        const groupSelect = document.getElementById('target-group');
        groupSelect.innerHTML = '<option value="">Choose group...</option>' +
            inventory.groups.map(g => 
                `<option value="${g.name}">${g.name} (${g.host_count || g.hosts?.length || 0})</option>`
            ).join('');
        
        // Populate hosts checkboxes
        const hostsContainer = document.getElementById('hosts-checkboxes');
        if (inventory.hosts.length === 0) {
            hostsContainer.innerHTML = '<span class="text-muted small">No hosts found</span>';
        } else {
            hostsContainer.innerHTML = inventory.hosts.map(h => `
                <div class="form-check form-check-inline">
                    <input class="form-check-input host-checkbox" type="checkbox" 
                           value="${h.name}" id="host-${h.name}" onchange="updateTargetsPreview()">
                    <label class="form-check-label small" for="host-${h.name}">
                        ${h.name}
                    </label>
                </div>
            `).join('');
        }
        
        updateTargetsPreview();
        
    } catch (error) {
        console.error('Error loading inventory:', error);
        showToast('Error loading inventory', 'error');
    }
}

function toggleTargetSelection() {
    const targetType = document.getElementById('target-type').value;
    const groupContainer = document.getElementById('group-select-container');
    const hostsContainer = document.getElementById('hosts-select-container');
    
    groupContainer.style.display = targetType === 'group' ? 'block' : 'none';
    hostsContainer.style.display = targetType === 'hosts' ? 'block' : 'none';
    
    updateTargetsPreview();
}

function updateTargetsPreview() {
    const targetType = document.getElementById('target-type').value;
    const preview = document.getElementById('targets-preview');
    const inventory = window.currentInventory;
    
    if (targetType === 'all') {
        // Show all hosts
        const allHosts = inventory?.hosts || [];
        if (allHosts.length === 0) {
            preview.innerHTML = '<span class="text-muted small"><i class="bi bi-globe me-1"></i>All hosts will be targeted</span>';
        } else {
            preview.innerHTML = `
                <div><span class="text-muted small"><i class="bi bi-globe me-1"></i>All hosts (${allHosts.length})</span></div>
                <div class="hosts-list-preview">
                    ${allHosts.map(h => `<span class="host-pill"><i class="bi bi-pc-display"></i>${h.name}</span>`).join('')}
                </div>
            `;
        }
        return;
    }
    
    if (targetType === 'group') {
        const groupName = document.getElementById('target-group').value;
        if (groupName) {
            // Find group and show its hosts
            const group = inventory?.groups?.find(g => g.name === groupName);
            const groupHosts = group?.hosts || [];
            preview.innerHTML = `
                <div><span class="target-tag group-tag"><i class="bi bi-folder me-1"></i>${groupName}</span>
                <span class="text-muted small ms-2">(${groupHosts.length} hosts)</span></div>
                <div class="hosts-list-preview">
                    ${groupHosts.map(h => `<span class="host-pill"><i class="bi bi-pc-display"></i>${h}</span>`).join('')}
                </div>
            `;
        } else {
            preview.innerHTML = '<span class="text-muted small">Select a group</span>';
        }
        return;
    }
    
    if (targetType === 'hosts') {
        const selectedHosts = Array.from(document.querySelectorAll('.host-checkbox:checked'))
            .map(cb => cb.value);
        
        if (selectedHosts.length === 0) {
            preview.innerHTML = '<span class="text-muted small">Select hosts</span>';
        } else {
            preview.innerHTML = selectedHosts.map(h => 
                `<span class="target-tag"><i class="bi bi-pc-display me-1"></i>${h}<span class="remove-tag" onclick="removeHost('${h}')">&times;</span></span>`
            ).join('');
        }
    }
}

function removeHost(hostname) {
    const checkbox = document.getElementById(`host-${hostname}`);
    if (checkbox) {
        checkbox.checked = false;
        updateTargetsPreview();
    }
}

// ============================================================================
// Variables Management
// ============================================================================

async function loadMergedVariables() {
    try {
        const response = await fetch(`/api/variables/merged/${PLAYBOOK_NAME}`);
        mergedVariables = await response.json();
        
        for (const [varName, value] of Object.entries(mergedVariables.merged)) {
            const input = document.querySelector(`[name="${varName}"]`);
            if (input) {
                variableDefaults[varName] = value;
                
                if (input.type === 'checkbox') {
                    input.checked = Boolean(value);
                } else {
                    input.value = value;
                }
                
                const source = mergedVariables.sources[varName];
                const fieldEl = input.closest('.variable-field');
                if (fieldEl) {
                    const badge = fieldEl.querySelector('.var-source-badge');
                    if (badge) {
                        if (source === 'playbook') {
                            badge.innerHTML = '<span class="badge bg-primary" style="font-size:0.65rem">PB</span>';
                        } else if (source?.startsWith('global:')) {
                            badge.innerHTML = '<span class="badge bg-secondary" style="font-size:0.65rem">G</span>';
                        }
                    }
                }
            }
        }
        
    } catch (error) {
        console.error('Error loading merged variables:', error);
    }
}

function resetVariablesToDefaults() {
    for (const [varName, value] of Object.entries(variableDefaults)) {
        const input = document.querySelector(`[name="${varName}"]`);
        if (input) {
            if (input.type === 'checkbox') {
                input.checked = Boolean(value);
            } else {
                input.value = value;
            }
        }
    }
    showToast('Variables reset to defaults', 'info');
}

function getFormVariables() {
    const variables = {};
    const form = document.getElementById('playbook-form');
    const inputs = form.querySelectorAll('input[name], select[name], textarea[name]');
    
    inputs.forEach(input => {
        if (['check_mode', 'verbose'].includes(input.name)) return;
        
        if (input.type === 'checkbox') {
            variables[input.name] = input.checked;
        } else if (input.value) {
            variables[input.name] = input.type === 'number' ? Number(input.value) : input.value;
        }
    });
    
    return variables;
}

function getTargetSelection() {
    const targetType = document.getElementById('target-type').value;
    
    if (targetType === 'group') {
        const group = document.getElementById('target-group').value;
        return { group: group || null, hosts: null };
    } else if (targetType === 'hosts') {
        const hosts = Array.from(document.querySelectorAll('.host-checkbox:checked'))
            .map(cb => cb.value);
        return { group: null, hosts: hosts.length > 0 ? hosts : null };
    }
    
    return { group: null, hosts: null };
}

// ============================================================================
// Execution
// ============================================================================

async function executePlaybook(event) {
    event.preventDefault();
    
    const targets = getTargetSelection();
    const variables = getFormVariables();
    const checkMode = document.getElementById('check-mode').checked;
    const verbose = parseInt(document.getElementById('verbose').value);
    const useMasterInventory = document.getElementById('use-master-inventory')?.checked || false;
    
    await runExecution(PLAYBOOK_NAME, PLAYBOOK_MAIN_FILE, targets, variables, checkMode, verbose, useMasterInventory);
}

async function executeAction(actionName, playbookFile, confirm, confirmMessage) {
    if (confirm) {
        const message = confirmMessage || `Are you sure you want to execute ${actionName}?`;
        if (!window.confirm(message)) {
            return;
        }
    }
    
    const targets = getTargetSelection();
    const variables = getFormVariables();
    const useMasterInventory = document.getElementById('use-master-inventory')?.checked || false;
    
    await runExecution(PLAYBOOK_NAME, playbookFile, targets, variables, false, 0, useMasterInventory);
}

async function runExecution(playbookName, playbookFile, targets, variables, checkMode, verbose, useMasterInventory = false) {
    // Enter execution mode
    isExecuting = true;
    abortController = new AbortController();
    enterExecutionMode();
    
    const startTime = Date.now();
    
    try {
        const response = await fetch('/api/execute', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                playbook_name: playbookName,
                playbook_file: playbookFile,
                hosts: targets.hosts,
                group: targets.group,
                extra_vars: variables,
                check_mode: checkMode,
                verbose: verbose,
                use_master_inventory: useMasterInventory
            }),
            signal: abortController.signal
        });
        
        const result = await response.json();
        
        if (!response.ok) {
            throw new Error(result.detail || 'Execution failed');
        }
        
        // Store execution ID for potential cancellation
        currentExecutionId = result.execution_id;
        
        // Display output with syntax highlighting
        let output = '';
        if (result.stdout) {
            output += result.stdout;
        }
        if (result.stderr) {
            output += '\n\n─── STDERR ───\n' + result.stderr;
        }
        
        appendOutput(output || 'No output');
        
        // Update status
        const duration = result.duration ? result.duration.toFixed(1) + 's' : 
            ((Date.now() - startTime) / 1000).toFixed(1) + 's';
        
        updateStatus(result.status, duration);
        
        if (result.status === 'success') {
            showToast('Playbook executed successfully', 'success');
        } else if (result.status === 'cancelled') {
            showToast('Playbook execution cancelled', 'warning');
        } else {
            showToast('Playbook execution failed', 'error');
        }
        
    } catch (error) {
        if (error.name === 'AbortError') {
            // User cancelled the request
            appendOutput('\n\n*** Execution stopped by user ***');
            updateStatus('cancelled', ((Date.now() - startTime) / 1000).toFixed(1) + 's');
            showToast('Execution stopped', 'warning');
        } else {
            console.error('Execution error:', error);
            appendOutput('Error: ' + error.message);
            updateStatus('failed', ((Date.now() - startTime) / 1000).toFixed(1) + 's');
            showToast('Execution error: ' + error.message, 'error');
        }
    } finally {
        isExecuting = false;
        abortController = null;
        currentExecutionId = null;
        exitExecutionMode();
    }
}

async function stopExecution() {
    if (!isExecuting) return;
    
    // Update button state
    const stopBtn = document.getElementById('stop-btn');
    stopBtn.disabled = true;
    stopBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Stopping...';
    
    // First, abort the fetch request
    if (abortController) {
        abortController.abort();
    }
    
    // Then try to cancel on the backend (if we have an execution ID or running executions)
    try {
        // Get running executions from backend
        const response = await fetch('/api/execute/running');
        if (response.ok) {
            const data = await response.json();
            // Cancel all running executions for this session
            for (const execId of data.running) {
                try {
                    await fetch(`/api/execute/cancel/${execId}`, { method: 'POST' });
                } catch (e) {
                    console.log('Failed to cancel execution:', execId);
                }
            }
        }
    } catch (e) {
        console.log('Could not fetch running executions:', e);
    }
}

function enterExecutionMode() {
    document.body.classList.add('execution-mode');
    
    // Collapse form sections
    collapseAllSections();
    
    // Show console controls
    document.getElementById('toggle-form-btn').style.display = 'inline-flex';
    document.getElementById('console-footer').style.display = 'flex';
    document.getElementById('stop-btn').style.display = 'inline-flex';
    
    // Expand console
    document.getElementById('console-body').classList.add('expanded');
    consoleExpanded = true;
    
    // Update UI
    document.getElementById('execute-btn').disabled = true;
    document.getElementById('execute-btn').innerHTML = '<span class="spinner-border spinner-border-sm me-2"></span>Executing...';
    document.getElementById('execution-indicator').classList.remove('d-none');
    
    // Clear and show console
    clearOutput();
    showOutput();
    updateStatus('running', '...');
}

function exitExecutionMode() {
    document.getElementById('execute-btn').disabled = false;
    document.getElementById('execute-btn').innerHTML = '<i class="bi bi-play-fill me-2"></i>Execute Playbook';
    document.getElementById('execution-indicator').classList.add('d-none');
    
    // Hide and reset stop button
    const stopBtn = document.getElementById('stop-btn');
    stopBtn.style.display = 'none';
    stopBtn.disabled = false;
    stopBtn.innerHTML = '<i class="bi bi-stop-fill me-1"></i>Stop';
}

// ============================================================================
// Console Management
// ============================================================================

function toggleConsoleExpand() {
    const consoleBody = document.getElementById('console-body');
    const btn = document.getElementById('expand-console-btn');
    
    consoleExpanded = !consoleExpanded;
    
    if (consoleExpanded) {
        consoleBody.classList.add('expanded');
        btn.innerHTML = '<i class="bi bi-arrows-angle-contract"></i>';
        collapseAllSections();
    } else {
        consoleBody.classList.remove('expanded');
        btn.innerHTML = '<i class="bi bi-arrows-fullscreen"></i>';
    }
}

function showOutput() {
    document.getElementById('console-placeholder').style.display = 'none';
    document.getElementById('console-content').style.display = 'block';
}

function clearOutput() {
    document.getElementById('console-content').textContent = '';
    document.getElementById('console-placeholder').style.display = 'flex';
    document.getElementById('console-content').style.display = 'none';
    document.getElementById('console-footer').style.display = 'none';
    document.getElementById('toggle-form-btn').style.display = 'none';
}

function appendOutput(text) {
    const content = document.getElementById('console-content');
    
    // Apply basic syntax highlighting
    const highlighted = text
        .replace(/^(PLAY|TASK|PLAY RECAP)(\s*\[.*?\])?/gm, '<span style="color:#569cd6;font-weight:bold">$1$2</span>')
        .replace(/^(ok|changed|unreachable|failed|skipped|rescued|ignored):/gm, (match, status) => {
            const colors = {
                'ok': '#4ec9b0',
                'changed': '#dcdcaa',
                'unreachable': '#ce9178',
                'failed': '#f14c4c',
                'skipped': '#808080',
                'rescued': '#c586c0',
                'ignored': '#808080'
            };
            return `<span style="color:${colors[status] || '#d4d4d4'}">${match}</span>`;
        })
        .replace(/^(\*{3}.*?\*{3})/gm, '<span style="color:#f14c4c">$1</span>');
    
    content.innerHTML += highlighted;
    content.scrollTop = content.scrollHeight;
}

function updateStatus(status, duration = null) {
    const dot = document.getElementById('status-dot');
    const text = document.getElementById('status-text');
    const durationSpan = document.getElementById('status-duration');
    
    dot.className = 'status-dot ' + status;
    
    const statusLabels = {
        'running': 'Executing...',
        'success': 'Completed Successfully',
        'failed': 'Execution Failed',
        'cancelled': 'Execution Stopped'
    };
    
    text.textContent = statusLabels[status] || status;
    
    if (duration) {
        durationSpan.textContent = duration;
    }
}

function downloadOutput() {
    const output = document.getElementById('console-content').textContent;
    if (!output) {
        showToast('No output to download', 'warning');
        return;
    }
    
    const blob = new Blob([output], { type: 'text/plain' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${PLAYBOOK_NAME}-output-${new Date().toISOString().slice(0,19).replace(/:/g,'-')}.txt`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
}
