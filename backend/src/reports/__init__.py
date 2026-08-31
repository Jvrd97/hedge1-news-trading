# [review:need-review] selfreview-05
# summary: reports package — what the system did over a period, as one stored
# row: the metrics, and the narrative a model writes from them.
"""Periodic self-reports.

One `system_reports` row per period: the metrics computed from the pipeline
tables, and the narrative an LLM writes from those metrics and nothing else
(ADR-0029). Nothing here writes to the pipeline — the module only reads and
summarises.
"""
