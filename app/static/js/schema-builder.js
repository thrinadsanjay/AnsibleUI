/**
 * Schema Builder - Variable detection and UI schema generation
 */

let schemaData = [];

/**
 * Show the Schema Builder modal
 */
function showSchemaBuilder() {
    const modal = new bootstrap.Modal(document.getElementById('schemaBuilderModal'));
    schemaData = [];
    updateSchemaTable();
    modal.show();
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
        
        return `
            <tr class="${rowClass}" data-index="${realIndex}">
                <td>
                    <div class="variable-name-cell">
                        <span class="variable-name-text">${escapeHtml(field.name)}</span>
                        ${getSourceIcon(field.source, field.detected_default)}
                    </div>
                </td>
                <td>
                    <select class="form-select form-select-sm" 
                            onchange="updateFieldType(${realIndex}, this.value)"
                            ${isDisabled ? 'disabled' : ''}>
                        ${getTypeOptions(field.type)}
                    </select>
                </td>
                <td>
                    <input type="text" class="form-control form-control-sm" 
                           value="${escapeHtml(field.label || '')}" 
                           onchange="updateField(${realIndex}, 'label', this.value)"
                           placeholder="Label"
                           ${isDisabled ? 'readonly' : ''}>
                </td>
                <td>
                    <input type="text" class="form-control form-control-sm" 
                           value="${escapeHtml(field.description || '')}" 
                           onchange="updateField(${realIndex}, 'description', this.value)"
                           placeholder="Description"
                           ${isDisabled ? 'readonly' : ''}>
                </td>
                <td>
                    ${getValueInput(realIndex, field, isDisabled)}
                </td>
                <td class="text-center">
                    <div class="form-check form-switch d-flex justify-content-center">
                        <input class="form-check-input" type="checkbox" 
                               ${field.required ? 'checked' : ''}
                               onchange="updateField(${realIndex}, 'required', this.checked)"
                               ${isDisabled ? 'disabled' : ''}>
                    </div>
                </td>
                <td class="text-center">
                    <div class="form-check form-switch d-flex justify-content-center">
                        <input class="form-check-input" type="checkbox" 
                               ${field.advanced ? 'checked' : ''}
                               onchange="updateField(${realIndex}, 'advanced', this.checked)"
                               ${isDisabled ? 'disabled' : ''}>
                    </div>
                </td>
                <td class="text-center">
                    <button class="btn btn-sm btn-outline-danger action-btn-compact" 
                            onclick="${isDisabled ? `restoreField(${realIndex})` : `deleteField(${realIndex})`}"
                            title="${isDisabled ? 'Restore' : 'Delete'}">
                        <i class="bi bi-${isDisabled ? 'arrow-counterclockwise' : 'trash'}"></i>
                    </button>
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
        
        // Build YAML content manually
        let yamlContent = `---
# UI Schema for ${PLAYBOOK_NAME}
# Auto-generated and managed by Schema Builder
# Last updated: ${new Date().toLocaleString()}

fields:
`;
        
        if (basicFields.length === 0) {
            yamlContent += '  []\n';
        } else {
            basicFields.forEach(field => {
                yamlContent += fieldToYaml(field);
            });
        }
        
        yamlContent += '\nadvanced_fields:\n';
        
        if (advancedFields.length === 0) {
            yamlContent += '  []\n';
        } else {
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
