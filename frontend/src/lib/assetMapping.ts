// Per backend/src/execution/executor.py:120-122 the `asset` field on a trade
// IS the Capital.com epic chosen upstream from the tradeable-epics whitelist
// (e.g. "US500", "GOLD"). No mapping is needed — the legacy SPY rows are an
// older code path and will simply fail epic lookup.
export function epicForAsset(asset: string): string {
  return asset;
}
