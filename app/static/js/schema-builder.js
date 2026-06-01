/**
 * Schema Builder - Variable detection and UI schema generation
 */

let schemaData = [];
let schemaUploadsEnabled = false;
let schemaUploadsDestinationDir = '';
let schemaUploadsAllowedTags = [];
let schemaAvailableTags = [];

function parseUploadsConfigFromYaml(yamlText) {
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

function normalizeTagList(tags) {
    const seen = new Set();
    return (tags || [])
        .map(t => String(t || '').trim())
        .filter(t => t.length > 0)
        .filter(t => {
            const key = t.toLowerCase();
            if (seen.has(key)) return false;
            seen.add(key);
            return true;
        });
}

async function loadSchemaAvailableTags() {
    try {
        const response = await fetch(`/api/playbooks/${encodeURIComponent(PLAYBOOK_NAME)}/metadata`);
        if (!response.ok) {
            schemaAvailableTags = [];
            return;
        }
        const metadata = await response.json();
        schemaAvailableTags = normalizeTagList(metadata.tags || []);
    } catch (e) {
        schemaAvailableTags = [];
    }
}

/**
 * Show the Schema Builder modal
 */
/**
 * Show the Schema Builder modal and auto-load any existing saved schema.
 */
async function showSchemaBuilder() {
    await loadSchemaAvailableTags();
    const modal = new bootstrap.Modal(document.getElementById('schemaBuilderModal'));
    schemaData = [];
    schemaUploadsEnabled = false;
    schemaUploadsDestinationDir = '';
    schemaUploadsAllowedTags = [];
    const uploadsToggle = document.getElementById('schema-enable-uploads');
    if (uploadsToggle) uploadsToggle.checked = false;
    const uploadsDestinationInput = document.getElementById('schema-uploads-destination');
    if (uploadsDestinationInput) uploadsDestinationInput.value = '';
    renderUploadsConfig();
    updateSchemaTable();
    modal.show();

    // Auto-load saved schema so the user sees their existing fields immediately
    try {
        const resp = await fetch(`/api/playbooks/${encodeURIComponent(PLAYBOOK_NAME)}/ui_schema/parsed`);
        if (resp.ok) {
            const result = await resp.json();
            const hasUploadsEnabled = Object.prototype.hasOwnProperty.call(result, 'uploads_enabled');
            if (hasUploadsEnabled) {
                schemaUploadsEnabled = !!result.uploads_enabled;
                schemaUploadsDestinationDir = result.uploads_destination_dir || '';
                schemaUploadsAllowedTags = normalizeTagList(result.uploads_allowed_tags || []);
            } else {
                const rawResp = await fetch(`/api/playbooks/${encodeURIComponent(PLAYBOOK_NAME)}/ui_schema`);
                if (rawResp.ok) {
                    const rawSchema = await rawResp.text();
                    const parsed = parseUploadsConfigFromYaml(rawSchema);
                    schemaUploadsEnabled = parsed.enabled;
                    schemaUploadsDestinationDir = parsed.destinationDir;
                    schemaUploadsAllowedTags = normalizeTagList(parsed.allowedTags || []);
                }
            }
            if (uploadsToggle) uploadsToggle.checked = schemaUploadsEnabled;
            if (uploadsDestinationInput) uploadsDestinationInput.value = schemaUploadsDestinationDir;
            renderUploadsConfig();
            if (result.fields && result.fields.length > 0) {
                schemaData = result.fields;
                const total = schemaData.length;
                document.getElementById('schema-stats').textContent =
                    `Total: ${total} | Loaded from saved schema`;
                updateSchemaTable();
            } else {
                document.getElementById('schema-stats').textContent = 'Loaded from saved schema';
            }
        }
    } catch (e) {
        // Non-fatal — user can still click Generate Schema manually
    }
}

/**
 * Generate schema from playbook variables
 */
async function generateSchema() {
    const errorDiv = document.getElementById('schema-builder-error');
    errorDiv.classList.add('d-none');
    
    try {
        const response = await fetch(`/api/playbooks/${encodeURIComponent(PLAYBOOK_NAME)}/generate-schema`, {
            method: 'POST'
        });
        
        if (!response.ok) {
            const error = await response.json();
            throw new Error(error.detail || 'Failed to generate schema');
        }
        
        const result = await response.json();
        schemaData = result.schema;
        schemaUploadsEnabled = !!result.uploads_enabled;
        schemaUploadsDestinationDir = result.uploads_destination_dir || '';
        schemaUploadsAllowedTags = normalizeTagList(result.uploads_allowed_tags || []);
        const uploadsToggle = document.getElementById('schema-enable-uploads');
        if (uploadsToggle) uploadsToggle.checked = schemaUploadsEnabled;
        const uploadsDestinationInput = document.getElementById('schema-uploads-destination');
        if (uploadsDestinationInput) uploadsDestinationInput.value = schemaUploadsDestinationDir;
        renderUploadsConfig();
        
        // Update stats
        document.getElementById('schema-stats').textContent = 
            `Total: ${result.schema.length} | New: ${result.new_count} | Removed: ${result.removed_count}`;
        
        updateSchemaTable();
        
        if (result.new_count > 0 || result.removed_count > 0) {
            showToast(`Schema generated: ${result.new_count} new, ${result.removed_count} removed`, 'success');
        } else {
            showToast('Schema up to date', 'info');
        }
        
    } catch (error) {
        errorDiv.textContent = error.message;
        errorDiv.classList.remove('d-none');
    }
}

/**
 * Add a manual field
 */
function addManualField() {
    const newField = {
        name: 'new_variable',
        type: 'text',
        label: 'New Variable',
        required: false,
        default: '',
        advanced: false,
        status: 'new',
        source: 'manual',
        isManual: true
    };
    schemaData.push(newField);
    updateSchemaTable();
}

function setSchemaUploadsEnabled(enabled) {
    schemaUploadsEnabled = !!enabled;
    renderUploadsConfig();
}

function setSchemaUploadsDestinationDir(value) {
    schemaUploadsDestinationDir = (value || '').trim();
}

function toggleSchemaUploadAllowedTag(tag, checked) {
    const t = String(tag || '').trim();
    if (!t) return;
    if (checked) {
        schemaUploadsAllowedTags = normalizeTagList([...schemaUploadsAllowedTags, t]);
    } else {
        schemaUploadsAllowedTags = schemaUploadsAllowedTags.filter(existing => existing.toLowerCase() !== t.toLowerCase());
    }
    renderUploadsConfig();
}

function renderUploadsConfig() {
    const box = document.getElementById('schema-uploads-config-box');
    if (!box) return;
    box.classList.toggle('d-none', !schemaUploadsEnabled);

    const grid = document.getElementById('schema-uploads-tags-grid');
    if (!grid) return;

    if (!schemaUploadsEnabled) return;

    const available = normalizeTagList(schemaAvailableTags);
    const selected = normalizeTagList(schemaUploadsAllowedTags);
    schemaUploadsAllowedTags = selected;

    if (!available.length) {
        grid.innerHTML = '<span class="text-muted small">No tags detected in playbook metadata. Generate insights first or save schema with tags later.</span>';
        return;
    }

    grid.innerHTML = available.map(tag => {
        const checked = selected.some(s => s.toLowerCase() === tag.toLowerCase());
        return `
            <label class="form-check form-check-inline me-3 mb-1">
                <input class="form-check-input" type="checkbox"
                       ${checked ? 'checked' : ''}
                       onchange="toggleSchemaUploadAllowedTag('${escapeHtml(tag)}', this.checked)">
                <span class="form-check-label small">${escapeHtml(tag)}</span>
            </label>
        `;
    }).join('');
}

/**
 * Update the schema table display
 */
function updateSchemaTable() {
    const tbody = document.getElementById('schema-table-body');
    const searchInput = document.getElementById('schema-search');
    const searchTerm = searchInput ? searchInput.value.toLowerCase() : '';
    
    if (schemaData.length === 0) {
        tbody.innerHTML = `
            <tr>
                <td colspan="7" class="empty-state">
                    <i class="bi bi-ui-checks-grid d-block"></i>
                    <h5>No Schema Defined</h5>
                    <p class="mb-0">Click "Generate Schema" to automatically detect variables from your playbook</p>
                </td>
            </tr>
        `;
        return;
    }
    
    // Filter by search
    const filteredData = schemaData.filter(field => 
        field.name.toLowerCase().includes(searchTerm) ||
        (field.label && field.label.toLowerCase().includes(searchTerm))
    );
    
    tbody.innerHTML = filteredData.map((field) => {
        const realIndex = schemaData.indexOf(field);
        const rowClass = getRowStatusClass(field.status);
        const isDisabled = field.status === 'removed';
        const isProtected = !!field.protected;  // target_hosts and other system fields
        
        return `
            <tr class="${rowClass}${isProtected ? ' table-info' : ''}" data-index="${realIndex}">
                <td>
                    <div class="variable-name-cell">
                        <span class="variable-name-text">${escapeHtml(field.name)}</span>
                        ${isProtected ? '<i class="bi bi-lock-fill text-primary ms-1" title="System field — required for safe host targeting. Cannot be removed."></i>' : ''}
                        ${!isProtected ? getSourceIcon(field.source, field.detected_default) : ''}
                    </div>
                </td>
                <td>
                    <select class="form-select form-select-sm" 
                            onchange="updateFieldType(${realIndex}, this.value)"
                            ${isDisabled || isProtected ? 'disabled' : ''}>
                        ${getTypeOptions(field.type)}
                    </select>
                </td>
                <td>
                    <input type="text" class="form-control form-control-sm" 
                           value="${escapeHtml(field.label || '')}" 
                           onchange="updateField(${realIndex}, 'label', this.value)"
                           placeholder="Label"
                           ${isDisabled || isProtected ? 'readonly' : ''}>
                </td>
                <td>
                    <input type="text" class="form-control form-control-sm" 
                           value="${escapeHtml(field.description || '')}" 
                           onchange="updateField(${realIndex}, 'description', this.value)"
                           placeholder="Description"
                           ${isDisabled ? 'readonly' : ''}>
                </td>
                <td>
                    ${isProtected ? '<span class="text-muted small fst-italic">Auto-filled from host picker</span>' : getValueInput(realIndex, field, isDisabled)}
                </td>
                <td class="text-center">
                    <div class="form-check form-switch d-flex justify-content-center">
                        <input class="form-check-input" type="checkbox" 
                               ${field.required ? 'checked' : ''}
                               onchange="updateField(${realIndex}, 'required', this.checked)"
                               ${isDisabled || isProtected ? 'disabled' : ''}>
                    </div>
                </td>
                <td class="text-center">
                    <div class="form-check form-switch d-flex justify-content-center">
                        <input class="form-check-input" type="checkbox" 
                               ${field.advanced ? 'checked' : ''}
                               onchange="updateField(${realIndex}, 'advanced', this.checked)"
                               ${isDisabled || isProtected ? 'disabled' : ''}>
                    </div>
                </td>
                <td class="text-center">
                    ${isProtected
                        ? '<i class="bi bi-shield-lock text-primary" title="Protected system field"></i>'
                        : `<button class="btn btn-sm btn-outline-danger action-btn-compact" 
                                onclick="${isDisabled ? `restoreField(${realIndex})` : `deleteField(${realIndex})`}"
                                title="${isDisabled ? 'Restore' : 'Delete'}">
                            <i class="bi bi-${isDisabled ? 'arrow-counterclockwise' : 'trash'}"></i>
                          </button>`
                    }
                </td>
            </tr>
        `;
    }).join('');
}

/**
 * Get row status class for color coding
 */
function getRowStatusClass(status) {
    switch (status) {
        case 'new':
            return 'row-status-new';
        case 'removed':
            return 'row-status-removed';
        case 'existing':
        default:
            return 'row-status-existing';
    }
}

/**
 * Get source icon with tooltip
 */
function getSourceIcon(source, detectedDefault) {
    if (!source) return '';
    
    let sourceText = '';
    let priorityInfo = '';
    
    if (source === 'playbook') {
        sourceText = 'Source: Playbook vars';
        priorityInfo = 'Priority: Highest (3)';
    } else if (source.startsWith('role:')) {
        const parts = source.split(':');
        const roleName = parts[1];
        const type = parts[2] || 'vars';
        sourceText = `Source: role/${roleName}/${type}`;
        
        if (type === 'defaults') {
            priorityInfo = 'Priority: Lowest (1) - Can be overridden';
        } else if (type === 'vars') {
            priorityInfo = 'Priority: Medium (2) - Overrides defaults';
        }
    } else if (source === 'manual') {
        sourceText = 'Source: Manually added';
        priorityInfo = 'Priority: User-defined';
    } else {
        sourceText = `Source: ${source}`;
    }
    
    // Add detected default if available
    if (detectedDefault !== undefined && detectedDefault !== null && detectedDefault !== '') {
        let defaultStr = String(detectedDefault);
        
        // Truncate long values
        if (defaultStr.length > 100) {
            defaultStr = defaultStr.substring(0, 97) + '...';
        }
        
        // Escape for tooltip
        defaultStr = defaultStr.replace(/\n/g, '\\n');
        
        sourceText += `\n\nDetected Default:\n${defaultStr}`;
    }
    
    if (priorityInfo) {
        sourceText = priorityInfo + '\n' + sourceText;
    }
    
    return `<i class="bi bi-info-circle source-info-icon" title="${escapeHtml(sourceText)}"></i>`;
}

/**
 * Get value input with mode selector (default/placeholder)
 */
function getValueInput(index, field, isDisabled) {
    const type = field.type || 'text';
    
    // Special handling for different types
    switch (type) {
        case 'select':
            return getSelectOptionsInput(index, field, isDisabled);
        
        case 'checkbox':
            return `
                <div class="form-check form-switch">
                    <input class="form-check-input" type="checkbox" 
                           ${field.default === true || field.default === 'true' ? 'checked' : ''}
                           onchange="updateField(${index}, 'default', this.checked)"
                           ${isDisabled ? 'disabled' : ''}>
                    <label class="form-check-label small">Default: Enabled</label>
                </div>
            `;
        
        case 'vault':
            return '<small class="text-muted">Selected at runtime</small>';
        
        case 'file':
            return `
                <div>
                    <small class="text-muted d-block">Multi-file upload at run-time. Main variable stores filenames as a list.</small>
                    <input type="text" class="form-control form-control-sm mt-1"
                           value="${escapeHtml(field.accept || '')}"
                           onchange="updateField(${index}, 'accept', this.value)"
                           placeholder="Accept filter e.g. .pem,.crt,.yml"
                           ${isDisabled ? 'readonly' : ''}>
                    <div class="form-check form-switch mt-2 mb-1">
                        <input class="form-check-input" type="checkbox"
                               ${field.upload_destination_enabled ? 'checked' : ''}
                               onchange="updateField(${index}, 'upload_destination_enabled', this.checked); updateSchemaTable()"
                               ${isDisabled ? 'disabled' : ''}>
                        <label class="form-check-label small">Use custom destination directory</label>
                    </div>
                    ${field.upload_destination_enabled ? `
                        <input type="text" class="form-control form-control-sm"
                               value="${escapeHtml(field.destination_dir || '')}"
                               onchange="updateField(${index}, 'destination_dir', this.value)"
                               placeholder="Destination dir, relative or absolute"
                               ${isDisabled ? 'readonly' : ''}>
                    ` : ''}
                    <small class="text-muted">If destination is blank, files go to &lt;playbook path&gt;/uploads</small>
                </div>
            `;
        
        case 'textarea':
            // For textarea, show multiline input with integrated mode selector
            const mode = field.value_mode || 'default';
            const value = mode === 'placeholder' ? (field.placeholder || '') : (field.default || '');
            
            return `
                <div class="value-input-integrated">
                    <textarea class="form-control form-control-sm" 
                              rows="2"
                              onchange="updateFieldValue(${index}, this.value)"
                              placeholder="Enter value"
                              ${isDisabled ? 'readonly' : ''}>${escapeHtml(value)}</textarea>
                    <select class="value-mode-select" 
                            onchange="updateValueMode(${index}, this.value)"
                            title="Value type"
                            ${isDisabled ? 'disabled' : ''}>
                        <option value="default" ${mode === 'default' ? 'selected' : ''}>Default</option>
                        <option value="placeholder" ${mode === 'placeholder' ? 'selected' : ''}>Placeholder</option>
                    </select>
                </div>
            `;
        
        default:
            // For text, password, number with integrated mode selector
            const valueMode = field.value_mode || 'default';
            const valueText = valueMode === 'placeholder' ? (field.placeholder || '') : (field.default || field.detected_default || '');
            
            return `
                <div class="value-input-integrated">
                    <input type="text" class="form-control form-control-sm" 
                           value="${escapeHtml(valueText)}" 
                           onchange="updateFieldValue(${index}, this.value)"
                           placeholder="Enter value"
                           ${isDisabled ? 'readonly' : ''}>
                    <select class="value-mode-select" 
                            onchange="updateValueMode(${index}, this.value)"
                            title="Value type"
                            ${isDisabled ? 'disabled' : ''}>
                        <option value="default" ${valueMode === 'default' ? 'selected' : ''}>Default</option>
                        <option value="placeholder" ${valueMode === 'placeholder' ? 'selected' : ''}>Placeholder</option>
                    </select>
                </div>
            `;
    }
}

/**
 * Update field value based on current mode
 */
function updateFieldValue(index, value) {
    const field = schemaData[index];
    const mode = field.value_mode || 'default';
    
    if (mode === 'placeholder') {
        updateField(index, 'placeholder', value);
    } else {
        updateField(index, 'default', value);
    }
}

/**
 * Update value mode (default/placeholder)
 */
function updateValueMode(index, mode) {
    schemaData[index].value_mode = mode;
    updateSchemaTable();
}

/**
 * Get configuration input based on field type
 */
function getConfigurationInput(index, field, isDisabled) {
    const type = field.type || 'text';
    
    switch(type) {
        case 'select':
            return getSelectOptionsInput(index, field, isDisabled);
        
        case 'checkbox':
            return getCheckboxConfigInput(index, field, isDisabled);
        
        case 'textarea':
            return getTextareaConfigInput(index, field, isDisabled);
        
        case 'text':
        case 'password':
        case 'number':
            return getTextConfigInput(index, field, isDisabled);
        
        case 'vault':
            return getVaultConfigInput(index, field, isDisabled);
        
        default:
            return getTextConfigInput(index, field, isDisabled);
    }
}

/**
 * Get select options input (inline tags like Ansible tags)
 */
function getSelectOptionsInput(index, field, isDisabled) {
    const options = field.options || [];
    const optionsHtml = options.map((opt, i) => 
        `<span class="option-tag">
            ${escapeHtml(opt)}
            ${!isDisabled ? `<i class="bi bi-x" onclick="removeOption(${index}, ${i})"></i>` : ''}
         </span>`
    ).join('');
    
    return `
        <div class="options-inline-container">
            <div class="options-input-wrapper" onclick="document.getElementById('new-option-${index}').focus()">
                ${optionsHtml}
                ${!isDisabled ? `<input type="text" class="options-inline-input" 
                       id="new-option-${index}" 
                       placeholder="${options.length === 0 ? 'Type to add options...' : ''}" 
                       onkeypress="if(event.key==='Enter'){addOption(${index}); return false;}">` : ''}
            </div>
        </div>
    `;
}

/**
 * Get checkbox config input
 */
function getCheckboxConfigInput(index, field, isDisabled) {
    return `
        <div>
            <label class="form-label small mb-1">Default Value:</label>
            <div class="form-check form-switch">
                <input class="form-check-input" type="checkbox" 
                       ${field.default === true || field.default === 'true' ? 'checked' : ''}
                       onchange="updateField(${index}, 'default', this.checked)"
                       ${isDisabled ? 'disabled' : ''}>
                <label class="form-check-label small">Enabled by default</label>
            </div>
        </div>
    `;
}

/**
 * Get textarea config input
 */
function getTextareaConfigInput(index, field, isDisabled) {
    return `
        <div>
            <input type="text" class="form-control form-control-sm mb-1" 
                   value="${escapeHtml(field.placeholder || '')}" 
                   onchange="updateField(${index}, 'placeholder', this.value)"
                   placeholder="Placeholder text"
                   ${isDisabled ? 'readonly' : ''}>
            <textarea class="form-control form-control-sm" 
                      rows="2"
                      onchange="updateField(${index}, 'default', this.value)"
                      placeholder="Default value"
                      ${isDisabled ? 'readonly' : ''}>${escapeHtml(field.default || '')}</textarea>
        </div>
    `;
}

/**
 * Get text/password/number config input
 */
function getTextConfigInput(index, field, isDisabled) {
    return `
        <div>
            <input type="text" class="form-control form-control-sm mb-1" 
                   value="${escapeHtml(field.placeholder || '')}" 
                   onchange="updateField(${index}, 'placeholder', this.value)"
                   placeholder="Placeholder"
                   ${isDisabled ? 'readonly' : ''}>
            <input type="text" class="form-control form-control-sm" 
                   value="${escapeHtml(field.default || '')}" 
                   onchange="updateField(${index}, 'default', this.value)"
                   placeholder="Default value"
                   ${isDisabled ? 'readonly' : ''}>
        </div>
    `;
}

/**
 * Get vault config input
 */
function getVaultConfigInput(index, field, isDisabled) {
    return `
        <div>
            <small class="text-muted">Vault fields are selected at runtime</small>
        </div>
    `;
}

/**
 * Get type dropdown options
 */
function getTypeOptions(selectedType) {
    const types = ['text', 'number', 'password', 'textarea', 'checkbox', 'select', 'vault'];
    return types.map(type => 
        `<option value="${type}" ${type === selectedType ? 'selected' : ''}>${capitalize(type)}</option>`
    ).join('');
}

/**
 * Get action button HTML
 */
function getActionButton(status, index) {
    if (status === 'removed') {
        return `<button class="btn btn-sm btn-success" onclick="restoreField(${index})" title="Restore">
                    <i class="bi bi-arrow-counterclockwise"></i>
                </button>`;
    } else {
        return `<button class="btn btn-sm btn-danger" onclick="removeField(${index})" title="Remove">
                    <i class="bi bi-trash"></i>
                </button>`;
    }
}

/**
 * Get source badge HTML
 */
function getSourceBadge(source) {
    if (!source) return '<span class="badge bg-secondary">unknown</span>';
    
    if (source === 'playbook') {
        return '<span class="badge bg-primary">playbook</span>';
    } else if (source.startsWith('role:')) {
        const parts = source.split(':');
        const roleName = parts[1];
        const type = parts[2] || '';
        return `<span class="badge bg-info">${roleName}</span><br><span class="badge bg-light text-dark">${type}</span>`;
    }
    return `<span class="badge bg-secondary">${source}</span>`;
}

/**
 * Get status badge HTML
 */
function getStatusBadge(status) {
    const badges = {
        'new': '<span class="badge bg-success">New</span>',
        'existing': '<span class="badge bg-secondary">Existing</span>',
        'removed': '<span class="badge bg-danger">Removed</span>'
    };
    return badges[status] || '';
}

/**
 * Update a field property
 */
function updateField(index, property, value) {
    if (schemaData[index]) {
        schemaData[index][property] = value;
        
        // Auto-generate label from name if label is empty
        if (property === 'name' && !schemaData[index].label) {
            schemaData[index].label = capitalize(value.replace(/_/g, ' '));
        }
    }
}

/**
 * Update field type and refresh configuration inputs
 */
function updateFieldType(index, newType) {
    if (schemaData[index]) {
        const oldType = schemaData[index].type;
        schemaData[index].type = newType;
        
        // Clear type-specific properties when changing type
        if (oldType === 'select' && newType !== 'select') {
            delete schemaData[index].options;
        }
        
        // Initialize options array for select type
        if (newType === 'select' && !schemaData[index].options) {
            schemaData[index].options = [];
        }

        if (oldType === 'file' && newType !== 'file') {
            delete schemaData[index].accept;
            delete schemaData[index].upload_destination_enabled;
            delete schemaData[index].destination_dir;
        }

        if (newType === 'file') {
            schemaData[index].accept = schemaData[index].accept || '';
            schemaData[index].upload_destination_enabled = !!schemaData[index].upload_destination_enabled;
            schemaData[index].destination_dir = schemaData[index].destination_dir || '';
        }
        
        // Refresh table to show new configuration inputs
        updateSchemaTable();
    }
}

/**
 * Add option to select field
 */
function addOption(index) {
    const input = document.getElementById(`new-option-${index}`);
    const value = input.value.trim();
    
    if (!value) {
        return;
    }
    
    if (!schemaData[index].options) {
        schemaData[index].options = [];
    }
    
    // Check for duplicates
    if (schemaData[index].options.includes(value)) {
        showToast('Option already exists', 'error');
        return;
    }
    
    schemaData[index].options.push(value);
    input.value = '';
    updateSchemaTable();
}

/**
 * Remove option from select field
 */
function removeOption(fieldIndex, optionIndex) {
    if (schemaData[fieldIndex] && schemaData[fieldIndex].options) {
        schemaData[fieldIndex].options.splice(optionIndex, 1);
        updateSchemaTable();
    }
}

/**
 * Remove a field
 */
function removeField(index) {
    if (confirm('Remove this field from the schema?')) {
        schemaData[index].status = 'removed';
        updateSchemaTable();
    }
}

/**
 * Delete field (alias for removeField)
 */
function deleteField(index) {
    removeField(index);
}

/**
 * Restore a removed field
 */
function restoreField(index) {
    if (schemaData[index]) {
        schemaData[index].status = schemaData[index].isManual ? 'new' : 'existing';
        updateSchemaTable();
    }
}

/**
 * Save the schema
 */
async function saveSchema() {
    const errorDiv = document.getElementById('schema-builder-error');
    errorDiv.classList.add('d-none');
    
    try {
        // Filter out removed fields
        const activeFields = schemaData.filter(f => f.status !== 'removed');
        
        // Validate
        const names = new Set();
        for (const field of activeFields) {
            if (!field.name || !field.name.trim()) {
                throw new Error('All fields must have a name');
            }
            if (names.has(field.name)) {
                throw new Error(`Duplicate variable name: ${field.name}`);
            }
            names.add(field.name);
            
            // Validate select fields have options
            if (field.type === 'select') {
                if (!field.options || field.options.length === 0) {
                    throw new Error(`Select field "${field.name}" must have at least one option`);
                }
            }
        }
        
        // Separate basic and advanced fields
        const basicFields = activeFields.filter(f => !f.advanced).map(cleanField);
        const advancedFields = activeFields.filter(f => f.advanced).map(cleanField);
        
        // Build YAML content manually with valid empty-list formatting.
        let yamlContent = `---
# UI Schema for ${PLAYBOOK_NAME}
# Auto-generated and managed by Schema Builder
# Last updated: ${new Date().toLocaleString()}

uploads_enabled: ${schemaUploadsEnabled ? 'true' : 'false'}
`;

        if (schemaUploadsDestinationDir) {
            yamlContent += `uploads_destination_dir: "${escapeYaml(schemaUploadsDestinationDir)}"\n`;
        }

        if (schemaUploadsAllowedTags.length) {
            yamlContent += 'uploads_allowed_tags:\n';
            schemaUploadsAllowedTags.forEach(tag => {
                yamlContent += `  - "${escapeYaml(tag)}"\n`;
            });
        } else if (schemaUploadsEnabled) {
            yamlContent += 'uploads_allowed_tags: []\n';
        }

        yamlContent += '\nfields:';
        if (basicFields.length === 0) {
            yamlContent += ' []\n';
        } else {
            yamlContent += '\n';
            basicFields.forEach(field => {
                yamlContent += fieldToYaml(field);
            });
        }

        yamlContent += '\nadvanced_fields:';
        if (advancedFields.length === 0) {
            yamlContent += ' []\n';
        } else {
            yamlContent += '\n';
            advancedFields.forEach(field => {
                yamlContent += fieldToYaml(field);
            });
        }
        
        // Save via API
        const response = await fetch(`/api/playbooks/${encodeURIComponent(PLAYBOOK_NAME)}/ui_schema`, {
            method: 'POST',
            headers: {
                'Content-Type': 'text/yaml'
            },
            body: yamlContent
        });
        
        if (!response.ok) {
            const error = await response.json();
            throw new Error(error.detail || 'Failed to save schema');
        }
        
        // Close modal
        bootstrap.Modal.getInstance(document.getElementById('schemaBuilderModal')).hide();
        
        // Show success
        showToast('Schema saved successfully. Reloading page...', 'success');
        
        // Reload page to reflect changes
        setTimeout(() => {
            location.reload();
        }, 1500);
        
    } catch (error) {
        errorDiv.textContent = error.message;
        errorDiv.classList.remove('d-none');
    }
}

/**
 * Clean field object for YAML output
 */
function cleanField(field) {
    const cleaned = {
        name: field.name,
        type: field.type
    };
    
    if (field.label && field.label.trim()) {
        cleaned.label = field.label;
    }
    
    if (field.description && field.description.trim()) {
        cleaned.description = field.description;
    }
    
    if (field.required) {
        cleaned.required = true;
    }
    
    if (field.placeholder && field.placeholder.trim()) {
        cleaned.placeholder = field.placeholder;
    }
    
    // Handle default value based on type
    if (field.type === 'checkbox') {
        if (field.default === true || field.default === 'true') {
            cleaned.default = true;
        }
    } else if (field.default && field.default.toString().trim()) {
        cleaned.default = field.default;
    }
    
    // Handle options for select type
    if (field.type === 'select' && field.options && Array.isArray(field.options) && field.options.length > 0) {
        cleaned.options = field.options;
    }

    // Handle accept filter for file type
    if (field.type === 'file' && field.accept && field.accept.trim()) {
        cleaned.accept = field.accept.trim();
    }

    if (field.type === 'file' && field.upload_destination_enabled) {
        cleaned.upload_destination_enabled = true;
    }

    if (field.type === 'file' && field.destination_dir && field.destination_dir.trim()) {
        cleaned.destination_dir = field.destination_dir.trim();
    }

    if (field.protected) {
        cleaned.protected = true;
    }
    
    return cleaned;
}

/**
 * Convert field to YAML string
 */
function fieldToYaml(field) {
    let yaml = `  - name: ${field.name}\n`;
    yaml += `    type: ${field.type}\n`;
    
    if (field.label) {
        yaml += `    label: "${escapeYaml(field.label)}"\n`;
    }
    
    if (field.description) {
        yaml += `    description: "${escapeYaml(field.description)}"\n`;
    }
    
    if (field.required) {
        yaml += `    required: true\n`;
    }
    
    if (field.placeholder) {
        // Handle multiline placeholders
        if (field.placeholder.includes('\n')) {
            yaml += `    placeholder: |\n`;
            field.placeholder.split('\n').forEach(line => {
                yaml += `      ${line}\n`;
            });
        } else {
            yaml += `    placeholder: "${escapeYaml(field.placeholder)}"\n`;
        }
    }
    
    if (field.default !== undefined && field.default !== null && field.default !== '') {
        if (field.type === 'checkbox') {
            yaml += `    default: ${field.default}\n`;
        } else if (field.type === 'textarea' && field.default.includes('\n')) {
            yaml += `    default: |\n`;
            field.default.split('\n').forEach(line => {
                yaml += `      ${line}\n`;
            });
        } else {
            yaml += `    default: "${escapeYaml(field.default)}"\n`;
        }
    }
    
    if (field.options && Array.isArray(field.options) && field.options.length > 0) {
        yaml += `    options:\n`;
        field.options.forEach(opt => {
            yaml += `      - "${escapeYaml(opt)}"\n`;
        });
    }

    if (field.accept) {
        yaml += `    accept: "${escapeYaml(field.accept)}"\n`;
    }

    if (field.upload_destination_enabled) {
        yaml += `    upload_destination_enabled: true\n`;
    }

    if (field.destination_dir) {
        yaml += `    destination_dir: "${escapeYaml(field.destination_dir)}"\n`;
    }

    // Preserve protected flag so the field survives round-trips
    if (field.protected) {
        yaml += `    protected: true\n`;
    }
    
    return yaml;
}

/**
 * Escape YAML string
 */
function escapeYaml(str) {
    if (typeof str !== 'string') return str;
    return str.replace(/"/g, '\\"');
}

/**
 * Utility functions
 */
function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = text;
    return div.innerHTML;
}

function capitalize(str) {
    return str.charAt(0).toUpperCase() + str.slice(1);
}

// Add search functionality
document.addEventListener('DOMContentLoaded', function() {
    const searchInput = document.getElementById('schema-search');
    if (searchInput) {
        searchInput.addEventListener('input', updateSchemaTable);
    }
});
