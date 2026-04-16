# Execution Controls Implementation Plan

## Completed So Far:
✅ Enhanced tag extraction in backend (blocks, roles, includes)

## Next Steps:

### 1. Add Tag Selector UI Component
- Create CSS for tag chips/badges
- Add tag input with autocomplete
- Show available tags from playbook

### 2. Update Execution Form
- Replace simple check-mode with comprehensive controls section
- Add diff mode toggle
- Add limit hosts input
- Add forks input
- Add become/privilege escalation options

### 3. Update JavaScript (playbook.js)
- Load available tags from metadata
- Handle tag selection/removal
- Collect execution parameters before submit
- Show execution preview modal
- Parse execution summary from output

### 4. Update Execution Endpoint
- Accept new parameters (tags, limit, forks, become, etc.)
- Build ansible-playbook command with flags
- Log execution parameters

### 5. Add Execution Preview
- Modal before execution showing:
  - Final merged variables
  - Selected tags
  - Execution options
  - Command that will be run

### 6. Add Execution Summary
- Parse PLAY RECAP from output
- Display in formatted table
- Show OK/Changed/Failed counts per host

### 7. Add Validation
- Check required variables are filled
- Warn if dangerous options selected
- Block execution if validation fails

## Files to Modify:
- ✅ app/api/playbooks.py (tag extraction enhanced)
- app/templates/playbook.html (UI controls)
- app/static/js/playbook.js (tag handling, execution params)
- app/static/css/playbook.css (tag selector styles)
- app/api/executor.py (execution with new params)
