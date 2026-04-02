# consolidate-memory

Run the memory consolidation script to update all three memory files from recent conversation logs.

## What this does
1. Reads the last 24hrs of Claude Code session logs from `~/.claude/projects/`
2. Uses GPT-5.2 to extract decisions, code changes, errors, and run results
3. Updates `memory/recent-memory.md` (rolling 48hr context)
4. Updates `memory/project-memory.md` (current project state)
5. Promotes stable facts from recent → `memory/long-term-memory.md`

## Steps

Run the consolidation script:

```bash
cd c:/Users/boban/video-automation && python scripts/consolidate_memory.py
```

After it completes, read and display a summary of what changed:

```
Read memory/recent-memory.md
Read memory/project-memory.md
```

Report to the user:
- What was updated in each file
- Any new facts promoted to long-term memory
- Whether the project status changed
