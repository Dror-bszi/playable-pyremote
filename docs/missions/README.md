# Mission sync

Work on PlayAble is split into **missions** (tasks). Each mission has:
- a code branch: `feature/<mission-id>`
- a status file: `docs/missions/<mission-id>/STATUS.md` on the **`sync` branch** (never on code branches)

`docs/missions/INDEX.md` on `sync` is the overview of all missions.

## Daily use (Claude Code)
- Start of a session: `/sync-resume <mission-id>` – reads the status from `origin/sync` and tells you exactly where to continue.
- End of a session or before handing over: `/sync-save <mission-id>` – updates the status and commits it to `sync` (asks before committing).
- New mission: `/sync-new`.

The commands use the `mission-sync` agent (`.claude/agents/mission-sync.md`).

## Rules
1. Save before you stop working, even after 20 minutes – the other student may continue.
2. Uncommitted work must be listed under "Work not in git", or it does not exist for anyone else.
3. "Next step" is one concrete action, never "continue".
4. Any git action that changes state needs a "yes" from the user first.

## Without Claude
Read the status on GitHub (switch to the `sync` branch) or run:
`git fetch origin && git show origin/sync:docs/missions/INDEX.md`
