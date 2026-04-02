# research-scout

Hunt for new information that challenges or updates existing project knowledge.

## What this does
1. Reads project context from `memory/long-term-memory.md`
2. Generates targeted search queries with GPT (fal.ai updates, model releases, API changes, etc.)
3. Searches Hacker News (Algolia API), Reddit (JSON API), and the open web (DuckDuckGo)
4. GPT cross-references each finding against existing knowledge — discards redundant results
5. Appends validated findings to `memory/long-term-memory.md` → `## New Learnings (Staging)`

## Steps

Run the scout:

```bash
cd c:/Users/boban/video-automation && python scripts/research_scout.py
```

Then show the user what was found:

```
Read memory/long-term-memory.md
```

Find and display the `## New Learnings (Staging)` section contents.

Report:
- How many findings were added
- Any findings that could require immediate action (API changes, deprecations, pricing)
- Whether anything contradicts current project decisions
