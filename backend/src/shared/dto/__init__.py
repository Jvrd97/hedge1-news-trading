"""Shared, framework-free DTOs passed between modules without coupling them.

These types let one module hand structured data to another (e.g. orchestrator ->
analysis) without the receiver importing the producer's package. `Quote` lives
here so `analysis/` can type a broker quote parameter without importing
`shared.clients.capital_com` (ADR-0003).
"""
