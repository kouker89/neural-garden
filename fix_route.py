import os
path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'server.py')
with open(path, 'r', encoding='utf-8') as f:
    lines = f.readlines()

# Find root route at line ~544
for i, line in enumerate(lines):
    if '@app.route("/")' in line:
        print(f'Root route at line {i+1}')
        # The next send_file is the one to change
        for j in range(i, min(i+5, len(lines))):
            if 'return send_file' in lines[j]:
                print(f'Changing line {j+1}: {lines[j].rstrip()}')
                lines[j] = '    return send_file(os.path.join(BASE_DIR, "neural-garden-force.html"))\n'
                print(f'To: {lines[j].rstrip()}')
                break
        break

with open(path, 'w', encoding='utf-8') as f:
    f.writelines(lines)
print('Done')
