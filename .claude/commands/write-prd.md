---
description: "Generate a PRD from the alignment achieved in grill-me. Saves to issues/PRD-<slug>.md."
---

Apply the `write-a-prd` skill.

If a `grill-me` session has not happened in this conversation, STOP and tell the user to run `/grill-me` first. PRD without alignment = garbage.

Otherwise, fill the PRD template using ONLY information that was discussed. Do not invent details. Save to `issues/PRD-<slug>.md` and report the path.

Do NOT read the PRD back to the user as a lecture — just report the file path.
