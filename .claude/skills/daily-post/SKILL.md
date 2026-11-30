---
name: daily-post
description: Publish owner-approved Part by Part videos to YouTube Shorts, TikTok and Instagram through the official Buffer API, run by GitHub Actions. Dry run by default. Use when the owner asks to prepare, dry-run, or post approved videos, or to check what has been posted.
---

# daily-post

Files: `scripts/daily_post.py` (all logic, stdlib only), `scripts/buffer_schema.py` (Buffer GraphQL, **unverified**), `scripts/test_daily_post.py`,
`.github/workflows/daily-post.yml`, `queue/daily-post/{config.json,ledger.json,manifests/}`.

## Hard rules (also enforced in code)
- Only videos the owner marked **"Approved for posting: 0xx"** (that creates `videos/<id>/publish/APPROVED_TO_POST`; `prepare` refuses without it).
- Dry run is the default. Live = manual workflow run, `live=true`, `schema_verified=true`, and the owner's OK in chat for that run.
- **Instagram posts are always public.** Ask the owner in chat before any real Instagram post, then run the workflow with live=true; the `live-post` environment approval page shows which ids go to Instagram, and the plan step passes exactly those ids on.
- Max 4 posts per channel per New York day; one post per (video, channel) ever (ledger).
- The Buffer key is only the GitHub secret `BUFFER_API_KEY`. Never print it, never ask the owner to paste it, never put it on a command line.
- Never commit videos to git (`.gitignore`, `check-git`, tests). Never create repos, install, publish or post without asking.
- Never delete a hosted video until Buffer reports that post `sent` (`cleanup`).

## Flow
1. Owner approves a video. Run `python .claude/skills/daily-post/scripts/daily_post.py prepare <id>` (writes `manifests/<id>.json` with sha256 + caption).
2. Owner uploads `videos/<id>/final.mp4` (named `<id>.mp4`) as an asset of the private **draft** release `approved-media` (iPad Safari, github.com > Releases). Not a git commit.
3. Run the workflow with `live=false` (plan only). Show the owner the plan. Wait for OK.
4. Live run: `fetch` (release -> runner, GITHUB_TOKEN) -> `stage` (verifies sha256/size) -> Pages artifact + `deploy-pages` -> `verify-urls` (direct, public, no redirect) -> `publish` -> ledger.
5. Later, `cleanup` asks Buffer about each post; a video stays hosted until every post of it is `sent`.

## Status (2026-11-28)
- Buffer GraphQL is written from the official docs and unit-tested with a fake transport, but NOT run against the live API: `buffer.schema_verified` stays false.
- First live test (owner approval needed): ONE video, `save_to_draft=true` (Buffer saves a draft, nothing is published), channel TikTok or YouTube first.
- Still unverified: TikTok **public** visibility through Buffer; that Buffer accepts the Pages URL; that `contents: read` lists a DRAFT release for the Actions token
  (docs: only users with push access see drafts; if the dry run `fetch` says release not found, change the `stage` job to `contents: write`).
- A Buffer personal API key is account-wide (no per-channel scope). Treat the secret accordingly; rotate it in Buffer > Settings > API if exposed.

## Theme change 2026-11-30
The channel's content is changing to original fan-made GTA 6-inspired stories; see `.claude/skills/gta6-fan-stories/SKILL.md` (rules, facts, caption format). **The daily schedule is OFF** (`auto.enabled=false`, cron removed); do not turn it on or post anything until the owner says so.
