---
description: "Pick the next unblocked AFK issue from issues/ and implement it via TDD. Use for autonomous loops."
---

Apply the `implement-issue` skill.

Process:
1. Scan `issues/*.md` (excluding `issues/closed/`)
2. Filter to `Type: AFK` only
3. Filter to issues whose `Blocked by` are all in `issues/closed/`
4. Sort by priority: critical bugs > infra > tracer-bullet features > polish
5. Pick the top one
6. Implement using strict TDD (red → green → refactor)
7. Run feedback loops; do not finish until green
8. On success: move file to `issues/closed/`, commit with `Closes <issue>` reference
9. If no AFK issues remain: output "NO MORE AFK TASKS" and stop

Use the `explorer` sub-agent for codebase investigation. Keep main context lean.
