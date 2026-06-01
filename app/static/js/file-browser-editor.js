/**
 * Reusable Monaco-based file browser/editor for playbook and role pages.
 */
(function () {
    const MONACO_LOADER_URL = 'https://cdn.jsdelivr.net/npm/monaco-editor@0.52.2/min/vs/loader.js';
    const MONACO_BASE = 'https://cdn.jsdelivr.net/npm/monaco-editor@0.52.2/min/vs';
    let monacoLoaderPromise = null;
    let ansibleProviderRegistered = false;

    const ANSIBLE_MODULE_SUGGESTIONS = [
        { label: 'ansible.builtin.debug', insertText: 'ansible.builtin.debug:\n  msg: "${1:message}"', documentation: 'Print a message during execution.' },
        { label: 'ansible.builtin.copy', insertText: 'ansible.builtin.copy:\n  src: ${1:source_file}\n  dest: ${2:/path/to/destination}', documentation: 'Copy a file from controller to target.' },
        { label: 'ansible.builtin.template', insertText: 'ansible.builtin.template:\n  src: ${1:template.j2}\n  dest: ${2:/path/to/output}', documentation: 'Render a Jinja template to the target host.' },
        { label: 'ansible.builtin.file', insertText: 'ansible.builtin.file:\n  path: ${1:/path/to/item}\n  state: ${2|directory,file,link,absent,touch|}', documentation: 'Manage files, directories, and links.' },
        { label: 'ansible.builtin.service', insertText: 'ansible.builtin.service:\n  name: ${1:service_name}\n  state: ${2|started,stopped,restarted,reloaded|}', documentation: 'Manage services.' },
        { label: 'ansible.builtin.package', insertText: 'ansible.builtin.package:\n  name: ${1:package_name}\n  state: ${2|present,latest,absent|}', documentation: 'Generic package manager module.' },
        { label: 'ansible.builtin.apt', insertText: 'ansible.builtin.apt:\n  name: ${1:package_name}\n  state: ${2|present,latest,absent|}\n  update_cache: ${3:true}', documentation: 'Manage packages with apt.' },
        { label: 'ansible.builtin.yum', insertText: 'ansible.builtin.yum:\n  name: ${1:package_name}\n  state: ${2|present,latest,absent|}', documentation: 'Manage packages with yum.' },
        { label: 'ansible.builtin.command', insertText: 'ansible.builtin.command: ${1:command_here}', documentation: 'Run a command without shell expansion.' },
        { label: 'ansible.builtin.shell', insertText: 'ansible.builtin.shell: |\n  ${1:command_here}', documentation: 'Run a shell command.' },
        { label: 'ansible.builtin.stat', insertText: 'ansible.builtin.stat:\n  path: ${1:/path/to/check}', documentation: 'Retrieve file or filesystem status.' },
        { label: 'ansible.builtin.get_url', insertText: 'ansible.builtin.get_url:\n  url: ${1:https://example.com/file}\n  dest: ${2:/path/to/save}', documentation: 'Download files from HTTP, HTTPS, or FTP.' },
        { label: 'ansible.builtin.uri', insertText: 'ansible.builtin.uri:\n  url: ${1:https://example.com/api}\n  method: ${2|GET,POST,PUT,DELETE|}', documentation: 'Interact with HTTP and HTTPS services.' },
        { label: 'ansible.builtin.user', insertText: 'ansible.builtin.user:\n  name: ${1:username}\n  state: ${2|present,absent|}', documentation: 'Manage user accounts.' },
        { label: 'ansible.builtin.git', insertText: 'ansible.builtin.git:\n  repo: ${1:https://example.com/repo.git}\n  dest: ${2:/opt/repo}', documentation: 'Deploy software from git checkouts.' },
        { label: 'ansible.builtin.include_tasks', insertText: 'ansible.builtin.include_tasks: ${1:tasks_file.yml}', documentation: 'Include a task list dynamically.' },
        { label: 'ansible.builtin.import_tasks', insertText: 'ansible.builtin.import_tasks: ${1:tasks_file.yml}', documentation: 'Import a task list statically.' },
        { label: 'ansible.builtin.include_role', insertText: 'ansible.builtin.include_role:\n  name: ${1:role_name}', documentation: 'Include a role dynamically.' },
        { label: 'ansible.builtin.import_role', insertText: 'ansible.builtin.import_role:\n  name: ${1:role_name}', documentation: 'Import a role statically.' },
        { label: 'ansible.builtin.set_fact', insertText: 'ansible.builtin.set_fact:\n  ${1:variable_name}: ${2:value}', documentation: 'Set host variables from a task.' },
    ];

    const YAML_SNIPPETS = [
        {
            label: 'playbook skeleton',
            insertText: [
                '- name: ${1:play name}',
                '  hosts: "${2:{{ target_hosts }}}"',
                '  gather_facts: ${3:false}',
                '  become: ${4:false}',
                '  vars:',
                '    ${5:example_variable}: ${6:value}',
                '  tasks:',
                '    - name: ${7:example task}',
                '      ansible.builtin.debug:',
                '        msg: "${8:hello}"',
            ].join('\n'),
            documentation: 'Starter playbook with hosts, vars, and one task.',
        },
        {
            label: 'role task',
            insertText: [
                '- name: ${1:task name}',
                '  ${2:ansible.builtin.debug}:',
                '    ${3:msg}: "${4:value}"',
                '  register: ${5:task_result}',
                '  when: ${6:condition | default(true)}',
                '  tags:',
                '    - ${7:tag_name}',
            ].join('\n'),
            documentation: 'A richer Ansible task block.',
        },
        {
            label: 'block rescue',
            insertText: [
                '- name: ${1:protected block}',
                '  block:',
                '    - name: ${2:main step}',
                '      ${3:ansible.builtin.command}: ${4:/usr/bin/true}',
                '  rescue:',
                '    - name: ${5:recovery step}',
                '      ansible.builtin.debug:',
                '        msg: "${6:recovered}"',
                '  always:',
                '    - name: ${7:final cleanup}',
                '      ansible.builtin.debug:',
                '        msg: "${8:done}"',
            ].join('\n'),
            documentation: 'Insert block / rescue / always structure.',
        },
        {
            label: 'handler',
            insertText: [
                '- name: ${1:restart service}',
                '  ansible.builtin.service:',
                '    name: ${2:service_name}',
                '    state: restarted',
            ].join('\n'),
            documentation: 'Common handler block.',
        },
        {
            label: 'role include',
            insertText: [
                'roles:',
                '  - role: ${1:role_name}',
                '    vars:',
                '      ${2:variable_name}: ${3:value}',
            ].join('\n'),
            documentation: 'Include a role with inline vars.',
        },
        {
            label: 'notify handler',
            insertText: [
                'notify:',
                '  - ${1:restart service}',
            ].join('\n'),
            documentation: 'Notify one or more handlers.',
        },
        {
            label: 'loop task',
            insertText: [
                '- name: ${1:loop task}',
                '  ${2:ansible.builtin.debug}:',
                '    msg: "${3:{{ item }}}"',
                '  loop:',
                '    - ${4:first_item}',
                '    - ${5:second_item}',
            ].join('\n'),
            documentation: 'Loop over a simple list.',
        },
        {
            label: 'vars_files',
            insertText: [
                'vars_files:',
                '  - ${1:vars/main.yml}',
            ].join('\n'),
            documentation: 'Load variables from an external file.',
        },
    ];

    const YAML_KEYWORDS = [
        'name',
        'hosts',
        'tasks',
        'handlers',
        'vars',
        'defaults',
        'vars_files',
        'roles',
        'gather_facts',
        'become',
        'become_user',
        'delegate_to',
        'when',
        'register',
        'loop',
        'with_items',
        'tags',
        'notify',
        'block',
        'rescue',
        'always',
        'environment',
        'changed_when',
        'failed_when',
        'check_mode',
    ];

    function esc(text) {
        return String(text ?? '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function toast(message, type = 'info') {
        if (typeof window.showToast === 'function') {
            window.showToast(message, type);
        } else {
            alert(message);
        }
    }

    function query(id) {
        return document.getElementById(id);
    }

    function debounce(fn, wait) {
        let timeout;
        return (...args) => {
            clearTimeout(timeout);
            timeout = setTimeout(() => fn(...args), wait);
        };
    }

    function loadScript(src) {
        return new Promise((resolve, reject) => {
            const existing = document.querySelector(`script[src="${src}"]`);
            if (existing) {
                existing.addEventListener('load', resolve, { once: true });
                existing.addEventListener('error', () => reject(new Error(`Failed to load ${src}`)), { once: true });
                if (existing.dataset.loaded === 'true') {
                    resolve();
                }
                return;
            }

            const script = document.createElement('script');
            script.src = src;
            script.async = true;
            script.onload = () => {
                script.dataset.loaded = 'true';
                resolve();
            };
            script.onerror = () => reject(new Error(`Failed to load ${src}`));
            document.head.appendChild(script);
        });
    }

    async function ensureMonaco() {
        if (window.monaco && window.monaco.editor) {
            return window.monaco;
        }

        if (!monacoLoaderPromise) {
            monacoLoaderPromise = (async () => {
                await loadScript(MONACO_LOADER_URL);
                await new Promise((resolve, reject) => {
                    window.require.config({ paths: { vs: MONACO_BASE } });
                    window.require(['vs/editor/editor.main'], resolve, reject);
                });
                registerAnsibleCompletions();
                return window.monaco;
            })();
        }

        return monacoLoaderPromise;
    }

    function currentThemeName() {
        const theme = document.documentElement.getAttribute('data-theme') || 'light';
        return theme === 'dark' ? 'vs-dark' : 'vs';
    }

    function applyMonacoTheme() {
        if (window.monaco?.editor) {
            window.monaco.editor.setTheme(currentThemeName());
        }
    }

    function inferLanguage(path) {
        const normalized = String(path || '').toLowerCase();
        if (normalized.endsWith('.yml') || normalized.endsWith('.yaml')) return 'yaml';
        if (normalized.endsWith('.json')) return 'json';
        if (normalized.endsWith('.py')) return 'python';
        if (normalized.endsWith('.sh') || normalized.endsWith('.bash')) return 'shell';
        if (normalized.endsWith('.md')) return 'markdown';
        if (normalized.endsWith('.xml')) return 'xml';
        if (normalized.endsWith('.html') || normalized.endsWith('.j2')) return 'html';
        if (normalized.endsWith('.css')) return 'css';
        if (normalized.endsWith('.js')) return 'javascript';
        if (normalized.endsWith('.ts')) return 'typescript';
        if (normalized.endsWith('.ini') || normalized.endsWith('.cfg') || normalized.endsWith('.conf') || normalized.endsWith('.env')) return 'ini';
        return 'plaintext';
    }

    function commentPrefixForLanguage(language) {
        if (['yaml', 'python', 'shell', 'ini', 'markdown', 'plaintext'].includes(language)) return '# ';
        if (['javascript', 'typescript', 'css', 'jsonc'].includes(language)) return '// ';
        if (['html', 'xml'].includes(language)) return '<!-- ';
        return '# ';
    }

    function registerAnsibleCompletions() {
        if (ansibleProviderRegistered || !window.monaco?.languages) {
            return;
        }

        ansibleProviderRegistered = true;
        window.monaco.languages.registerCompletionItemProvider('yaml', {
            triggerCharacters: [' ', ':', '.'],
            provideCompletionItems(model, position) {
                const word = model.getWordUntilPosition(position);
                const range = {
                    startLineNumber: position.lineNumber,
                    endLineNumber: position.lineNumber,
                    startColumn: word.startColumn,
                    endColumn: word.endColumn,
                };

                const suggestions = [];

                YAML_SNIPPETS.forEach((snippet) => {
                    suggestions.push({
                        label: snippet.label,
                        kind: window.monaco.languages.CompletionItemKind.Snippet,
                        documentation: snippet.documentation,
                        insertText: snippet.insertText,
                        insertTextRules: window.monaco.languages.CompletionItemInsertTextRule.InsertAsSnippet,
                        range,
                    });
                });

                YAML_KEYWORDS.forEach((keyword) => {
                    suggestions.push({
                        label: keyword,
                        kind: window.monaco.languages.CompletionItemKind.Keyword,
                        insertText: `${keyword}: `,
                        documentation: 'Common Ansible YAML key.',
                        range,
                    });
                });

                ANSIBLE_MODULE_SUGGESTIONS.forEach((moduleSuggestion) => {
                    suggestions.push({
                        label: moduleSuggestion.label,
                        kind: window.monaco.languages.CompletionItemKind.Function,
                        insertText: moduleSuggestion.insertText,
                        insertTextRules: window.monaco.languages.CompletionItemInsertTextRule.InsertAsSnippet,
                        documentation: moduleSuggestion.documentation,
                        range,
                    });
                });

                return { suggestions };
            },
        });
    }

    function installThemeObserver() {
        if (window.__monacoThemeObserverInstalled) {
            return;
        }

        window.__monacoThemeObserverInstalled = true;
        const observer = new MutationObserver(() => applyMonacoTheme());
        observer.observe(document.documentElement, {
            attributes: true,
            attributeFilter: ['data-theme'],
        });
    }

    window.createCodeEditor = function createCodeEditor(config) {
        const state = {
            files: [],
            tabs: [],
            currentPath: '',
            editor: null,
            monacoReady: false,
            validating: false,
            suppressDirty: false,
        };

        const els = {
            modal: query(config.modalId),
            list: query(config.fileListId),
            textarea: query(config.editorId),
            title: query(config.currentPathId),
            status: query(config.statusId),
            save: query(config.saveButtonId),
            search: query(config.searchId),
            tabs: query(config.tabsId),
        };

        const modal = bootstrap.Modal.getOrCreateInstance(els.modal);
        const editorHost = document.createElement('div');
        editorHost.style.minHeight = els.textarea.style.minHeight || '60vh';
        editorHost.style.height = editorHost.style.minHeight;
        editorHost.style.border = '1px solid var(--border-color)';
        editorHost.style.borderRadius = '0.5rem';
        editorHost.style.overflow = 'hidden';
        els.textarea.insertAdjacentElement('afterend', editorHost);
        els.textarea.style.display = 'none';

        function setStatus(message, type = 'muted') {
            if (!els.status) return;
            els.status.className = `small text-${type}`;
            els.status.textContent = message;
        }

        function updateSaveState() {
            if (!els.save) return;
            els.save.disabled = !state.currentPath || state.validating;
        }

        function currentTab() {
            return state.tabs.find(tab => tab.path === state.currentPath) || null;
        }

        function findTab(path) {
            return state.tabs.find(tab => tab.path === path) || null;
        }

        function visibleFiles() {
            const term = (els.search?.value || '').trim().toLowerCase();
            if (!term) return state.files;
            return state.files.filter(file => file.path.toLowerCase().includes(term));
        }

        function labelForPath(path) {
            const segments = String(path || '').split('/');
            return segments[segments.length - 1] || path;
        }

        function fileExistsInListing(path) {
            return state.files.some(file => file.path === path);
        }

        function renderTabs() {
            if (!els.tabs) return;
            if (!state.tabs.length) {
                els.tabs.innerHTML = '<div class="small text-muted">No open files</div>';
                return;
            }

            els.tabs.innerHTML = state.tabs.map(tab => `
                <div class="btn-group btn-group-sm" role="group">
                    <button type="button"
                            class="btn ${tab.path === state.currentPath ? 'btn-primary' : 'btn-outline-secondary'}"
                            data-tab-path="${esc(tab.path)}"
                            title="${esc(tab.path)}">
                        <span class="text-truncate" style="max-width: 180px; display: inline-block; vertical-align: bottom;">
                            ${esc(labelForPath(tab.path))}${tab.dirty ? ' *' : ''}
                        </span>
                    </button>
                    <button type="button"
                            class="btn ${tab.path === state.currentPath ? 'btn-primary' : 'btn-outline-secondary'}"
                            data-close-path="${esc(tab.path)}"
                            aria-label="Close ${esc(tab.path)}">
                        <i class="bi bi-x"></i>
                    </button>
                </div>
            `).join('');

            els.tabs.querySelectorAll('[data-tab-path]').forEach(button => {
                button.addEventListener('click', () => activateTab(button.getAttribute('data-tab-path')));
            });

            els.tabs.querySelectorAll('[data-close-path]').forEach(button => {
                button.addEventListener('click', (event) => {
                    event.stopPropagation();
                    closeTab(button.getAttribute('data-close-path'));
                });
            });
        }

        function renderFileList() {
            const files = visibleFiles();
            if (!files.length) {
                els.list.innerHTML = '<div class="text-muted small p-2">No files found</div>';
                return;
            }

            els.list.innerHTML = files.map(file => `
                <button type="button"
                        class="list-group-item list-group-item-action${file.path === state.currentPath ? ' active' : ''}"
                        data-path="${esc(file.path)}">
                    <div class="fw-medium text-break">${esc(file.path)}</div>
                    <div class="small ${file.path === state.currentPath ? 'text-white-50' : 'text-muted'}">
                        ${file.size} bytes
                    </div>
                </button>
            `).join('');

            els.list.querySelectorAll('[data-path]').forEach(button => {
                button.addEventListener('click', () => openFile(button.getAttribute('data-path')));
            });
        }

        function updateTitle() {
            const tab = currentTab();
            els.title.textContent = tab ? `${tab.path}${tab.dirty ? ' *' : ''}` : 'Select a file';
        }

        function modelForPath(path, value = '') {
            const monaco = window.monaco;
            const uri = monaco.Uri.parse(`inmemory://editor/${encodeURIComponent(config.entityLabel)}/${encodeURIComponent(path)}`);
            return monaco.editor.createModel(value, inferLanguage(path), uri);
        }

        async function ensureEditor() {
            if (state.monacoReady && state.editor) {
                return;
            }

            const monaco = await ensureMonaco();
            installThemeObserver();
            applyMonacoTheme();

            state.editor = monaco.editor.create(editorHost, {
                value: '',
                language: 'plaintext',
                theme: currentThemeName(),
                automaticLayout: true,
                minimap: { enabled: true },
                lineNumbers: 'on',
                roundedSelection: false,
                scrollBeyondLastLine: false,
                wordWrap: 'off',
                fontSize: 13,
                tabSize: 2,
                insertSpaces: true,
                autoClosingBrackets: 'always',
                autoClosingQuotes: 'always',
                autoSurround: 'languageDefined',
                autoIndent: 'advanced',
                bracketPairColorization: { enabled: true },
                formatOnPaste: true,
                formatOnType: true,
                quickSuggestions: true,
                suggestOnTriggerCharacters: true,
                snippetSuggestions: 'top',
                acceptSuggestionOnEnter: 'on',
                guides: {
                    indentation: true,
                    bracketPairs: true,
                },
            });

            state.editor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyS, () => saveFile());

            state.editor.addAction({
                id: 'toggle-comment-block',
                label: 'Toggle Comment',
                keybindings: [monaco.KeyMod.CtrlCmd | monaco.KeyCode.Slash],
                run(editor) {
                    const model = editor.getModel();
                    if (!model) return;
                    const language = model.getLanguageId();
                    const prefix = commentPrefixForLanguage(language);
                    const selection = editor.getSelection();
                    const startLine = selection.startLineNumber;
                    const endLine = selection.endLineNumber;
                    const lines = [];

                    for (let line = startLine; line <= endLine; line += 1) {
                        lines.push(model.getLineContent(line));
                    }

                    const allCommented = lines.every(line => line.trim() === '' || line.trimStart().startsWith(prefix.trim()));
                    const edits = [];

                    for (let index = 0; index < lines.length; index += 1) {
                        const lineNumber = startLine + index;
                        const lineContent = lines[index];
                        const leadingSpaces = lineContent.match(/^\s*/)?.[0] || '';

                        if (allCommented) {
                            const escapedPrefix = prefix.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
                            const uncommented = lineContent.replace(new RegExp(`^(\\s*)${escapedPrefix}?`), '$1');
                            edits.push({
                                range: new monaco.Range(lineNumber, 1, lineNumber, lineContent.length + 1),
                                text: uncommented,
                            });
                        } else {
                            edits.push({
                                range: new monaco.Range(lineNumber, 1, lineNumber, lineContent.length + 1),
                                text: `${leadingSpaces}${prefix}${lineContent.slice(leadingSpaces.length)}`,
                            });
                        }
                    }

                    editor.executeEdits('toggle-comment-block', edits);
                },
            });

            const debouncedValidate = debounce(() => {
                const tab = currentTab();
                if (tab) {
                    validateTab(tab);
                }
            }, 500);

            state.editor.onDidChangeModelContent(() => {
                if (state.suppressDirty) return;
                const tab = currentTab();
                if (!tab) return;
                tab.dirty = true;
                updateTitle();
                renderTabs();
                debouncedValidate();
            });

            state.monacoReady = true;
        }

        function setActiveModel(tab) {
            state.currentPath = tab ? tab.path : '';
            state.suppressDirty = true;
            state.editor?.setModel(tab?.model || null);
            state.suppressDirty = false;
            updateTitle();
            renderFileList();
            renderTabs();
            updateSaveState();
            if (tab) {
                state.editor?.focus();
            }
        }

        async function validateTab(tab) {
            if (!config.validateEndpoint || !tab) {
                return true;
            }

            state.validating = true;
            updateSaveState();
            setStatus(`Checking ${tab.path}...`);

            try {
                const response = await fetch(config.validateEndpoint, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        path: tab.path,
                        content: tab.model.getValue(),
                    }),
                });

                const result = await response.json().catch(() => ({}));
                if (!response.ok) {
                    throw new Error(result.detail || `Validation failed for ${tab.path}`);
                }

                const markers = (result.errors || []).map(error => ({
                    severity: window.monaco.MarkerSeverity.Error,
                    message: error.message || 'Validation error',
                    startLineNumber: error.line || 1,
                    startColumn: error.column || 1,
                    endLineNumber: error.end_line || error.line || 1,
                    endColumn: error.end_column || (error.column || 1) + 1,
                }));

                window.monaco.editor.setModelMarkers(tab.model, 'file-validation', markers);
                tab.errors = result.errors || [];
                tab.valid = result.valid !== false;

                if (tab.path === state.currentPath) {
                    if (tab.valid) {
                        setStatus(`Editing ${tab.path}`, 'success');
                    } else {
                        setStatus(tab.errors[0]?.message || 'Validation error', 'danger');
                    }
                }

                return tab.valid;
            } catch (error) {
                if (tab.path === state.currentPath) {
                    setStatus(error.message, 'danger');
                }
                return false;
            } finally {
                state.validating = false;
                updateSaveState();
            }
        }

        async function loadFiles() {
            setStatus('Loading files...');
            const response = await fetch(config.listEndpoint);
            const data = await response.json().catch(() => ({ files: [] }));
            if (!response.ok) {
                throw new Error(data.detail || `Failed to load ${config.entityLabel} files`);
            }

            state.files = Array.isArray(data.files) ? data.files : [];
            renderFileList();
            renderTabs();

            if (!state.currentPath && state.files[0]) {
                await openFile(state.files[0].path);
                return;
            }

            if (!state.currentPath) {
                setStatus(`No editable files found for this ${config.entityLabel}.`);
            }
        }

        async function activateTab(path) {
            const tab = findTab(path);
            if (!tab) return;
            setActiveModel(tab);
            await validateTab(tab);
        }

        async function fetchFileIntoTab(tab) {
            setStatus(`Loading ${tab.path}...`);
            const response = await fetch(`${config.contentEndpoint}?path=${encodeURIComponent(tab.path)}`);
            const text = await response.text();

            if (!response.ok) {
                throw new Error(text || `Failed to load ${tab.path}`);
            }

            tab.model.setValue(text);
            window.monaco.editor.setModelLanguage(tab.model, inferLanguage(tab.path));
            tab.loaded = true;
            tab.dirty = false;
            setActiveModel(tab);
            await validateTab(tab);
        }

        async function openFile(path) {
            if (!path) return;
            await ensureEditor();

            const existing = findTab(path);
            if (existing) {
                await activateTab(path);
                return;
            }

            const tab = {
                path,
                model: modelForPath(path, ''),
                loaded: false,
                dirty: false,
                valid: true,
                errors: [],
            };

            state.tabs.push(tab);
            setActiveModel(tab);

            try {
                await fetchFileIntoTab(tab);
            } catch (error) {
                closeTab(path, { skipDirtyCheck: true });
                throw error;
            }
        }

        async function saveFile() {
            const tab = currentTab();
            if (!tab) return;

            const isValid = await validateTab(tab);
            if (!isValid) {
                toast('Fix syntax errors before saving this file.', 'error');
                return;
            }

            setStatus(`Saving ${tab.path}...`);
            if (els.save) els.save.disabled = true;

            try {
                const response = await fetch(config.contentEndpoint, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        path: tab.path,
                        content: tab.model.getValue(),
                    }),
                });

                const data = await response.json().catch(() => ({}));
                if (!response.ok) {
                    throw new Error(data.detail || `Failed to save ${tab.path}`);
                }

                tab.dirty = false;
                updateTitle();
                renderTabs();
                setStatus(`Saved ${tab.path}`, 'success');
                toast(`${config.entityTitle} file saved`, 'success');
                await loadFiles();
            } catch (error) {
                setStatus(error.message, 'danger');
                toast(error.message, 'error');
            } finally {
                updateSaveState();
            }
        }

        function closeTab(path, options = {}) {
            const tab = findTab(path);
            if (!tab) return true;

            if (!options.skipDirtyCheck && tab.dirty && !confirm(`Discard unsaved changes in ${tab.path}?`)) {
                return false;
            }

            const index = state.tabs.findIndex(item => item.path === path);
            if (index === -1) return true;

            const wasCurrent = state.currentPath === path;
            tab.model.dispose();
            state.tabs.splice(index, 1);

            if (wasCurrent) {
                const nextTab = state.tabs[index] || state.tabs[index - 1] || null;
                setActiveModel(nextTab);
                if (nextTab) {
                    validateTab(nextTab);
                } else {
                    setStatus('Ready');
                }
            } else {
                renderTabs();
            }

            renderFileList();
            return true;
        }

        async function promptNewFile() {
            const path = prompt(`Enter a new file path inside this ${config.entityLabel}:`, config.defaultNewFile || '');
            if (!path) return;

            const normalizedPath = path.trim().replace(/\\/g, '/');
            if (!normalizedPath) return;

            await ensureEditor();

            const existing = findTab(normalizedPath);
            if (existing) {
                await activateTab(existing.path);
                return;
            }

            const tab = {
                path: normalizedPath,
                model: modelForPath(normalizedPath, ''),
                loaded: true,
                dirty: true,
                valid: true,
                errors: [],
            };

            state.tabs.push(tab);
            setActiveModel(tab);
            renderTabs();
            setStatus(`New file: ${normalizedPath}`, 'warning');
        }

        async function createFolder() {
            if (!config.createFolderEndpoint) {
                toast('Folder creation is not available here.', 'error');
                return;
            }

            const folderPath = prompt(`Enter a folder path inside this ${config.entityLabel}:`, 'new_folder');
            if (!folderPath) return;

            try {
                const response = await fetch(config.createFolderEndpoint, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ path: folderPath.trim().replace(/\\/g, '/') }),
                });

                const data = await response.json().catch(() => ({}));
                if (!response.ok) {
                    throw new Error(data.detail || 'Failed to create folder');
                }

                toast('Folder created', 'success');
                await loadFiles();
            } catch (error) {
                toast(error.message, 'error');
            }
        }

        async function renameCurrent() {
            const tab = currentTab();
            if (!tab || !config.renameEndpoint) {
                toast('Select a file to rename.', 'error');
                return;
            }

            const newPath = prompt('Rename current file to:', tab.path);
            if (!newPath || newPath.trim() === tab.path) return;

            const normalizedPath = newPath.trim().replace(/\\/g, '/');
            if (!fileExistsInListing(tab.path)) {
                const oldPath = tab.path;
                tab.path = normalizedPath;
                window.monaco.editor.setModelLanguage(tab.model, inferLanguage(tab.path));
                if (state.currentPath === oldPath) {
                    state.currentPath = tab.path;
                }
                updateTitle();
                renderTabs();
                renderFileList();
                setStatus(`Renamed unsaved tab to ${tab.path}`, 'warning');
                return;
            }

            try {
                const response = await fetch(config.renameEndpoint, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        old_path: tab.path,
                        new_path: normalizedPath,
                    }),
                });

                const data = await response.json().catch(() => ({}));
                if (!response.ok) {
                    throw new Error(data.detail || 'Failed to rename file');
                }

                const oldPath = tab.path;
                tab.path = data.path || normalizedPath;
                window.monaco.editor.setModelLanguage(tab.model, inferLanguage(tab.path));
                if (state.currentPath === oldPath) {
                    state.currentPath = tab.path;
                }
                updateTitle();
                renderTabs();
                await loadFiles();
                toast('File renamed', 'success');
            } catch (error) {
                toast(error.message, 'error');
            }
        }

        async function deleteCurrent() {
            const tab = currentTab();
            if (!tab || !config.deleteEndpoint) {
                toast('Select a file to delete.', 'error');
                return;
            }

            if (!confirm(`Delete ${tab.path}? This cannot be undone from the editor.`)) {
                return;
            }

            if (!fileExistsInListing(tab.path)) {
                closeTab(tab.path, { skipDirtyCheck: true });
                setStatus('Unsaved tab discarded', 'warning');
                return;
            }

            try {
                const response = await fetch(config.deleteEndpoint, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ path: tab.path }),
                });

                const data = await response.json().catch(() => ({}));
                if (!response.ok) {
                    throw new Error(data.detail || 'Failed to delete file');
                }

                const deletedPath = tab.path;
                closeTab(deletedPath, { skipDirtyCheck: true });
                await loadFiles();
                toast('File deleted', 'success');
            } catch (error) {
                toast(error.message, 'error');
            }
        }

        async function open(preferredPath = '') {
            modal.show();

            try {
                await ensureEditor();
                await loadFiles();

                if (preferredPath) {
                    await openFile(preferredPath);
                }

                setTimeout(() => state.editor?.layout(), 25);
            } catch (error) {
                setStatus(error.message, 'danger');
                toast(error.message, 'error');
            }
        }

        els.modal.addEventListener('shown.bs.modal', () => {
            state.editor?.layout();
        });

        els.modal.addEventListener('hide.bs.modal', (event) => {
            const hasDirtyTabs = state.tabs.some(tab => tab.dirty);
            if (hasDirtyTabs && !confirm('Close the editor and discard unsaved changes in open tabs?')) {
                event.preventDefault();
            }
        });

        els.search?.addEventListener('input', renderFileList);

        return {
            open,
            save: saveFile,
            refresh: loadFiles,
            createNew: promptNewFile,
            createFolder,
            renameCurrent,
            deleteCurrent,
            async openPath(path) {
                await open(path);
            },
        };
    };
})();
