#!/usr/bin/env python3
"""Idempotent n8n setup (port-forward on 127.0.0.1:15678). Called by n8n-setup.sh.
Env: N8N_EMAIL, N8N_PASSWORD, N8N_API_KEY (may be empty), WEBHOOK_PASSWORD, JELLYFIN_KEY, DISCORD_HOOK, DISCORD_ALERTS_HOOK, OPENAI_KEY,
WORKFLOWS_DIR, and optionally RECORDINGS_PASSWORD + CASTOPOD_API_PASSWORD (family podcast).
Owner, login, API key and credentials go through the editor's REST API (/rest, session cookie); workflows through the
public API (/api/v1, X-N8N-API-KEY). Prints a newly created API key only as NEW_API_KEY=... on stdout."""
import glob, json, os, re, sys, urllib.error, urllib.parse, urllib.request

U = 'http://127.0.0.1:15678'
E = os.environ
LABEL = 'dagalab-setup'   # API key label; keys with this label are this script's
# n8n ties the session cookie to a browser id sent as a header on /rest calls
BROWSER = 'dagalab-setup'
log = lambda m: print(m, file=sys.stderr, flush=True)
cookie = ''

# credential name -> (type, data). Workflows reference them as {"id": "@cred:<name>"}.
CREDENTIALS = {
    'Jellyfin': ('httpHeaderAuth', {'name': 'Authorization', 'value': f'MediaBrowser Token="{E["JELLYFIN_KEY"]}"'}),
    'Sonarr/Radarr webhook': ('httpBasicAuth', {'user': 'arr', 'password': E['WEBHOOK_PASSWORD']}),
    'OpenAI': ('openAiApi', {'apiKey': E['OPENAI_KEY'], 'url': 'https://api.openai.com/v1'}),
    'Discord #media-noise': ('discordWebhookApi', {'webhookUri': E['DISCORD_HOOK']}),
    'Discord #alerts': ('discordWebhookApi', {'webhookUri': E['DISCORD_ALERTS_HOOK']}),
}
# family podcast (Recordings inbox via dufs, Castopod REST API): optional, so the other workflows still deploy without them
PODCAST = bool(E.get('RECORDINGS_PASSWORD') and E.get('CASTOPOD_API_PASSWORD'))
if PODCAST:
    CREDENTIALS['Recordings (n8n)'] = ('httpBasicAuth', {'user': 'n8n', 'password': E['RECORDINGS_PASSWORD']})
    CREDENTIALS['Castopod API'] = ('httpBasicAuth', {'user': 'n8n', 'password': E['CASTOPOD_API_PASSWORD']})
else:
    print('family podcast: secret/podcast n8n-password or secret/castopod api-password missing, skipping that workflow',
          file=sys.stderr)


def scrub(s):
    s = re.sub(r'https://discord(app)?\.com/api/webhooks/\S+', '<webhook>', s)
    for secret in (E['OPENAI_KEY'], E['JELLYFIN_KEY'], E['WEBHOOK_PASSWORD'], E['N8N_PASSWORD'],
                   E.get('RECORDINGS_PASSWORD'), E.get('CASTOPOD_API_PASSWORD')):
        if secret:
            s = s.replace(secret, '<secret>')
    return s[:500]


def call(method, path, body=None, api=False):
    """Returns (status, parsed JSON or text, headers)."""
    global cookie
    h = {'Content-Type': 'application/json', 'Accept': 'application/json'}
    if api:
        h['X-N8N-API-KEY'] = API_KEY
    else:
        h['browser-id'] = BROWSER
        if cookie:
            h['Cookie'] = cookie
    req = urllib.request.Request(U + path, method=method, headers=h, data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw, st, hd = r.read().decode(), r.status, r.headers
    except urllib.error.HTTPError as e:
        raw, st, hd = e.read().decode(), e.code, e.headers
    # the auth cookie is marked Secure (the editor is https behind Envoy): keep it by hand over the http port-forward
    for c in hd.get_all('Set-Cookie') or []:
        if c.startswith('n8n-auth='):
            cookie = c.split(';', 1)[0]
    try:
        return st, json.loads(raw) if raw else None, hd
    except ValueError:
        return st, raw, hd


def data(r):
    return r.get('data', r) if isinstance(r, dict) else r


def items(r):
    """List responses: a bare list, {data: [...]} or (2.50+) {data: {items: [...]}}."""
    d = data(r)
    return d.get('items') if isinstance(d, dict) else d


# 1) owner (only while n8n has none)
st, s, _ = call('GET', '/rest/settings')
if st != 200:
    sys.exit(f'n8n not reachable: GET /rest/settings {st}')
if data(s).get('userManagement', {}).get('showSetupOnFirstLoad'):
    st, r, _ = call('POST', '/rest/owner/setup', {'email': E['N8N_EMAIL'], 'firstName': 'Jim', 'lastName': 'Admin', 'password': E['N8N_PASSWORD']})
    if st != 200:
        sys.exit(f'owner setup failed: {st} {scrub(str(r))}')
    log(f'owner {E["N8N_EMAIL"]}: created')
else:
    log('owner: already set up')

# 2) log in
st, r, _ = call('POST', '/rest/login', {'emailOrLdapLoginId': E['N8N_EMAIL'], 'email': E['N8N_EMAIL'], 'password': E['N8N_PASSWORD']})
if st != 200 or not cookie:
    sys.exit(f'login as {E["N8N_EMAIL"]} failed: {st} {scrub(str(r))}')

# 3) public-API key: reuse the one in Vault if it still works, else replace ours with a new one (shown only once)
API_KEY = E.get('N8N_API_KEY', '')
if API_KEY and call('GET', '/api/v1/workflows?limit=1', api=True)[0] == 200:
    log('api key: ok')
else:
    st, keys, _ = call('GET', '/rest/api-keys')
    if st != 200 or not isinstance(items(keys), list):
        sys.exit(f'listing API keys failed: {st} {scrub(str(keys))}')
    for k in items(keys):
        if k.get('label') == LABEL:
            call('DELETE', f'/rest/api-keys/{k["id"]}')
    st, scopes, _ = call('GET', '/rest/api-keys/scopes')
    body = {'label': LABEL, 'expiresAt': None}
    if st == 200:
        body['scopes'] = items(scopes)
    st, r, _ = call('POST', '/rest/api-keys', body)
    r = data(r) or {}
    API_KEY = r.get('rawApiKey') or r.get('apiKey') or ''
    if st != 200 or not API_KEY or call('GET', '/api/v1/workflows?limit=1', api=True)[0] != 200:
        sys.exit(f'creating the API key failed: {st} {scrub(str(r))}')
    print(f'NEW_API_KEY={API_KEY}')
    log('api key: created')

# 4) credentials, matched by name; always rewritten (stored secrets can't be read back to compare)
st, existing, _ = call('GET', '/rest/credentials')
if st != 200 or not isinstance(items(existing), list):
    sys.exit(f'listing credentials failed: {st} {scrub(str(existing))}')
have = {c['name']: c['id'] for c in items(existing)}
cred_ids = {}
for name, (ctype, cdata) in CREDENTIALS.items():
    body = {'name': name, 'type': ctype, 'data': cdata}
    if name in have:
        st, r, _ = call('PATCH', f'/rest/credentials/{have[name]}', body)
        cred_ids[name] = have[name]
    else:
        st, r, _ = call('POST', '/rest/credentials', body)
        cred_ids[name] = (data(r) or {}).get('id')
    if st not in (200, 201) or not cred_ids[name]:
        sys.exit(f'credential {name}: failed {st} {scrub(str(r))}')
    log(f'credential {name}: {"updated" if name in have else "created"}')

# 5) workflows from git, matched by name: create or overwrite, then activate
ALLOWED_SETTINGS = {'executionOrder', 'timezone', 'saveDataErrorExecution', 'saveDataSuccessExecution', 'saveManualExecutions',
                    'saveExecutionProgress', 'executionTimeout', 'errorWorkflow', 'callerPolicy'}
# A workflow can name another one as {"settings": {"errorWorkflow": "@wf:<name>"}}: those are pushed after the rest,
# once the named workflow has an id and is published (n8n refuses an error workflow with no published version).
refs = lambda wf: str(wf.get('settings', {}).get('errorWorkflow', '')).startswith('@wf:')
wfs = [json.load(open(p)) for p in sorted(glob.glob(os.path.join(E['WORKFLOWS_DIR'], '*.json')))]
wfs = [wf for wf in wfs if PODCAST or wf['name'] != 'family podcast']
wfs.sort(key=refs)
wf_ids = {}
ok = True
for wf in wfs:
    ew = wf.get('settings', {}).get('errorWorkflow', '')
    if refs(wf):
        if ew[len('@wf:'):] not in wf_ids:
            log(f'workflow {wf["name"]}: errorWorkflow {ew} not found in {E["WORKFLOWS_DIR"]}'); ok = False; continue
        wf['settings']['errorWorkflow'] = wf_ids[ew[len('@wf:'):]]
    for node in wf['nodes']:
        for ref in (node.get('credentials') or {}).values():
            if str(ref.get('id', '')).startswith('@cred:'):
                ref['id'] = cred_ids[ref['id'][len('@cred:'):]]
    body = {'name': wf['name'], 'nodes': wf['nodes'], 'connections': wf['connections'],
            'settings': {k: v for k, v in wf.get('settings', {}).items() if k in ALLOWED_SETTINGS}}
    st, r, _ = call('GET', '/api/v1/workflows?name=' + urllib.parse.quote(wf['name']), api=True)
    found = [w for w in items(r) or [] if w['name'] == wf['name']]
    if found:
        wid = found[0]['id']
        st, r, _ = call('PUT', f'/api/v1/workflows/{wid}', body, api=True)
        verb = 'updated'
    else:
        st, r, _ = call('POST', '/api/v1/workflows', body, api=True)
        wid, verb = (r or {}).get('id'), 'created'
    if st not in (200, 201):
        log(f'workflow {wf["name"]}: {verb[:-1]} FAILED {st} {scrub(str(r))}'); ok = False; continue
    st, r, _ = call('POST', f'/api/v1/workflows/{wid}/activate', api=True)
    log(f'workflow {wf["name"]}: {verb}, ' + ('active' if st == 200 else f'activate FAILED {st} {scrub(str(r))}'))
    ok &= st == 200
    if st == 200:   # only a published workflow can be another one's errorWorkflow
        wf_ids[wf['name']] = wid

sys.exit(0 if ok else 1)
