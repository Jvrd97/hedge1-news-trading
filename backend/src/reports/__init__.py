# [review:need-review] selfreview-02
# summary: reports package — what the system did over a period, as one stored row.
"""Periodic self-reports.

One `system_reports` row per period: the metrics computed from the pipeline
tables, and (from a later slice) an LLM narrative over them. Nothing here
writes to the pipeline — the module only reads and summarises.
"""
