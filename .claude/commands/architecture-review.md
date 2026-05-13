---
description: "Audit architecture documentation for consistency, completeness, and adherence to standards. Use after /write-architecture to catch contradictions, missing ADRs, level violations. Returns audit report — does not modify files."
---

Spawn `architecture-reviewer` sub-agent.

## Process

The reviewer will audit `docs/architecture/` and `docs/adr/` for:

1. **Diagram-prose consistency** — every box and arrow explained
2. **C4 level discipline** — no mixing levels in same diagram
3. **Ownership clarity** — each entity owned by exactly one service
4. **ADR coverage** — every architectural decision has corresponding ADR
5. **Failure mode documentation** — every cross-service flow has failure section
6. **Cross-cutting concerns** — auth, observability, PII have documented sections
7. **Vocabulary consistency** — glossary matches usage in other docs
8. **Evolution readiness** — coupling and dependency direction sensible

## Output

The reviewer returns a report in chat (and saves to `docs/architecture/_review-YYYY-MM-DD.md`):

```markdown
# Architecture Review: <date>

**Verdict**: PASS | PASS WITH CONDITIONS | FAIL
**Findings**: 🔴 X critical | 🟡 Y warnings | 🔵 Z suggestions

## 🔴 Critical issues
[list with file, issue, why critical, fix]

## 🟡 Warnings
[list with file, issue, fix]

## 🔵 Suggestions
[list with file, suggestion]

## Summary
- Strongest area: ...
- Weakest area: ...
- Recommended next session: ...
```

## Verdict thresholds

| Critical | Warnings | Verdict |
|---|---|---|
| 0 | ≤3 | PASS |
| 0 | >3 | PASS WITH CONDITIONS (fix top 3) |
| ≥1 | any | FAIL (block until resolved) |

## What this command does NOT do

- ❌ Modify any files — pure audit
- ❌ Propose alternative architecture — use `/grill-me-arch` for redesign
- ❌ Grade subjectively — only objective consistency checks
- ❌ Demand patterns that aren't necessary

After review:
- If PASS → proceed with implementation (per-service PRDs)
- If PASS WITH CONDITIONS → address top warnings before next iteration
- If FAIL → fix critical issues, re-run `/architecture-review`

If reviewer finds the same critical issue twice across runs — flag that the underlying design has a problem, suggest `/grill-me-arch` revisit.
