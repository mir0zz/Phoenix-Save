import ast, sys
from pathlib import Path

def find_bad_padx_pady(filepath):
    with open(filepath, 'r', encoding='utf-8') as f:
        source = f.read()
    
    tree = ast.parse(source)
    issues = []
    
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            # Check for tk.Button(..., padx=..., pady=...)
            if isinstance(node.func, ast.Attribute):
                func_name = node.func.attr
            elif isinstance(node.func, ast.Name):
                func_name = node.func.id
            else:
                continue
            
            if func_name in ('Button', 'Label', 'Entry', 'Frame', 'Canvas'):
                for kw in node.keywords:
                    if kw.arg in ('padx', 'pady'):
                        line = node.lineno
                        issues.append(f"Line {line}: {func_name} has {kw.arg}=...")
    
    return issues

file = Path("preview_editor.py")
if not file.exists():
    print("preview_editor.py not found in current directory!")
    sys.exit(1)

issues = find_bad_padx_pady(file)
if issues:
    print("FOUND potential issues:")
    for i in issues:
        print(f"  {i}")
else:
    print("No padx/pady in widget constructors found.")