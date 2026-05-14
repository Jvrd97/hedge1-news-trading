"""risk module — gates, sizes, and persists a TradeIntent from an analysis signal.

Slice #1 risk is a deterministic stub: it checks direction, an existing-trade
guard, TP/SL side correctness, the broker's min-distance rule, and a
confidence-scaled position size. No VaR / Kelly / correlations — that is slice #8.
Cross-module access is via `risk.api` only (ADR-0003).
"""
