"""Shared low-level clients for multi-consumer external services (ADR-0019).

Each subdirectory (e.g. `capital_com`) hosts ONLY HTTP/auth/retries plumbing.
Business slices live in each consuming module's `api.py`.
"""
