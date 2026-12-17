# Family podcast on dagalab: design

Date: 2026-12-16 (second version: Castopod replaces Astropod)

## Intent

The user records a podcast with their child in the Yoto app most nights and can share each file from the phone. They want:

- every recording backed up on the NAS;
- a web page where family can listen. **The family is very bad at tech: no app, no account, nothing to learn**;
- an n8n pipeline that transcribes each episode, names it and writes a summary.

Decided with the user: not open to the public; episodes publish automatically; Whisper runs in the cluster; summaries may
use the child's name; listening is web only (no podcast apps); only maintained software; the existing Audiobookshelf stays
the user's own and is not involved.

**Open on purpose:** how family gets past the lock. A private link may work if an aunt can bookmark it; the alternative is an easy family word. It is tested
with real people in Task 5, and nothing else depends on the outcome.

Success: share a recording from the phone at home; with no further action it appears, titled and summarised, and the least
technical relative can play it on their own phone.

## Privacy rules

- `dagalab-infra` is a public repo. The child's name, podcast title, description, cover, transcripts and summaries never
  go into git; nor does any key for the lock.
- Audio leaves the house only to listeners. The transcript (text) goes to OpenAI (the user's existing account).
- Castopod is built for public, federated shows. Everything outside the lock is unreachable, so nothing federates.

## Flow

1. iPhone Shortcut uploads the file to `recordings.lab.internal` (LAN only): the **backup is done at this point**.
2. Every 10 minutes n8n looks for recordings with no finished marker. For each: Whisper -> OpenAI -> create and publish in
   Castopod -> write the marker -> Discord message with text ready to forward to family.

No step needs the one after it to be up. A missed night is picked up by a later run.

## Components (no custom application)

| Part | Where | Notes |
|---|---|---|
| `recordings` | `argocd/apps/recordings`, ns `media` | `dufs` 0.47.0 file server over the new share. Without `--allow-delete` it refuses to overwrite or delete |
| `castopod` | `argocd/apps/castopod`, ns `castopod` | Castopod 1.15.7 + MariaDB, data on Longhorn |
| `whisper` | `argocd/apps/whisper`, ns `media` | `whisper-asr-webservice` v2.0.1, CPU, in-cluster only |
| workflow "Family podcast" | `helm/charts/n8n-workflows/workflows/` | Existing n8n, pushed by `scripts/n8n-setup.sh` |
| `castopod-gate` | part of the `castopod` app | nginx in front of the public site: the lock. Replaceable without touching the rest |
| DSM share `yoto` | `/volume2/yoto`, claim `yoto` | `inbox/` (originals), `processed/` (one JSON per recording: title, summary, transcript). In Hyper Backup |

## Castopod: what was checked

- The REST API creates an episode from mp3/m4a with title and description, then publishes it. It can't edit or delete:
  titles are fixed in Castopod's admin page.
- It has no password option for the site that we could find.
- Maintenance: patch releases on 2026-10-21 and 2026-11-19 (security), but only fixes since February, 2.0 idle since
  October 2025, mostly one developer. Accepted because the originals, titles and transcripts all live on the NAS, outside it.
- **Exit:** if Castopod dies or is too busy for the family, a plain page of titles and play buttons can be generated from
  `processed/`.

## Security

- Public: only the gate. `/cp-admin`, `/cp-auth`, `/cp-install` and `/api` answer 404 from the internet; admin works from
  the home network only.
- `cp-install` creates the first admin on an empty server, so setup finishes before any public route exists.
