#!/usr/bin/env python3
"""Fix encoding issues in dashboard.html"""
import re

with open('app/templates/dashboard.html', 'r', encoding='utf-8') as f:
    content = f.read()

# Replace box drawing characters with dashes
content = re.sub(r'[\u2500-\u257F]+', '-', content)

# Replace em-dash
content = content.replace('\u2014', '-')

# Replace ellipsis
content = content.replace('\u2026', '...')

# Replace smart quotes
content = content.replace('\u201c', '"').replace('\u201d', '"')
content = content.replace('\u2018', "'").replace('\u2019', "'")

with open('app/templates/dashboard.html', 'w', encoding='utf-8') as f:
    f.write(content)

print("Fixed!")
