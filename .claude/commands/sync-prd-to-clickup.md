---
description: "Take a local PRD markdown and create corresponding ClickUp tasks (vertical slices) with dependencies."
---

Apply the `clickup-issues` skill to create ClickUp tasks from a local PRD.

Process:
1. Find the PRD file: $ARGUMENTS (or default to most recent `issues/PRD-*.md`)
2. Read it fully
3. Apply `prd-to-issues` skill logic to determine vertical slices and dependencies
4. For each slice:
   - Create ClickUp task via `mcp__clickup__create_task`
   - Set name, description (full slice content)
   - Add tags: `type-afk` or `type-human` based on issue type
   - Add tag for size: `size-s` / `size-m` / `size-l`
   - Set priority based on slice order (slice 1 = highest, etc.)
5. After all tasks created, set up dependencies:
   - For each task with "Blocked by", call `mcp__clickup__add_task_dependency`
6. Output summary: list of created tasks with their ClickUp URLs

Ask for the target list_id if not in scope. Use `mcp__clickup__get_workspace_hierarchy` if you need to discover available lists.

Do NOT keep local markdown issue files in this mode — only the PRD remains in git.
