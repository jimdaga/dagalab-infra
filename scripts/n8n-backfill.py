#!/usr/bin/env python3
"""Send every Jellyfin movie / show not yet tagged ai-reviewed through the ErsatzTV curator, as a synthetic
Sonarr/Radarr import with backfill: true (no wait, no retries, no Discord post per item). Run via n8n-backfill.sh.
Env: JELLYFIN_KEY, N8N_WEBHOOK_PASSWORD; Jellyfin on 127.0.0.1:18096, n8n on 127.0.0.1:15678.
Safe to stop and re-run: reviewed items are skipped here and again in the workflow.
--rereview: send every item again (after adding a channel to channels.yaml or changing its rules); the workflow replaces
the AI's etv-* / ai-* tags and keeps all others. Costs one AI call per item."""
import argparse, base64, collections, json, os, posixpath, sys, time, urllib.request

JF = 'http://127.0.0.1:18096'
HOOK = 'http://127.0.0.1:15678/webhook/arr-import'
ROOTS = {'Movie': '/data/movies/', 'Series': '/data/tv/'}   # Radarr / Sonarr roots: what imports would cover

ap = argparse.ArgumentParser()
ap.add_argument('--dry-run', action='store_true', help='list what would be sent')
ap.add_argument('--limit', type=int, default=0, help='send at most N items')
ap.add_argument('--rereview', action='store_true', help='also send items already reviewed (their AI tags are replaced)')
ap.add_argument('--interval', type=float, default=10, help='seconds between items (default 10)')
args = ap.parse_args()

JH = {'Authorization': f'MediaBrowser Token="{os.environ["JELLYFIN_KEY"]}"'}


def jf(path):
    return json.load(urllib.request.urlopen(urllib.request.Request(JF + path, headers=JH)))


def reviewed():
    r = jf('/Items?Recursive=true&CollapseBoxSetItems=false&IncludeItemTypes=Movie,Series&Tags=ai-reviewed&Fields=Tags')
    return r['Items']


done = {i['Id'] for i in reviewed()}
items = jf('/Items?Recursive=true&CollapseBoxSetItems=false&IncludeItemTypes=Movie,Series&Fields=ProviderIds,Path,ProductionYear&SortBy=SortName')['Items']
todo = [i for i in items if (i.get('Path') or '').startswith(ROOTS.get(i['Type'], '//none')) and (args.rereview or i['Id'] not in done)]
if args.limit:
    todo = todo[:args.limit]
print(f'{len(items)} movies/shows in Jellyfin, {len(done)} already reviewed, sending {len(todo)}'
      f'{" (re-review)" if args.rereview else ""} (~{len(todo) * args.interval / 60:.0f} min)', flush=True)

auth = 'Basic ' + base64.b64encode(f'arr:{os.environ["N8N_WEBHOOK_PASSWORD"]}'.encode()).decode()
for n, i in enumerate(todo, 1):
    ids = i.get('ProviderIds') or {}
    if i['Type'] == 'Movie':
        body = {'eventType': 'Download', 'backfill': True, 'rereview': args.rereview, 'movie': {
            'title': i['Name'], 'year': i.get('ProductionYear'), 'tmdbId': ids.get('Tmdb', ''),
            'folderPath': posixpath.dirname(i['Path'])}}
    else:
        body = {'eventType': 'Download', 'backfill': True, 'rereview': args.rereview, 'series': {
            'title': i['Name'], 'year': i.get('ProductionYear'), 'tvdbId': ids.get('Tvdb', ''), 'path': i['Path']}}
    label = f'[{n}/{len(todo)}] {i["Type"].lower():6} {i["Name"]} ({i.get("ProductionYear")})'
    if args.dry_run:
        print(label)
        continue
    req = urllib.request.Request(HOOK, data=json.dumps(body).encode(), method='POST',
                                 headers={'Content-Type': 'application/json', 'Authorization': auth})
    try:
        st = urllib.request.urlopen(req).status
    except urllib.error.HTTPError as e:
        st = e.code
    print(f'{label}: HTTP {st}', flush=True)
    if st != 200:
        sys.exit(f'webhook refused the item (HTTP {st}): is the workflow active?')
    if n < len(todo):
        time.sleep(args.interval)

if args.dry_run or not todo:
    sys.exit(0)

# the last executions are still running: wait until the reviewed count stops growing (at most 5 min)
print('waiting for the last reviews to finish...', flush=True)
if args.rereview:   # the reviewed count doesn't change on a re-review: give the last few executions time
    time.sleep(90)
last, still = -1, 0
for _ in range(0 if args.rereview else 30):
    time.sleep(10)
    cur = len(reviewed())
    still = still + 1 if cur == last else 0
    last = cur
    if cur >= len(done) + len(todo) or still >= 3:
        break

tagged = jf('/Items?Recursive=true&CollapseBoxSetItems=false&IncludeItemTypes=Movie,Series&Tags=ai-reviewed&Fields=Tags')['Items']
new = [i for i in tagged if i['Id'] not in done]
print(f'\nreviewed now: {len(tagged)}' + ('' if args.rereview else
      f' ({len(new)} in this run; {len(todo) - len(new)} sent but not tagged, see n8n Executions)'))
chan = collections.Counter(t for i in tagged for t in i.get('Tags', []) if t.startswith('etv-'))
none = sum(1 for i in tagged if not any(t.startswith('etv-') for t in i.get('Tags', [])))
for t, c in chan.most_common():
    print(f'  {t:24} {c}')
print(f'  {"(no channel)":24} {none}')
ai = collections.Counter(t for i in tagged for t in i.get('Tags', []) if t.startswith('ai-') and t != 'ai-reviewed')
print('top ai- tags: ' + ', '.join(f'{t} {c}' for t, c in ai.most_common(25)))
