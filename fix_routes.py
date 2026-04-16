"""Quick script to add user_context to all routes in main.py"""
import re

with open('app/main.py', 'r', encoding='utf-8') as f:
    content = f.read()

# Pattern to match TemplateResponse calls without user_context
pattern = r'(return templates\.TemplateResponse\(\s+\"(\w+\.html)\",\s+\{[^}]*\"user\": user,)(\s+)(\"active_page\")'

def replacement(match):
    return f'{match.group(1)}\n            "user_context": user_context,{match.group(3)}{match.group(4)}'

# Apply replacement
new_content = re.sub(pattern, replacement, content)

# Also ensure get_user_context is called before each TemplateResponse
# Find each function that doesn't have user_context yet
functions_pattern = r'(@app\.get\([^)]+response_class=HTMLResponse\)\s+async def \w+\([^)]+\):\s+\"\"\"[^\"]+\"\"\"\s+)((?!user_context = get_user_context))'

def add_user_context(match):
    # Check if the function body starts with a return
    after_docstring = match.group(2)
    if after_docstring.strip().startswith('return templates'):
        return match.group(1) + 'user_context = get_user_context(request)\n    '
    return match.group(0)

new_content = re.sub(functions_pattern, add_user_context, new_content, flags=re.MULTILINE | re.DOTALL)

with open('app/main.py', 'w', encoding='utf-8') as f:
    f.write(new_content)

print("Routes updated successfully!")
