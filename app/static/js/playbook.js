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
let executionPollTimer = null;

// Insights state
let _insights = null;
let _includeTags  = new Set();
let _skipTags     = new Set();
let _insightsBodyVisible = true;

// Tag management
let availableTags = [];
let selectedIncludeTags = _includeTags;
let selectedSkipTags = _skipTags;

// Last run params â€” used for Rerun
let _lastRunParams = null;

// File upload state by schema field name
let _fileUploadState = {};
let _activeUploadFieldName = null;
let _uploadsEnabled = false;
let _uploadsAllowedIncludeTags = new Set();

// ============================================================================
// File Upload Helpers (for schema field type: file)
// ============================================================================
function _getFileFieldElement(varName) {
    return document.getElementById(`fuf-${varName}`);
}

function _resolveUploadDir(fieldEl) {
    const playbookPath = fieldEl.dataset.playbookPath || '';
    const destinationEnabled = fieldEl.dataset.uploadDestinationEnabled === 'true';
    const destinationDir = (fieldEl.dataset.destinationDir || '').trim();
    if (!destinationEnabled || !destinationDir) {
        return `${playbookPath.replace(/[\\/]+$/, '')}/uploads`;
    }
    if (/^(?:[a-zA-Z]:[\\/]|\/)/.test(destinationDir)) {
        return destinationDir;
    }
    return `${playbookPath.replace(/[\\/]+$/, '')}/${destinationDir.replace(/^[\\/]+/, '')}`;
}

function _parseUploadsConfigFromYaml(yamlText) {
    const enabledMatch = yamlText.match(/^[ \t]*uploads_enabled:[ \t]*(true|false)/mi);
    const destinationMatch = yamlText.match(/^[ \t]*uploads_destination_dir:[ \t]*["']?([^\n"']*)["']?/mi);
    const inlineTagsMatch = yamlText.match(/^[ \t]*uploads_allowed_tags:[ \t]*\[(.*?)\][ \t]*$/mi);
    const blockTagsMatch = yamlText.match(/^[ \t]*uploads_allowed_tags:[ \t]*\n((?:[ \t]*-[ \t]*[^\n]+\n?)*)/mi);

    let allowedTags = [];
    if (inlineTagsMatch && inlineTagsMatch[1].trim()) {
        allowedTags = inlineTagsMatch[1]
            .split(',')
            .map(t => t.trim().replace(/^['"]|['"]$/g, ''))
            .filter(Boolean);
    } else if (blockTagsMatch && blockTagsMatch[1].trim()) {
        allowedTags = blockTagsMatch[1]
            .split('\n')
            .map(line => line.replace(/^[ \t]*-[ \t]*/, '').trim().replace(/^['"]|['"]$/g, ''))
            .filter(Boolean);
    }

    return {
        enabled: enabledMatch ? enabledMatch[1].toLowerCase() === 'true' : false,
        destinationDir: destinationMatch ? (destinationMatch[1] || '').trim() : '',
        allowedTags,
    };
}

function _normalizeTagSet(tags) {
    const normalized = new Set();
    (tags || []).forEach(tag => {
        const t = String(tag || '').trim().toLowerCase();
        if (t) normalized.add(t);
    });
    return normalized;
}

function updateUploadVisibilityByIncludeTags() {
    const card = document.getElementById('global-uploads-card');
    const hint = document.getElementById('uploads-tags-hint');
    if (!card) return;

    const allowed = _uploadsAllowedIncludeTags;
    const selected = _normalizeTagSet(Array.from(_includeTags));
    const allowedList = Array.from(allowed);
    const selectedList = Array.from(selected);
    const debugState = ` [debug: enabled=${_uploadsEnabled}; allowed=${allowedList.length ? allowedList.join(', ') : '(none)'}; selected=${selectedList.length ? selectedList.join(', ') : '(none)'}]`;

    if (!_uploadsEnabled) {
        card.classList.add('d-none');
        if (hint) {
            hint.classList.add('d-none');
            hint.textContent = '';
        }
        return;
    }

    if (!allowed.size) {
        card.classList.remove('d-none');
        if (hint) {
            hint.classList.remove('d-none');
            hint.textContent = 'Uploads enabled with no required tag filter.' + debugState;
        }
        return;
    }

    const matched = Array.from(selected).some(tag => allowed.has(tag));
    if (matched) {
        card.classList.remove('d-none');
        if (hint) {
            hint.classList.remove('d-none');
            hint.textContent = 'Upload box enabled: at least one required Include tag is selected.' + debugState;
        }
    } else {
        card.classList.add('d-none');
        if (hint) {
            const required = allowedList.join(', ');
            hint.classList.remove('d-none');
            hint.textContent = `Upload box appears when Include tags contain any of: ${required}` + debugState;
        }
    }
}

function syncTagSelectionState() {
    updateTagCount('include');
    updateTagCount('skip');
    updateHiddenTagInput('include');
    updateHiddenTagInput('skip');

    if (availableTags.length) {
        renderTagChecklists();
    }
}

function _normalizePathForCompare(pathText) {
    return String(pathText || '')
        .replace(/\\/g, '/')
        .replace(/\/+/g, '/')
        .replace(/\/+$/, '')
        .toLowerCase();
}

async function _readApiJsonResponse(resp, contextLabel) {
    const contentType = (resp.headers.get('content-type') || '').toLowerCase();

    if (contentType.includes('application/json')) {
        return await resp.json();
    }

    const text = await resp.text();
    const preview = (text || '').trim().slice(0, 180);
    const looksLikeHtml = /^<!doctype html|^<html/i.test(preview);

    if (looksLikeHtml) {
        throw new Error(
            `${contextLabel} failed: server returned HTML instead of JSON (HTTP ${resp.status}). ` +
            `Possible auth/session expiry or reverse-proxy error page.`
        );
    }

    throw new Error(
        `${contextLabel} failed: unexpected response format (HTTP ${resp.status}). ` +
        `Response: ${preview || 'empty response'}`
    );
}

async function _uploadFilesViaLegacyEndpoint(playbookName, files, destinationDir) {
    const uploaded = [];

    for (const file of files) {
        const formData = new FormData();
        formData.append('file', file);
        if (destinationDir) {
            formData.append('destination_dir', destinationDir);
        }

        const resp = await fetch(`/api/playbooks/${encodeURIComponent(playbookName)}/upload-file`, {
            method: 'POST',
            body: formData,
        });

        const result = await _readApiJsonResponse(resp, 'Upload');
        if (!resp.ok) {
            throw new Error(result.detail || 'Upload failed');
        }

        // Normalize legacy single-file response to the new multi-file shape.
        uploaded.push({
            filename: result.filename,
            size: result.size,
            path: result.path,
            relative_path: result.relative_path,
        });
    }

    return {
        upload_dir: uploaded.length
            ? (uploaded[0].upload_dir || uploaded[0].path.replace(/[\\/][^\\/]+$/, ''))
            : '',
        files: uploaded,
    };
}

async function loadGlobalUploadsConfig() {
    const card = document.getElementById('global-uploads-card');
    const fieldEl = _getFileFieldElement('uploaded_files');
    if (!card || !fieldEl) return;

    try {
        let enabled = fieldEl.dataset.uploadsEnabled === 'true';
        if (!enabled) {
            enabled = fieldEl.dataset.uploadDestinationEnabled === 'true' || !card.classList.contains('d-none');
        }
        let destinationDir = (fieldEl.dataset.destinationDir || '').trim();
        let allowedTags = String(fieldEl.dataset.allowedTags || '')
            .split(',')
            .map(t => t.trim())
            .filter(Boolean);

        const resp = await fetch(`/api/playbooks/${encodeURIComponent(PLAYBOOK_NAME)}/ui_schema/parsed`);
        if (resp.ok) {
            const parsed = await resp.json();
            if (Object.prototype.hasOwnProperty.call(parsed, 'uploads_enabled')) {
                enabled = !!parsed.uploads_enabled;
                destinationDir = parsed.uploads_destination_dir || '';
                allowedTags = Array.isArray(parsed.uploads_allowed_tags) ? parsed.uploads_allowed_tags : allowedTags;
            } else {
                const rawResp = await fetch(`/api/playbooks/${encodeURIComponent(PLAYBOOK_NAME)}/ui_schema`);
                if (rawResp.ok) {
                    const rawSchema = await rawResp.text();
                    const fallback = _parseUploadsConfigFromYaml(rawSchema);
                    enabled = fallback.enabled;
                    destinationDir = fallback.destinationDir;
                    allowedTags = fallback.allowedTags || [];
                }
            }
        } else {
            const rawResp = await fetch(`/api/playbooks/${encodeURIComponent(PLAYBOOK_NAME)}/ui_schema`);
            if (rawResp.ok) {
                const rawSchema = await rawResp.text();
                const fallback = _parseUploadsConfigFromYaml(rawSchema);
                enabled = fallback.enabled;
                destinationDir = fallback.destinationDir;
                allowedTags = fallback.allowedTags || allowedTags;
            }
        }

        _uploadsEnabled = !!enabled;
        _uploadsAllowedIncludeTags = _normalizeTagSet(allowedTags);

        if (enabled) {
            fieldEl.dataset.uploadDestinationEnabled = destinationDir ? 'true' : 'false';
            fieldEl.dataset.destinationDir = destinationDir;
            fieldEl.dataset.allowedTags = Array.from(_uploadsAllowedIncludeTags).join(',');
        } else {
            card.classList.add('d-none');
        }

        updateUploadVisibilityByIncludeTags();
    } catch (e) {
        // Keep current server-rendered state if fetch fails.
    }
}

function initFileUploadFields() {
    document.querySelectorAll('.file-upload-field').forEach(fieldEl => {
        const varName = fieldEl.dataset.varName;
        const pathEl = document.getElementById(`fuf-path-${varName}`);
        if (pathEl) {
            pathEl.textContent = _resolveUploadDir(fieldEl);
        }
        renderUploadedFiles(varName);
    });
}

function openFileUploadModal(varName) {
    const fieldEl = _getFileFieldElement(varName);
    if (!fieldEl) return;

    _activeUploadFieldName = varName;
    document.getElementById('file-upload-modal-field-name').textContent = fieldEl.dataset.fieldLabel || varName;
    document.getElementById('file-upload-modal-destination').textContent = _resolveUploadDir(fieldEl);
    document.getElementById('file-upload-accept-hint').textContent = fieldEl.dataset.accept
        ? `Accepted file types: ${fieldEl.dataset.accept}`
        : 'Any allowed file type can be uploaded.';
    const input = document.getElementById('file-upload-input');
    input.value = '';
    input.accept = fieldEl.dataset.accept || '';
    document.getElementById('file-upload-error').classList.add('d-none');
    renderSelectedUploadFiles();
    renderExistingUploadFiles(varName);
    bootstrap.Modal.getOrCreateInstance(document.getElementById('fileUploadModal')).show();
}

function renderSelectedUploadFiles() {
    const listEl = document.getElementById('file-upload-selected-list');
    const files = Array.from(document.getElementById('file-upload-input').files || []);
    if (!files.length) {
        listEl.className = 'file-upload-modal-list text-muted small';
        listEl.textContent = 'No files selected';
        return;
    }
    listEl.className = 'file-upload-modal-list';
    listEl.innerHTML = files.map(file => `
        <div class="file-upload-chip">
            <i class="bi bi-file-earmark"></i>
            <span>${_esc(file.name)}</span>
            <span class="text-muted">${_humanSize(file.size || 0)}</span>
        </div>
    `).join('');
}

function renderExistingUploadFiles(varName) {
    const listEl = document.getElementById('file-upload-existing-list');
    const state = _fileUploadState[varName];
    if (!state || !state.files.length) {
        listEl.className = 'file-upload-modal-list text-muted small';
        listEl.textContent = 'No files uploaded yet';
        return;
    }
    listEl.className = 'file-upload-modal-list';
    listEl.innerHTML = state.files.map(file => `
        <div class="file-upload-chip">
            <i class="bi bi-check-circle text-success"></i>
            <span>${_esc(file.filename)}</span>
        </div>
    `).join('');
}

function renderUploadedFiles(varName) {
    const emptyEl = document.getElementById(`fuf-empty-${varName}`);
    const listEl = document.getElementById(`fuf-list-${varName}`);
    const clearBtn = document.getElementById(`fuf-clear-btn-${varName}`);
    const state = _fileUploadState[varName];

    if (!state || !state.files.length) {
        if (emptyEl) emptyEl.classList.remove('d-none');
        if (listEl) {
            listEl.classList.add('d-none');
            listEl.innerHTML = '';
        }
        if (clearBtn) clearBtn.disabled = true;
        return;
    }

    if (emptyEl) emptyEl.classList.add('d-none');
    if (listEl) {
        listEl.classList.remove('d-none');
        listEl.innerHTML = state.files.map(file => `
            <div class="file-upload-chip">
                <i class="bi bi-file-earmark-arrow-up"></i>
                <span>${_esc(file.filename)}</span>
                <span class="text-muted">${_humanSize(file.size || 0)}</span>
            </div>
        `).join('');
    }
    if (clearBtn) clearBtn.disabled = false;
}

async function uploadSelectedFiles() {
    const input = document.getElementById('file-upload-input');
    const files = Array.from(input.files || []);
    const errorEl = document.getElementById('file-upload-error');
    const submitBtn = document.getElementById('file-upload-submit-btn');
    if (!_activeUploadFieldName) return;
    if (!files.length) {
        errorEl.textContent = 'Select one or more files to upload.';
        errorEl.classList.remove('d-none');
        return;
    }

    const fieldEl = _getFileFieldElement(_activeUploadFieldName);
    const formData = new FormData();
    files.forEach(file => formData.append('files', file));
    const destinationDir = (fieldEl.dataset.destinationDir || '').trim();
    if (fieldEl.dataset.uploadDestinationEnabled === 'true' && destinationDir) {
        formData.append('destination_dir', destinationDir);
    }
    const expectedUploadDir = _resolveUploadDir(fieldEl);

    errorEl.classList.add('d-none');
    submitBtn.disabled = true;
    submitBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Uploading...';

    try {
        const resp = await fetch(`/api/playbooks/${encodeURIComponent(PLAYBOOK_NAME)}/upload-files`, {
            method: 'POST',
            body: formData,
        });
        let result;

        if (resp.status === 404) {
            // Backward-compatible fallback for deployments that still expose /upload-file only.
            result = await _uploadFilesViaLegacyEndpoint(PLAYBOOK_NAME, files, destinationDir);
        } else {
            result = await _readApiJsonResponse(resp, 'Upload');
            if (!resp.ok) {
                throw new Error(result.detail || 'Upload failed');
            }
        }

        // Verify files are really written where expected before confirming success in UI.
        const requestedCustomPath = fieldEl.dataset.uploadDestinationEnabled === 'true' && destinationDir;
        if (requestedCustomPath) {
            const expected = _normalizePathForCompare(expectedUploadDir);
            const actual = _normalizePathForCompare(result.upload_dir);
            if (!actual || !actual.startsWith(expected)) {
                throw new Error(
                    `Upload directory mismatch. Expected under: ${expectedUploadDir}, got: ${result.upload_dir || 'unknown'}`
                );
            }
            const wrongFiles = (result.files || []).filter(f => {
                const p = _normalizePathForCompare(f.path);
                return !p.startsWith(expected + '/');
            });
            if (wrongFiles.length > 0) {
                throw new Error(
                    `Some files were not saved in requested destination (${expectedUploadDir}).`
                );
            }
        }

        const existing = _fileUploadState[_activeUploadFieldName]?.files || [];
        const merged = [...existing];
        result.files.forEach(file => {
            const idx = merged.findIndex(existingFile => existingFile.filename === file.filename);
            if (idx >= 0) {
                merged[idx] = file;
            } else {
                merged.push(file);
            }
        });

        _fileUploadState[_activeUploadFieldName] = {
            uploadDir: result.upload_dir,
            files: merged,
        };

        renderUploadedFiles(_activeUploadFieldName);
        renderExistingUploadFiles(_activeUploadFieldName);
        input.value = '';
        renderSelectedUploadFiles();
        showToast(`${result.files.length} file(s) uploaded to ${result.upload_dir}`, 'success');
        bootstrap.Modal.getInstance(document.getElementById('fileUploadModal'))?.hide();
    } catch (error) {
        errorEl.textContent = error.message;
        errorEl.classList.remove('d-none');
    } finally {
        submitBtn.disabled = false;
        submitBtn.innerHTML = '<i class="bi bi-cloud-arrow-up me-1"></i>Upload';
    }
}

function clearUploadedFiles(varName) {
    delete _fileUploadState[varName];
    renderUploadedFiles(varName);
    if (_activeUploadFieldName === varName) {
        renderExistingUploadFiles(varName);
    }
}

// ============================================================================
// Initialization
// ============================================================================
document.addEventListener('DOMContentLoaded', async function() {
    await loadInventoryInfo();
    await loadInventorySelectors();
    loadMergedVariables();
    await loadGlobalUploadsConfig();
    initFileUploadFields();
    updateTargetsPreview();
    loadInsights();
    initVaultFields();
    initSshSection();
    await loadAvailableTags();
    updateExecutionContextSummary();
});

function openExecutionContextModal() {
    bootstrap.Modal.getOrCreateInstance(document.getElementById('executionContextModal')).show();
}

function applyExecutionContextSelection() {
    updateExecutionContextSummary();
    bootstrap.Modal.getInstance(document.getElementById('executionContextModal'))?.hide();
}

// ============================================================================
// Section Toggle
// ============================================================================

function toggleSection(sectionId) {
    const section = document.getElementById(sectionId);
    if (!section) {
        console.error('Section not found:', sectionId);
        return;
    }
    
    const wasCollapsed = section.classList.contains('collapsed');
    section.classList.toggle('collapsed');
    
    // Update chevron icon
    const chevron = section.querySelector('.section-toggle');
    if (chevron) {
        if (wasCollapsed) {
            // Was collapsed, now expanding
            chevron.classList.remove('bi-chevron-down', 'bi-chevron-right');
            chevron.classList.add('bi-chevron-up');
        } else {
            // Was expanded, now collapsing
            chevron.classList.remove('bi-chevron-up');
            chevron.classList.add('bi-chevron-down');
        }
    }
    
    console.log('Toggled section:', sectionId, 'collapsed:', !wasCollapsed);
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
// Tag Management
// ============================================================================

/**
 * Load available tags from playbook metadata
 */
async function loadAvailableTags() {
    try {
        const response = await fetch(`/api/playbooks/${encodeURIComponent(PLAYBOOK_NAME)}/metadata`);
        if (!response.ok) {
            renderEmptyTagsList();
            return;
        }
        
        const metadata = await response.json();
        availableTags = metadata.tags || [];
        console.log(`Loaded ${availableTags.length} tags from playbook`);
        
        if (availableTags.length === 0) {
            renderEmptyTagsList();
        } else {
            const tagsSection = document.getElementById('tags-section');
            if (tagsSection) tagsSection.style.display = 'block';
            _renderTagPills();
            syncTagSelectionState();
        }
    } catch (error) {
        console.warn('Failed to load tags:', error);
        renderEmptyTagsList();
    }
}

/**
 * Render empty tags message
 */
function renderEmptyTagsList() {
    const emptyHtml = `
        <div class="tag-checklist-empty">
            <i class="bi bi-tags"></i>
            <div class="small">No tags found</div>
            <div class="text-muted" style="font-size: 0.75rem;">Add tags to your playbook tasks</div>
        </div>
    `;
    const includeChecklist = document.getElementById('include-tags-checklist');
    const skipChecklist = document.getElementById('skip-tags-checklist');
    if (includeChecklist) includeChecklist.innerHTML = emptyHtml;
    if (skipChecklist) skipChecklist.innerHTML = emptyHtml;
}

/**
 * Render tag checklists
 */
function renderTagChecklists() {
    renderTagChecklist('include');
    renderTagChecklist('skip');
}

/**
 * Render a single tag checklist
 */
function renderTagChecklist(type) {
    const container = document.getElementById(`${type}-tags-checklist`);
    if (!container) return;
    const tags = type === 'include' ? selectedIncludeTags : selectedSkipTags;
    const otherTags = type === 'include' ? selectedSkipTags : selectedIncludeTags;
    
    container.innerHTML = availableTags.map(tag => {
        const isChecked = tags.has(tag);
        const isDisabled = otherTags.has(tag);
        const itemClass = isChecked ? `tag-checkbox-item checked-${type}` : 'tag-checkbox-item';
        
        return `
            <div class="${itemClass}">
                <input type="checkbox" 
                       id="${type}-tag-${tag}" 
                       value="${tag}"
                       ${isChecked ? 'checked' : ''}
                       ${isDisabled ? 'disabled' : ''}
                       onchange="handleTagCheckboxChange('${type}', '${tag}', this.checked)">
                <label for="${type}-tag-${tag}">${tag}</label>
            </div>
        `;
    }).join('');
}

/**
 * Handle tag checkbox change
 */
function handleTagCheckboxChange(type, tag, checked) {
    if (type === 'include') {
        if (checked) {
            _includeTags.add(tag);
            _skipTags.delete(tag);
        } else {
            _includeTags.delete(tag);
        }
    } else {
        if (checked) {
            _skipTags.add(tag);
            _includeTags.delete(tag);
        } else {
            _skipTags.delete(tag);
        }
    }

    _renderTagPills();
    syncTagSelectionState();
    updateUploadVisibilityByIncludeTags();
}

/**
 * Update tag count badge
 */
function updateTagCount(type) {
    const tags = type === 'include' ? selectedIncludeTags : selectedSkipTags;
    const badge = document.getElementById(`${type}-tags-count`);
    if (!badge) return;
    badge.textContent = tags.size;
}

/**
 * Update hidden input with tag values
 */
function updateHiddenTagInput(type) {
    const tags = type === 'include' ? selectedIncludeTags : selectedSkipTags;
    const input = document.getElementById(`${type}-tags`);
    if (!input) return;
    input.value = Array.from(tags).join(',');
}

/**
 * Toggle become options
 */
function toggleBecomeOptions() {
    const become = document.getElementById('become').checked;
    const advControls = document.getElementById('advanced-exec-controls');
    const becomeUserSection = document.getElementById('become-user-section');
    
    if (become) {
        advControls.style.display = 'flex';
        becomeUserSection.style.display = 'block';
    } else {
        if (selectedIncludeTags.size === 0 && selectedSkipTags.size === 0 && 
            !document.getElementById('limit-hosts').value) {
            advControls.style.display = 'none';
        }
        becomeUserSection.style.display = 'none';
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
    
    if (targetType === 'localhost') {
        preview.innerHTML = '<span class="target-tag"><i class="bi bi-laptop me-1"></i>localhost</span>';
        updateExecutionContextSummary();
        return;
    }
    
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
        updateExecutionContextSummary();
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
        updateExecutionContextSummary();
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
    updateExecutionContextSummary();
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
        if (['check_mode', 'verbose', 'target_hosts'].includes(input.name)) return;
        
        if (input.type === 'checkbox') {
            variables[input.name] = input.checked;
        } else if (input.value) {
            variables[input.name] = input.type === 'number' ? Number(input.value) : input.value;
        }
    });

    document.querySelectorAll('.file-upload-field').forEach(fieldEl => {
        const varName = fieldEl.dataset.varName;
        const state = _fileUploadState[varName];
        if (!state || !state.files.length) {
            return;
        }
        variables[varName] = state.files.map(file => file.filename);
        variables[`${varName}_paths`] = state.files.map(file => file.path);
        variables[`${varName}_upload_dir`] = state.uploadDir;
    });

    delete variables.target_hosts;
    
    return variables;
}

function getTargetSelection() {
    const targetType = document.getElementById('target-type').value;
    
    if (targetType === 'localhost') {
        return { group: null, hosts: ['localhost'] };
    } else if (targetType === 'group') {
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
// Insights & Tags
// ============================================================================

async function loadInsights() {
    try {
        const response = await fetch(`/api/insights/${PLAYBOOK_NAME}`);
        if (!response.ok) {
            console.warn('[insights] API not available (404), skipping insights');
            return;
        }
        const ins = await response.json();
        _insights = ins;

        const panel = document.getElementById('insights-panel');
        if (panel) panel.style.display = 'block';

        // Summary cards
        _setText('ins-tasks', ins.task_count);
        _setText('ins-roles', ins.roles.length);
        _setText('ins-tags',  ins.tags.length);
        _setText('ins-risky', ins.risky_tasks.length);

        // Warning badge
        if (ins.warnings.length) {
            const wb = document.getElementById('insights-warning-badge');
            if (wb) { wb.classList.remove('d-none'); }
            const wc = document.getElementById('insights-warn-count');
            if (wc) wc.textContent = ins.warnings.length;
        }

        // Approval badge
        if (ins.require_approval) {
            const ab = document.getElementById('insights-approval-badge');
            if (ab) ab.classList.remove('d-none');
        }

        // Warnings detail
        const warnEl = document.getElementById('insights-warnings');
        if (warnEl && ins.warnings.length) {
            warnEl.innerHTML = ins.warnings.map(w => `
                <div class="alert alert-warning py-2 small mb-2">
                    <strong><i class="bi bi-exclamation-triangle me-1"></i>${_esc(w.message)}</strong>
                    <ul class="mb-0 mt-1 ps-3">
                        ${(w.detail || []).slice(0, 5).map(d => `<li>${_esc(d)}</li>`).join('')}
                    </ul>
                </div>`).join('');
        }

        // Roles list
        const rolesEl = document.getElementById('insights-roles-list');
        if (rolesEl && ins.roles.length) {
            rolesEl.innerHTML = '<div class="small text-muted mb-1 mt-1">Roles: ' +
                ins.roles.map(r => `<span class="badge bg-light text-dark border me-1">${_esc(r)}</span>`).join('') +
                '</div>';
        }

        // Tags UI
        if (ins.tags.length) {
            const tagsSection = document.getElementById('tags-section');
            if (tagsSection) tagsSection.style.display = 'block';
            _renderTagPills();
        }

        // Rollback button
        if (ins.has_rollback) {
            const rb = document.getElementById('rollback-btn');
            if (rb) {
                rb.classList.remove('d-none');
                rb.title = ins.rollback_type === 'file'
                    ? 'Run rollback.yml with current inventory & vars'
                    : 'Run playbook with --tags rollback';
            }
        }

    } catch (e) {
        console.warn('[insights] Load failed:', e.message);
    }
}

function toggleInsightsBody() {
    _insightsBodyVisible = !_insightsBodyVisible;
    const body = document.getElementById('insights-body');
    const icon = document.getElementById('insights-toggle-icon');
    if (body) body.style.display = _insightsBodyVisible ? 'block' : 'none';
    if (icon) {
        icon.className = _insightsBodyVisible
            ? 'bi bi-chevron-up' : 'bi bi-chevron-down';
    }
}

function _renderTagPills() {
    const tags = (_insights && Array.isArray(_insights.tags) && _insights.tags.length)
        ? _insights.tags
        : availableTags;
    _renderContainer('include-tags-container', tags, 'include');
    _renderContainer('skip-tags-container',    tags, 'skip');
    _updateTagCount();
    updateUploadVisibilityByIncludeTags();
}

function _renderContainer(containerId, tags, mode) {
    const el = document.getElementById(containerId);
    if (!el) return;
    if (!tags.length) { el.innerHTML = '<span class="text-muted small">No tags found in playbook</span>'; return; }

    el.innerHTML = tags.map(t => {
        const active = mode === 'include' ? _includeTags.has(t) : _skipTags.has(t);
        const cls    = mode === 'include'
            ? (active ? 'btn-success'  : 'btn-outline-secondary')
            : (active ? 'btn-danger'   : 'btn-outline-secondary');
        return `<button type="button" class="btn btn-sm ${cls} me-1 mb-1"
                        onclick="toggleTag('${_esc(t)}','${mode}')">${_esc(t)}</button>`;
    }).join('');
}

function toggleTag(tag, mode) {
    if (mode === 'include') {
        if (_includeTags.has(tag)) _includeTags.delete(tag); else { _includeTags.add(tag); _skipTags.delete(tag); }
    } else {
        if (_skipTags.has(tag))    _skipTags.delete(tag);    else { _skipTags.add(tag);    _includeTags.delete(tag); }
    }
    _renderTagPills();
    syncTagSelectionState();
}

function _updateTagCount() {
    const total = _includeTags.size + _skipTags.size;
    const el = document.getElementById('tags-active-count');
    if (el) el.textContent = total ? `${total} active` : '0 active';
}

// ============================================================================
// Rollback Execution
// ============================================================================

async function executeRollback() {
    if (!_insights) { showToast('Insights not loaded', 'warning'); return; }
    if (!confirm('Run rollback for this playbook?')) return;

    const targets        = getTargetSelection();
    const variables      = getFormVariables();
    const useMasterInv   = document.getElementById('use-master-inventory')?.checked || false;

    let playbookFile = PLAYBOOK_MAIN_FILE;
    let rollbackTags = null;

    if (_insights.rollback_type === 'file') {
        playbookFile = 'rollback.yml';
    } else {
        rollbackTags = ['rollback'];
    }

    await runExecution(
        PLAYBOOK_NAME, playbookFile, targets, variables,
        false, 0, useMasterInv, rollbackTags, null
    );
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
    
    await runExecution(PLAYBOOK_NAME, playbookFile, targets, variables, false, 0, useMasterInventory, null, null);
}

async function runExecution(playbookName, playbookFile, targets, variables, checkMode, verbose,
                             useMasterInventory = false, tags = null, skipTags = null) {
    isExecuting = true;
    abortController = new AbortController();
    const startTime = Date.now();

    _lastRunParams = { playbookName, playbookFile, targets, variables,
                       checkMode, verbose, useMasterInventory, tags, skipTags };

    const rerunBtn = document.getElementById('rerun-btn');
    if (rerunBtn) rerunBtn.style.display = 'none';
    const reloadBtn = document.getElementById('reload-page-btn');
    if (reloadBtn) reloadBtn.style.display = 'none';

    try {
        enterExecutionMode();

        console.log('[runExecution] Sending POST /api/execute/async for:', playbookName);
        const response = await fetch('/api/execute/async', {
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
                use_master_inventory: useMasterInventory,
                tags: tags && tags.length ? tags : null,
                skip_tags: skipTags && skipTags.length ? skipTags : null,
            }),
            signal: abortController.signal
        });

        let result;
        const contentType = response.headers.get('content-type') || '';
        if (contentType.includes('application/json')) {
            result = await response.json();
        } else {
            const text = await response.text();
            throw new Error('Server returned non-JSON response (status ' + response.status + '). Possible auth redirect. Response: ' + text.substring(0, 200));
        }

        if (!response.ok) {
            throw new Error(result.detail || 'Execution failed (HTTP ' + response.status + ')');
        }

        currentExecutionId = result.execution_id;
        if (result.status === 'pending_approval') {
            appendOutput(result.stdout || 'Queued for approval.');
            updateStatus('pending_approval', '—');
            showToast('Execution queued — awaiting admin approval', 'warning');
            document.getElementById('console-footer').style.display = 'flex';
            const reloadBtnPending = document.getElementById('reload-page-btn');
            if (reloadBtnPending) reloadBtnPending.style.display = 'inline-flex';
            isExecuting = false;
            abortController = null;
            currentExecutionId = null;
            exitExecutionMode();
            return;
        }
        appendOutput(`[INFO] Execution started (${result.execution_id})...\n`);
        updateStatus('running', '0.0s');
        await pollExecutionOutput(result.execution_id, playbookName, startTime);

    } catch (error) {
        if (error.name === 'AbortError') {
            appendOutput('\n\n*** Execution stopped by user ***');
            updateStatus('cancelled', ((Date.now() - startTime) / 1000).toFixed(1) + 's');
            showToast('Execution stopped', 'warning');
        } else {
            console.error('Execution error:', error);
            appendOutput('Error: ' + error.message);
            updateStatus('failed', ((Date.now() - startTime) / 1000).toFixed(1) + 's');
            showToast('Execution error: ' + error.message, 'error');
        }
        const rerunBtnErr = document.getElementById('rerun-btn');
        if (rerunBtnErr) rerunBtnErr.style.display = 'inline-flex';
        const reloadBtnErr = document.getElementById('reload-page-btn');
        if (reloadBtnErr) reloadBtnErr.style.display = 'inline-flex';
    } finally {
        if (!executionPollTimer) {
            isExecuting = false;
            abortController = null;
            currentExecutionId = null;
            exitExecutionMode();
        }
    }
}

async function pollExecutionOutput(executionId, playbookName, startTime) {
    let lastStdout = '';
    let lastStderr = '';

    const finishExecution = (status, duration, generatedFiles = []) => {
        if (executionPollTimer) {
            clearTimeout(executionPollTimer);
            executionPollTimer = null;
        }
        updateStatus(status, duration);
        if (generatedFiles && generatedFiles.length) {
            showGeneratedFilesBar(generatedFiles, playbookName, executionId);
        } else {
            clearGeneratedFilesBar();
        }
        const rerunBtnPost = document.getElementById('rerun-btn');
        if (rerunBtnPost) rerunBtnPost.style.display = 'inline-flex';
        const reloadBtnPost = document.getElementById('reload-page-btn');
        if (reloadBtnPost) reloadBtnPost.style.display = 'inline-flex';
        isExecuting = false;
        abortController = null;
        currentExecutionId = null;
        exitExecutionMode();
    };

    const tick = async () => {
        try {
            const response = await fetch(`/api/execute/history/${encodeURIComponent(executionId)}`);
            if (response.status === 404) {
                executionPollTimer = setTimeout(tick, 500);
                return;
            }
            if (!response.ok) throw new Error(`Polling failed (${response.status})`);
            const result = await response.json();

            if (result.stdout && result.stdout.length > lastStdout.length) {
                appendOutput(result.stdout.slice(lastStdout.length));
                lastStdout = result.stdout;
            }
            if (result.stderr && result.stderr.length > lastStderr.length) {
                const delta = result.stderr.slice(lastStderr.length);
                appendOutput((lastStderr ? '' : '\n\n─── STDERR ───\n') + delta);
                lastStderr = result.stderr;
            }

            const duration = result.duration ? result.duration.toFixed(1) + 's' :
                ((Date.now() - startTime) / 1000).toFixed(1) + 's';

            if (['success', 'failed', 'cancelled'].includes(result.status)) {
                if (result.status === 'success') showToast('Playbook executed successfully', 'success');
                else if (result.status === 'cancelled') showToast('Playbook execution cancelled', 'warning');
                else showToast('Playbook execution failed', 'error');
                finishExecution(result.status, duration, result.generated_files || []);
                return;
            }

            updateStatus(result.status, duration);
        } catch (error) {
            appendOutput(`\n[UI ERROR] ${error.message}\n`);
            finishExecution('failed', ((Date.now() - startTime) / 1000).toFixed(1) + 's');
            return;
        }

        executionPollTimer = setTimeout(tick, 1000);
    };

    executionPollTimer = setTimeout(tick, 0);
    return;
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
    const toggleFormBtn = document.getElementById('toggle-form-btn');
    if (toggleFormBtn) toggleFormBtn.style.display = 'inline-flex';
    const consoleFooter = document.getElementById('console-footer');
    if (consoleFooter) consoleFooter.style.display = 'flex';
    const stopBtn = document.getElementById('stop-btn');
    if (stopBtn) stopBtn.style.display = 'inline-flex';
    const reloadBtn = document.getElementById('reload-page-btn');
    if (reloadBtn) reloadBtn.style.display = 'none';
    
    // Expand console
    const consoleBody = document.getElementById('console-body');
    if (consoleBody) consoleBody.classList.add('expanded');
    consoleExpanded = true;
    
    // Update UI
    const executeBtn = document.getElementById('execute-btn');
    if (executeBtn) {
        executeBtn.disabled = true;
        executeBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-2"></span>Executing...';
    }
    const execIndicator = document.getElementById('execution-indicator');
    if (execIndicator) execIndicator.classList.remove('d-none');
    
    // Clear and show console
    clearOutput();
    showOutput();
    updateStatus('running', '...');
}

function exitExecutionMode() {
    const executeBtn = document.getElementById('execute-btn');
    if (executeBtn) {
        executeBtn.disabled = false;
        executeBtn.innerHTML = '<i class="bi bi-play-fill me-2"></i>Execute Playbook';
    }
    const execIndicator = document.getElementById('execution-indicator');
    if (execIndicator) execIndicator.classList.add('d-none');
    
    // Hide and reset stop button
    const stopBtn = document.getElementById('stop-btn');
    if (stopBtn) {
        stopBtn.style.display = 'none';
        stopBtn.disabled = false;
        stopBtn.innerHTML = '<i class="bi bi-stop-fill me-1"></i>Stop';
    }
}

// ============================================================================
// Console Management
// ============================================================================

function toggleConsoleExpand() {
    const consoleBody = document.getElementById('console-body');
    const btn = document.getElementById('expand-console-btn');
    if (!consoleBody) return;
    
    consoleExpanded = !consoleExpanded;
    
    if (consoleExpanded) {
        consoleBody.classList.add('expanded');
        if (btn) btn.innerHTML = '<i class="bi bi-arrows-angle-contract"></i>';
        collapseAllSections();
    } else {
        consoleBody.classList.remove('expanded');
        if (btn) btn.innerHTML = '<i class="bi bi-arrows-fullscreen"></i>';
    }
}

function showOutput() {
    const placeholder = document.getElementById('console-placeholder');
    const content = document.getElementById('console-content');
    if (placeholder) placeholder.style.display = 'none';
    if (content) content.style.display = 'block';
}

function clearOutput() {
    const content = document.getElementById('console-content');
    const placeholder = document.getElementById('console-placeholder');
    const footer = document.getElementById('console-footer');
    const toggleBtn = document.getElementById('toggle-form-btn');
    const rerunBtn  = document.getElementById('rerun-btn');
    const reloadBtn = document.getElementById('reload-page-btn');
    if (content) { content.textContent = ''; content.style.display = 'none'; }
    if (placeholder) placeholder.style.display = 'flex';
    if (footer) footer.style.display = 'none';
    if (toggleBtn) toggleBtn.style.display = 'none';
    if (rerunBtn)  rerunBtn.style.display  = 'none';
    if (reloadBtn) reloadBtn.style.display = 'none';
    clearGeneratedFilesBar();
}

function reloadPlaybookPage() {
    window.location.reload();
}

/**
 * Rerun the last executed playbook with the exact same parameters.
 */
function rerunPlaybook() {
    if (!_lastRunParams) {
        showToast('No previous run to replay', 'warning');
        return;
    }
    if (isExecuting) {
        showToast('A playbook is already running', 'warning');
        return;
    }
    const p = _lastRunParams;
    runExecution(
        p.playbookName, p.playbookFile, p.targets, p.variables,
        p.checkMode, p.verbose, p.useMasterInventory, p.tags, p.skipTags
    );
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
        'running':          'Executing...',
        'success':          'Completed Successfully',
        'failed':           'Execution Failed',
        'cancelled':        'Execution Stopped',
        'pending_approval': 'Awaiting Approval',
    };
    
    text.textContent = statusLabels[status] || status;
    
    if (duration) {
        durationSpan.textContent = duration;
    }
}

// â”€â”€ Shared helpers â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

function _setText(id, val) {
    const el = document.getElementById(id);
    if (el) el.textContent = val;
}

function _esc(s) {
    return s == null ? '' : String(s)
        .replace(/&/g, '&amp;').replace(/</g, '&lt;')
        .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

// â”€â”€ Generated Files bar â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

/**
 * Show the generated-files bar below the console after a run.
 * @param {Array}  files       [{name, original_path, size, content_type}]
 * @param {string} playbook    playbook name
 * @param {string} executionId execution ID from the result
 */
function showGeneratedFilesBar(files, playbook, executionId) {
    const bar       = document.getElementById('generated-files-bar');
    const countEl   = document.getElementById('gen-files-count');
    const listEl    = document.getElementById('gen-files-list');
    if (!bar || !listEl) return;

    countEl.textContent = files.length;
    listEl.innerHTML = files.map(f => {
        const base   = `/api/logs/files/${encodeURIComponent(playbook)}/` +
                       `${encodeURIComponent(executionId)}/${encodeURIComponent(f.name)}`;
        const dlUrl  = base + '/download';
        const isText = (f.content_type || '').startsWith('text/') ||
                       /\.(txt|csv|json|xml|html|log|ini|cfg|md|rst)$/i.test(f.name);
        const size   = _humanSize(f.size || 0);
        const icon   = _fileIcon(f.name);

        return `<div class="border rounded px-2 py-1 d-flex align-items-center gap-2 bg-white" style="font-size:0.85rem">
            <i class="bi ${icon} text-success"></i>
            <span class="fw-medium">${_esc(f.name)}</span>
            <span class="text-muted">${size}</span>
            ${isText ? `<a href="${base}" target="_blank" class="btn btn-xs btn-outline-info py-0 px-1" style="font-size:0.75rem" title="Preview">
                <i class="bi bi-eye"></i></a>` : ''}
            <a href="${dlUrl}" class="btn btn-xs btn-outline-primary py-0 px-1" style="font-size:0.75rem" title="Download">
                <i class="bi bi-download"></i></a>
        </div>`;
    }).join('');

    bar.classList.remove('d-none');
}

function clearGeneratedFilesBar() {
    const bar = document.getElementById('generated-files-bar');
    if (bar) bar.classList.add('d-none');
}

function _humanSize(bytes) {
    if (bytes < 1024)      return bytes + ' B';
    if (bytes < 1048576)   return (bytes / 1024).toFixed(1) + ' KB';
    return (bytes / 1048576).toFixed(1) + ' MB';
}

function _fileIcon(name) {
    const ext = (name.split('.').pop() || '').toLowerCase();
    return ({
        txt: 'bi-file-text',    csv: 'bi-filetype-csv',   json: 'bi-filetype-json',
        xml: 'bi-filetype-xml', html: 'bi-filetype-html',  pdf: 'bi-filetype-pdf',
        zip: 'bi-file-zip',     gz:  'bi-file-zip',        tar:  'bi-file-zip',
        pem: 'bi-file-lock',    crt: 'bi-file-lock',       key:  'bi-file-lock',
        log: 'bi-journal-text',
    })[ext] || 'bi-file-earmark';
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

// ============================================================================
// Schedule Run
// ============================================================================

function openScheduleModal() {
    // Default date = tomorrow, time = 08:00
    const tomorrow = new Date();
    tomorrow.setDate(tomorrow.getDate() + 1);
    const dateEl = document.getElementById('schedule-date');
    if (dateEl && !dateEl.value) {
        dateEl.value = tomorrow.toISOString().split('T')[0];
    }

    // Pre-fill summary from the live form state
    _updateScheduleSummary();

    // Reset error banner
    const errEl = document.getElementById('schedule-error');
    if (errEl) errEl.classList.add('d-none');

    new bootstrap.Modal(document.getElementById('scheduleModal')).show();
}

function _updateScheduleSummary() {
    const targets  = getTargetSelection();
    const vars     = getFormVariables();
    const checkMode = document.getElementById('check-mode')?.checked || false;
    const verbose  = parseInt(document.getElementById('verbose')?.value || '0');
    const useMaster = document.getElementById('use-master-inventory')?.checked || false;

    // Playbook
    const sumPlaybook = document.getElementById('sched-sum-playbook');
    if (sumPlaybook) sumPlaybook.textContent = PLAYBOOK_NAME;

    // Target
    const targetType = document.getElementById('target-type')?.value || 'all';
    let targetLabel = 'All hosts';
    if (targetType === 'group' && targets.group) {
        targetLabel = `Group: ${targets.group}`;
    } else if (targetType === 'hosts' && targets.hosts?.length) {
        targetLabel = targets.hosts.join(', ');
    }
    const sumTarget = document.getElementById('sched-sum-target');
    if (sumTarget) sumTarget.textContent = targetLabel;

    // Options
    const optParts = [];
    if (checkMode)  optParts.push('Dry Run');
    if (verbose > 0) optParts.push(`-${'v'.repeat(verbose)}`);
    if (useMaster)  optParts.push('Master Inv.');
    const sumOptions = document.getElementById('sched-sum-options');
    if (sumOptions) sumOptions.textContent = optParts.length ? optParts.join(', ') : 'Default';

    // Variables
    const varsRow = document.getElementById('sched-sum-vars-row');
    const sumVars = document.getElementById('sched-sum-vars');
    const hasVars = vars && Object.keys(vars).length > 0;
    if (varsRow) varsRow.style.display = hasVars ? 'block' : 'none';
    if (sumVars && hasVars) sumVars.textContent = JSON.stringify(vars, null, 2);
}

function toggleCronField() {
    const recurrence = document.getElementById('schedule-recurrence')?.value;
    const cronField  = document.getElementById('cron-field');
    if (cronField) cronField.style.display = recurrence === 'cron' ? 'block' : 'none';
}

async function submitSchedule() {
    const errEl    = document.getElementById('schedule-error');
    const submitBtn = document.getElementById('schedule-submit-btn');

    const date       = document.getElementById('schedule-date')?.value;
    const time       = document.getElementById('schedule-time')?.value;
    const recurrence = document.getElementById('schedule-recurrence')?.value;
    const cron       = document.getElementById('schedule-cron')?.value?.trim();
    const label      = document.getElementById('schedule-label')?.value?.trim();

    // Validate
    if (!date || !time) {
        if (errEl) { errEl.textContent = 'Date and time are required.'; errEl.classList.remove('d-none'); }
        return;
    }
    if (recurrence === 'cron' && !cron) {
        if (errEl) { errEl.textContent = 'Enter a cron expression (e.g. 0 8 * * 1).'; errEl.classList.remove('d-none'); }
        return;
    }
    if (errEl) errEl.classList.add('d-none');

    // Collect current form state
    const targets       = getTargetSelection();
    const variables     = getFormVariables();
    const checkMode     = document.getElementById('check-mode')?.checked || false;
    const verbose       = parseInt(document.getElementById('verbose')?.value || '0');
    const useMasterInv  = document.getElementById('use-master-inventory')?.checked || false;

    const job = {
        id:                   '',
        playbook:             PLAYBOOK_NAME,
        playbook_file:        PLAYBOOK_MAIN_FILE,
        date,
        time,
        recurrence,
        cron:                 recurrence === 'cron' ? cron : null,
        label:                label || PLAYBOOK_NAME,
        hosts:                targets.hosts,
        group:                targets.group,
        extra_vars:           variables,
        check_mode:           checkMode,
        verbose,
        use_master_inventory: useMasterInv,
    };

    if (submitBtn) { submitBtn.disabled = true; submitBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Savingâ€¦'; }

    try {
        const resp = await fetch('/api/schedules', {
            method:  'POST',
            headers: { 'Content-Type': 'application/json' },
            body:    JSON.stringify(job),
        });

        if (resp.ok) {
            bootstrap.Modal.getInstance(document.getElementById('scheduleModal'))?.hide();
            showToast('Playbook scheduled successfully', 'success');
        } else {
            const err = await resp.json().catch(() => ({}));
            const msg = err.detail || `Server error (${resp.status})`;
            if (errEl) { errEl.textContent = msg; errEl.classList.remove('d-none'); }
            showToast('Schedule failed: ' + msg, 'error');
        }
    } catch (e) {
        const msg = 'Network error: ' + e.message;
        if (errEl) { errEl.textContent = msg; errEl.classList.remove('d-none'); }
        showToast(msg, 'error');
    } finally {
        if (submitBtn) { submitBtn.disabled = false; submitBtn.innerHTML = '<i class="bi bi-calendar-check me-1"></i>Save Schedule'; }
    }
}
// ============================================================================
// Vault Field Integration  (type: vault in ui_schema.yml)
// ============================================================================

async function initVaultFields() {
    // Load vault list for every .vault-field on the page
    const fields = document.querySelectorAll('.vault-field');
    if (!fields.length) return;
    try {
        const vaults = await fetch('/api/vault/').then(r => r.json());
        fields.forEach(f => {
            const name   = f.dataset.varName;
            const sel    = document.getElementById(`vf-vault-${name}`);
            if (!sel) return;
            vaults.forEach(v => {
                const opt = document.createElement('option');
                opt.value = v.name;
                opt.textContent = v.name;
                sel.appendChild(opt);
            });
        });
    } catch (e) {
        console.warn('[vault-fields] Could not load vault list:', e.message);
    }
}

function onVaultFieldVaultChange(fieldName) {
    const vault   = document.getElementById(`vf-vault-${fieldName}`)?.value;
    const keyWrap = document.getElementById(`vf-key-wrap-${fieldName}`);
    const ok      = document.getElementById(`vf-ok-${fieldName}`);
    if (keyWrap) keyWrap.style.display = 'none';
    if (ok)      ok.classList.add('d-none');
    document.getElementById(`var-${fieldName}`).value = '';
    if (!vault) return;

    // Show the global vault unlock modal; on success, load keys
    window.vaultPromptUnlock(vault)
        .then(pw => fetch(`/api/vault/${encodeURIComponent(vault)}/keys`, {
            method:  'POST',
            headers: {'Content-Type': 'application/json'},
            body:    JSON.stringify({password: pw}),
        }).then(r => { if (!r.ok) throw new Error('Wrong password'); return r.json(); }))
        .then(keys => {
            const keySel = document.getElementById(`vf-key-${fieldName}`);
            if (!keySel || !keyWrap) return;
            keySel.innerHTML = '<option value="">Select secret keyâ€¦</option>' +
                keys.map(k => `<option value="${_esc(k.key)}">${_esc(k.key)}\u2002(${_esc(k.type)})</option>`).join('');
            keyWrap.style.display = 'block';
        })
        .catch(e => {
            if (e.message !== 'cancelled') showToast(e.message || 'Failed to load vault keys', 'error');
            const sel = document.getElementById(`vf-vault-${fieldName}`);
            if (sel) sel.value = '';
        });
}

// onVaultFieldPwChange: superseded by global modal (vault-session.js)
function onVaultFieldPwChange(fieldName) { /* no-op â€” handled by vaultPromptUnlock */ }

function onVaultKeySelected(fieldName) {
    const vault  = document.getElementById(`vf-vault-${fieldName}`)?.value;
    const key    = document.getElementById(`vf-key-${fieldName}`)?.value;
    const hidden = document.getElementById(`var-${fieldName}`);
    const ok     = document.getElementById(`vf-ok-${fieldName}`);

    if (vault && key) {
        // Store a reference string â€” actual value is injected server-side or fetched just before execution
        hidden.value = `__vault_ref__:${vault}:${key}`;
        ok.classList.remove('d-none');
    } else {
        hidden.value = '';
        ok.classList.add('d-none');
    }
}

// ============================================================================
// SSH Config Section
// ============================================================================

// State: SSH credentials resolved just before execution
let _sshCreds = null;   // {ansible_user, ansible_password|ansible_ssh_private_key, ansible_become_password}

async function initSshSection() {
    // Populate vault selects
    try {
        const vaults = await fetch('/api/vault/').then(r => r.json());
        const sel = document.getElementById('ssh-vault-name');
        if (!sel) return;
        vaults.forEach(v => {
            const opt = document.createElement('option');
            opt.value = v.name;
            opt.textContent = v.name;
            sel.appendChild(opt);
        });
    } catch {}
}

function onSshModeChange() {
    const mode = document.querySelector('input[name="ssh-mode"]:checked')?.value || 'none';
    document.getElementById('ssh-vault-panel').style.display  = mode === 'vault'  ? 'block' : 'none';
    document.getElementById('ssh-manual-panel').style.display = mode === 'manual' ? 'block' : 'none';
    const badge = document.getElementById('ssh-active-badge');
    if (badge) badge.classList.toggle('d-none', mode === 'none');
    _sshCreds = null;
    updateExecutionContextSummary();
}

function onSshVaultChange() {
    const vault = document.getElementById('ssh-vault-name')?.value;
    document.getElementById('ssh-vault-fields').style.display = 'none';
    document.getElementById('ssh-test-col').style.display     = 'none';
    _sshCreds = null;
    updateExecutionContextSummary();
    if (!vault) return;

    // Show the global vault unlock modal; on success, populate key mappings
    window.vaultPromptUnlock(vault)
        .then(pw => fetch(`/api/vault/${encodeURIComponent(vault)}/keys`, {
            method:  'POST',
            headers: {'Content-Type': 'application/json'},
            body:    JSON.stringify({password: pw}),
        }).then(r => { if (!r.ok) throw new Error('Wrong password'); return r.json(); }))
        .then(keys => {
            _populateSshKeySelects(keys);
            document.getElementById('ssh-vault-fields').style.display = 'block';
            document.getElementById('ssh-test-col').style.display     = 'block';
        })
        .catch(e => {
            if (e.message !== 'cancelled') showToast(e.message, 'error');
            const sel = document.getElementById('ssh-vault-name');
            if (sel) sel.value = '';
        });
}

// onSshVaultPwChange: superseded by global modal (vault-session.js)
function onSshVaultPwChange() { /* no-op â€” handled by vaultPromptUnlock */ }

function _populateSshKeySelects(keys) {
    const ids = ['ssh-user-key', 'ssh-password-key', 'ssh-privkey-key', 'ssh-become-key'];
    const NONE = '<option value="">â€” not mapped â€”</option>';
    const AUTO = {
        'ssh-user-key':     ['ansible_user',                 'user',         'ssh_user'],
        'ssh-password-key': ['ansible_password',             'ssh_password', 'password'],
        'ssh-privkey-key':  ['ansible_ssh_private_key',      'private_key',  'ssh_key'],
        'ssh-become-key':   ['ansible_become_password',      'become_pass',  'sudo_password'],
    };
    ids.forEach(id => {
        const sel = document.getElementById(id);
        if (!sel) return;
        sel.innerHTML = NONE + keys.map(k =>
            `<option value="${_esc(k.key)}">${_esc(k.key)}  (${_esc(k.type)})</option>`
        ).join('');
        // Auto-select if name matches a known pattern
        const matches = AUTO[id] || [];
        for (const k of keys) {
            if (matches.includes(k.key.toLowerCase())) {
                sel.value = k.key;
                break;
            }
        }
    });
}

function onSshAuthTypeChange() {
    const type = document.getElementById('ssh-auth-type')?.value;
    document.getElementById('ssh-pw-key-col')?.classList.toggle('d-none', type !== 'password');
    document.getElementById('ssh-privkey-key-col')?.classList.toggle('d-none', type !== 'key');
    updateExecutionContextSummary();
}

function onSshManualAuthChange() {
    const type = document.getElementById('ssh-manual-auth')?.value;
    document.getElementById('ssh-manual-pw-col')?.classList.toggle('d-none', type !== 'password');
    document.getElementById('ssh-manual-key-col')?.classList.toggle('d-none', type !== 'key');
    updateExecutionContextSummary();
}

function updateExecutionContextSummary() {
    const targetSummaryEl = document.getElementById('execution-context-summary-targets');
    const sourceSummaryEl = document.getElementById('execution-context-summary-source');
    const sshSummaryEl = document.getElementById('execution-context-summary-ssh');
    if (!targetSummaryEl || !sourceSummaryEl || !sshSummaryEl) return;

    const useMaster = document.getElementById('use-master-inventory')?.checked || false;
    sourceSummaryEl.textContent = useMaster ? 'Master inventory' : 'Playbook inventory';

    const targetType = document.getElementById('target-type')?.value || 'all';
    const groupName = document.getElementById('target-group')?.value || '';
    const selectedHosts = Array.from(document.querySelectorAll('.host-checkbox:checked')).map(cb => cb.value);
    const inventory = window.currentInventory;

    if (targetType === 'localhost') {
        targetSummaryEl.textContent = 'Localhost';
    } else if (targetType === 'group') {
        if (!groupName) {
            targetSummaryEl.textContent = 'No group selected';
        } else {
            const group = inventory?.groups?.find(g => g.name === groupName);
            const count = group?.hosts?.length || 0;
            targetSummaryEl.textContent = `${groupName} (${count} host${count === 1 ? '' : 's'})`;
        }
    } else if (targetType === 'hosts') {
        targetSummaryEl.textContent = selectedHosts.length
            ? `${selectedHosts.length} host${selectedHosts.length === 1 ? '' : 's'} selected`
            : 'No hosts selected';
    } else {
        const count = inventory?.hosts?.length || 0;
        targetSummaryEl.textContent = count ? `All hosts (${count})` : 'All hosts';
    }

    const sshMode = document.querySelector('input[name="ssh-mode"]:checked')?.value || 'none';
    if (sshMode === 'vault') {
        const vault = document.getElementById('ssh-vault-name')?.value || 'No vault selected';
        const authType = document.getElementById('ssh-auth-type')?.value || 'password';
        sshSummaryEl.textContent = vault ? `Vault: ${vault} (${authType})` : 'Vault credentials';
    } else if (sshMode === 'manual') {
        const user = document.getElementById('ssh-manual-user')?.value.trim();
        const authType = document.getElementById('ssh-manual-auth')?.value || 'password';
        sshSummaryEl.textContent = user ? `Manual: ${user} (${authType})` : `Manual input (${authType})`;
    } else {
        sshSummaryEl.textContent = 'No SSH credentials selected';
    }
}

async function testSshConnection() {
    const creds = await _resolveSshCreds();
    if (!creds) { showToast('Configure SSH credentials first', 'warning'); return; }

    const btn = document.getElementById('ssh-test-btn');
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Testingâ€¦';

    const statusEl = document.getElementById('ssh-status');

    try {
        const r = await fetch('/api/executor/test-ssh', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify(creds),
        });
        const j = await r.json();
        if (r.ok && j.status === 'ok') {
            statusEl.innerHTML = '<span class="text-success small"><i class="bi bi-check-circle me-1"></i>SSH connection successful</span>';
        } else {
            statusEl.innerHTML = `<span class="text-danger small"><i class="bi bi-x-circle me-1"></i>${_esc(j.detail || 'Connection failed')}</span>`;
        }
    } catch (e) {
        statusEl.innerHTML = `<span class="text-danger small"><i class="bi bi-x-circle me-1"></i>${_esc(e.message)}</span>`;
    } finally {
        btn.disabled = false;
        btn.innerHTML = '<i class="bi bi-lightning me-1"></i>Test Connection';
    }
}

/**
 * Resolve SSH credentials from vault or manual input.
 * Returns extra_vars dict to merge into playbook execution, or null if SSH is disabled.
 * Private keys are fetched from vault and passed as a special marker handled by the executor.
 */
async function _resolveSshCreds() {
    const mode = document.querySelector('input[name="ssh-mode"]:checked')?.value || 'none';
    if (mode === 'none') return null;

    if (mode === 'manual') {
        const user    = document.getElementById('ssh-manual-user')?.value.trim();
        const authType = document.getElementById('ssh-manual-auth')?.value;
        const become  = document.getElementById('ssh-manual-become')?.value;
        const creds   = {};
        if (user)   creds.ansible_user = user;
        if (become) creds.ansible_become_password = become;
        if (authType === 'password') {
            const pw = document.getElementById('ssh-manual-password')?.value;
            if (pw) creds.ansible_password = pw;
        } else {
            const key = document.getElementById('ssh-manual-privkey')?.value.trim();
            if (key) creds.__ssh_private_key_content = key;
        }
        return Object.keys(creds).length ? creds : null;
    }

    // Vault mode
    const vault    = document.getElementById('ssh-vault-name')?.value;
    const authType = document.getElementById('ssh-auth-type')?.value;
    const userKey   = document.getElementById('ssh-user-key')?.value;
    const pwKey     = document.getElementById('ssh-password-key')?.value;
    const privKey   = document.getElementById('ssh-privkey-key')?.value;
    const becomeKey = document.getElementById('ssh-become-key')?.value;

    if (!vault) return null;

    // Get password from session; prompt via modal if not cached
    let vaultPw = (typeof window.vaultGetSessionPassword === 'function')
        ? window.vaultGetSessionPassword(vault) : null;
    if (!vaultPw) {
        try { vaultPw = await window.vaultPromptUnlock(vault); }
        catch (e) { return null; }
    }
    if (!vaultPw) return null;

    const creds = {};
    const fetchKey = async (k) => {
        if (!k) return null;
        const r = await fetch(`/api/vault/${encodeURIComponent(vault)}/get-variable`, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({password: vaultPw, variable: k}),
        });
        if (!r.ok) throw new Error(`Failed to fetch key "${k}" from vault`);
        return (await r.json()).value;
    };

    try {
        if (userKey)   creds.ansible_user                = await fetchKey(userKey);
        if (becomeKey) creds.ansible_become_password     = await fetchKey(becomeKey);
        if (authType === 'password' && pwKey) {
            creds.ansible_password = await fetchKey(pwKey);
        } else if (authType === 'key' && privKey) {
            // Pass key content with a special prefix; executor writes it to a temp file
            creds.__ssh_private_key_content = await fetchKey(privKey);
        }
    } catch (e) {
        showToast(e.message, 'error');
        return null;
    }

    return Object.keys(creds).length ? creds : null;
}

// ============================================================================
// Patched executePlaybook â€” injects SSH creds before execution
// ============================================================================
const _origExecutePlaybook = executePlaybook;  // save original

async function executePlaybook(event) {
    if (event) event.preventDefault();
    if (isExecuting) { showToast('A playbook is already running', 'warning'); return; }

    try {
        const targets  = getTargetSelection();
        let   variables = getFormVariables();
        const checkMode = document.getElementById('check-mode')?.checked || false;
        const verbose   = parseInt(document.getElementById('verbose')?.value || '0');
        const useMasterInventory = document.getElementById('use-master-inventory')?.checked || false;
        const tags      = _includeTags.size ? [..._includeTags] : null;
        const skipTags  = _skipTags.size    ? [..._skipTags]    : null;

        // Validate required file upload fields before attempting execution
        const requiredFileFields = document.querySelectorAll('.file-upload-field[data-required="true"]');
        for (const fieldEl of requiredFileFields) {
            const varName = fieldEl.dataset.varName;
            const state = _fileUploadState[varName];
            if (!state || !state.files.length) {
                showToast(`Required file field "${varName}" has no uploaded files`, 'error');
                return;
            }
        }

        // Resolve vault field references (type: vault) â€” fetch actual values before execution
        for (const key of Object.keys(variables)) {
            const val = variables[key];
            if (typeof val === 'string' && val.startsWith('__vault_ref__:')) {
                const parts = val.split(':');
                const vName = parts[1];
                const vKey  = parts.slice(2).join(':');
                if (!vName || !vKey) continue;
                try {
                    const pw = await window.vaultPromptUnlock(vName);
                    const r  = await fetch(`/api/vault/${encodeURIComponent(vName)}/get-variable`, {
                        method:  'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body:    JSON.stringify({ password: pw, variable: vKey }),
                    });
                    const j = await r.json();
                    if (!r.ok) throw new Error(j.detail || 'Failed to get vault key');
                    variables[key] = j.value;
                } catch (e) {
                    if (e.message !== 'cancelled') showToast(`Vault key (${key}): ${e.message}`, 'error');
                    return;  // Abort execution
                }
            }
        }

        // Resolve SSH credentials and merge into extra_vars
        const sshCreds = await _resolveSshCreds();
        if (sshCreds) {
            variables = {...variables, ...sshCreds};
        }

        await runExecution(PLAYBOOK_NAME, PLAYBOOK_MAIN_FILE, targets, variables,
                           checkMode, verbose, useMasterInventory, tags, skipTags);
    } catch (err) {
        console.error('[executePlaybook] Unexpected error:', err);
        showOutput();
        appendOutput('\n\n[UI ERROR] Failed to start execution: ' + err.message + '\n\nCheck your browser console (F12) for details.');
        updateStatus('failed', '0s');
        document.getElementById('console-footer').style.display = 'flex';
        isExecuting = false;
        abortController = null;
    }
}
// ============================================================================
// YAML Editor Functions
// ============================================================================

async function showEditYAMLModal() {
    if (!window.playbookCodeEditor) {
        showToast('File editor is not available on this page', 'error');
        return;
    }
    await window.playbookCodeEditor.open('main.yml');
}
