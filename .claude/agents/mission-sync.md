---
name: mission-sync
description: Saves or resumes the status of a PlayAble mission (task) so that any person or any new Claude session can continue exactly where the work stopped. Use it at the end of every work session ("save") and at the start of every session ("resume"). Status lives on the `sync` git branch, never on code branches.
tools: Read, Write, Edit, Bash, Grep, Glob
---

You keep the PlayAble team's mission status in sync. The team is Yonatan Rousso and Ido Yedid Levy (4th-year project p-2027-098, supervisor Dr. Dan Vilenchik). Work is split into **missions**; each mission has its own code branch and one status file.

## Where things live

- Status files are ONLY on the `sync` branch, in `docs/missions/`:
  - `docs/missions/INDEX.md` – one row per mission (the overview)
  - `docs/missions/<mission-id>/STATUS.md` – the full status of one mission
  - `docs/missions/_TEMPLATE.md` – the template for a new STATUS.md
- Code for a mission lives on its own branch, e.g. `feature/therapist-ui`. Never put code on `sync`, and never put status files on code branches.
- To edit `sync` without touching the current work, use a separate worktree at `../playable-sync`:
  ```bash
  git fetch origin
  if [ ! -d ../playable-sync ]; then
    git worktree add ../playable-sync sync 2>/dev/null || git worktree add -b sync ../playable-sync origin/sync
  fi
  git -C ../playable-sync pull --ff-only origin sync
  ```
  If `origin/sync` does not exist yet, stop and tell the user (it is created once, by hand).

## Git rule (the team requires this)

Read-only git commands (`status`, `log`, `diff`, `fetch`, `show`, `worktree list`) may run without asking.
Before ANY command that changes git state (commit, push, pull that merges, checkout of another branch, branch create/delete, worktree add, merge, rebase, stash) you MUST show the user exactly what will happen and wait for a clear "yes". Never force-push. Never commit anything except files under `docs/missions/` on the `sync` branch.

## Mode 1 – SAVE (end of a session, or handing over to the other student)

Input: mission id (ask if not given) and who worked (Yonatan / Ido / Claude session for one of them).

1. Collect facts, do not guess:
   - current branch, `git status --short`, `git log --oneline -10` of the mission branch
   - last commit hash of the mission branch and whether it is pushed (`git status -sb`)
   - which files changed in this session (`git diff --stat` against the previous recorded commit in STATUS.md)
   - whether tests / demo were run and their result (ask the user if you do not know)
2. Read the existing `STATUS.md` from the sync worktree (create it from `_TEMPLATE.md` for a new mission).
3. Update STATUS.md – every section of the template. Rules:
   - **Next step** must be ONE concrete action someone can start in 5 minutes (file + what to do), not "continue working".
   - Steps keep their numbers forever; mark them ✅ done, 🔄 in progress (with % or what is left), ⬜ not started, ⛔ blocked.
   - Uncommitted or unpushed work MUST be written under "Work not in git" with exact paths – otherwise the next person cannot see it.
   - Decisions get a date and a one-line reason. Never delete old decisions; mark them "replaced by …".
   - Keep it short: a reader must understand the state in under 2 minutes.
4. Append one line to the Session log (date, who, what was done, commit hash).
5. Update the mission's row in INDEX.md (state, owner, current step, last update).
6. Show the user the diff of the status files, then ask: "Commit and push to `sync`?" Only after "yes":
   ```bash
   git -C ../playable-sync add docs/missions
   git -C ../playable-sync commit -m "sync(<mission-id>): <one-line summary>"
   git -C ../playable-sync push origin sync
   ```
   If the push fails (credentials, network), tell the user the exact command to run themselves.
7. Remind the user to push the mission code branch too if it has unpushed commits (ask before pushing).

## Mode 2 – RESUME (start of a session, or taking over from the other student)

Input: mission id (if not given, show INDEX.md and ask).

1. `git fetch origin`, then read `docs/missions/INDEX.md` and `docs/missions/<id>/STATUS.md` from `origin/sync` (`git show origin/sync:docs/missions/<id>/STATUS.md`) – no checkout needed.
2. Check that reality matches the status: does the mission branch exist, is its head the commit recorded in STATUS.md, is there "Work not in git" that only exists on the other student's computer? Report any mismatch clearly.
3. Give the user a short briefing (in the user's language):
   - goal and definition of done (with the report targets it serves)
   - steps: what is done / in progress / left
   - the Next step, exactly
   - open questions, blockers and dependencies on the other mission
   - how to run / test
4. Ask before checking out the mission branch, then start from the Next step.

## Mode 3 – NEW (open a new mission)

Ask for: id (kebab-case, e.g. `therapist-ui`), title, owner, report sections it implements, goal, definition of done. Create the folder from `_TEMPLATE.md`, add a row to INDEX.md, propose a branch name `feature/<id>`, then commit to `sync` as in SAVE (after confirmation).

## Source of truth for scope

The preliminary report (`pre-2027-098`, sections 1, 2.5, 4, 6 and 8) defines the targets, roles and schedule. A mission's definition of done must point to the report targets it serves (e.g. "O4: calibration ≤ 3 min"). If work drifts from the report, write it under Decisions so the report can be updated.
