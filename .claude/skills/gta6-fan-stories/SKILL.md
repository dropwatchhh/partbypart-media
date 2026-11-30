---
name: gta6-fan-stories
description: The channel's new theme (owner change of plan 2026-11-30): ORIGINAL fan-made stories (mystery, horror, urban legends) inspired by the world of Grand Theft Auto VI, told in the current Part by Part look, voice, sound, captions, timing and video format. Use when writing, approving, rendering or captioning a story video, or when asked about the GTA 6 theme and its rules.
---

# GTA 6 fan-made stories (theme, rules, workflow)

**Status (2026-11-30):** theme saved. Four story ideas and four town stills are waiting for the owner's approval (`ideas/stories_v1.md`). **Nothing is posted and the daily schedule is OFF** (`queue/daily-post/config.json auto.enabled=false`, cron commented out in the workflow). Do not render, post, or turn the schedule on without the owner's go-ahead. The earlier explainer videos 001-019 stay as they are; 020-023 renders were paused unfinished.

## What changes and what does not
- **Keep:** the current look (low-poly rounded 3D, soft PBR, warm key light, one continuous camera), the Kokoro `am_adam` voice at 1.15x, the generated music/SFX, one-word captions, 70-90 s timing and the vertical 1080x1920 30 fps format, the QA gate, the posting pipeline.
- **Cancelled by the owner:** the visual overhaul and any new tool installs (no baked-in thumbnails, no new software, no Lil D, no signature sound).
- **Change only:** the stories and the towns.

## Facts checked from official sources (2026-11-30). Use nothing beyond these as "real"
- Rockstar's newswire says Grand Theft Auto VI launched on **19 November 2026** for PlayStation 5 and Xbox Series X|S ("Out Now" page); earlier dates were moved from 2025 to 26 May 2026 to 19 November 2026. The launch trailer is set in Vice City, USA, and Rockstar offers a map of Leonida (the in-game US state).
- Rockstar's policy on fan use of its material (support.rockstargames.com, "Policy on posting copyrighted Rockstar Games material"): Take-Two does not object to **non-commercial** use that does not intentionally spoil the plot; leaked footage, spoilers, isolated cutscenes and music/film/book/ad uses are not covered. Questions go to copyright@take2games.com.
- Nothing else is treated as fact. No rumors, leaks or plot details, ever. If a fact is not on an official Rockstar/Take-Two page, do not state it.

## Hard rules for every story
1. **Original only:** own characters, own town, own plot. No game characters, missions, dialogue, logos, footage, music, maps or place names from the game (not "Vice City", "Leonida", character names). The link to GTA 6 is the **mood** (sunny coast, neon city, swamp, small-town road) and the hashtag/caption, nothing more.
2. **No spoilers, no leaks, no copied story beats.** The game is out; do not retell or hint at its real plot.
3. **Say clearly it is fan-made** in every title/caption/description: "Fan-made story, not affiliated with Rockstar Games or Take-Two." Never imply it is official, a leak or real news. Do not present invented events as real; urban legends are told as fiction ("a legend I made up").
4. Each video: a **different** story with a strong hook (first sentence at most 7 words), a **twist**, and a **cliffhanger** ending. No repeats, no near-copies of earlier plots, towns or hooks.
5. Each story gets a **new original town** (sunny coastal / neon city / swamp / small town) built in the current style. **Check every shot for empty or vanishing areas** (no bare floor/sky voids, no objects that pop in or out unmotivated, no blank first frames); look at the frames before any approval request.
6. Characters are the owner's own: describe them in narration; show them only as simple low-poly shapes or silhouettes consistent with the current style (the channel has no presenter or mascot).
7. Honest risk note for the owner: Rockstar's policy covers non-commercial use of its own material; these videos use none of it, but using the game's name in titles/hashtags is still trademark use and monetization is not guaranteed to be safe. Keep the disclaimer; not legal advice.

## Caption format for story videos
Title: a short story title + "(Fan-Made Story)". Caption: one hook line + the sentence "Fan-made story inspired by GTA 6's world. Not affiliated with Rockstar Games or Take-Two." + up to **5** relevant hashtags (e.g. `#fanmade #gta6 #horrorstory #urbanlegend #fanfiction`). Check platform limits (YouTube 3 hashtags shown above the title; TikTok caption <= 2,200). Set the AI label rules from `daily-post/SKILL.md` (generic voice + animation = no AI toggle; keep honest disclosure).

## Workflow (same pipeline, new content)
1. Idea -> owner approval of idea + town still. 2. Narration 220-260 words, one line per scene `S01|text`, hook first, loop "twist then cliffhanger". 3. Fact check is replaced by a **story check**: no invented real-world claims, no game material, disclaimers present. 4. Town + props in code (`video/src/videos/TOWNS/Towns.tsx` has the first four towns), cues, render at CRF 22, mix, finalize, `tools/qa_gate.py`. 5. Captions, manifest, upload. 6. Posting only after the owner turns the schedule back on.

## Files
`ideas/stories_v1.md` (four ideas), town stills source `video/src/videos/TOWNS/Towns.tsx` (Remotion stills `TownCoastal`, `TownNeon`, `TownSwamp`, `TownSmall`; render with `cd video && npx remotion still TownCoastal out.png --gl=swangle`).
