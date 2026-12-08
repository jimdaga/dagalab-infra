#!/usr/bin/env python3
"""Upsert ErsatzTV smart collections by name from smart-collections.yaml (port-forward on 127.0.0.1:18409).
Called by ersatztv-setup.sh. Env: ETV_KEY, COLLECTIONS. --dry-run prints the changes only."""
import json, os, sys, urllib.error, urllib.request
import yaml

U = 'http://127.0.0.1:18409/api/collections/smart'
DRY = '--dry-run' in sys.argv


def call(method, path='', body=None):
    req = urllib.request.Request(U + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={'X-Etv-Api-Key': os.environ['ETV_KEY'], 'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            return r.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:300]


want = yaml.safe_load(open(os.environ['COLLECTIONS']))['collections']
st, have = call('GET')
if st != 200:
    sys.exit(f'listing smart collections failed: {st} {have}')
by_name = {c['name']: c for c in have}
ok, changes = True, 0
for c in want:
    name, query = c['name'], ' '.join(c['query'].split())   # folded YAML -> one line
    cur = by_name.get(name)
    if cur and cur['query'] == query:
        print(f'{name}: ok'); continue
    changes += 1
    print(f'{name}: {"update" if cur else "create"}' + (f'\n    was: {cur["query"]}' if cur else '') + f'\n    now: {query}')
    if DRY:
        continue
    st, r = (call('PUT', '/update', {'id': cur['id'], 'name': name, 'query': query}) if cur
             else call('POST', '/new', {'name': name, 'query': query}))
    if st not in (200, 201, 204):
        print(f'    FAILED {st}: {r}'); ok = False
for name in sorted(set(by_name) - {c['name'] for c in want}):
    print(f'{name}: not in git (left alone)')
print(f'{changes} change(s)' + (' (dry run)' if DRY else ''))
sys.exit(0 if ok else 1)
