/**
 * Tiny typed fetch wrapper.
 *
 * In production the backend (`hedge1-web`) serves both `/api/*` and the
 * frontend dist on the same origin, so relative paths just work. In dev we
 * read `VITE_API_BASE_URL`-style override (`BUN_PUBLIC_API_BASE`) and fall
 * back to same-origin for parity.
 */

const baseUrl = (typeof process !== "undefined" && process.env.BUN_PUBLIC_API_BASE) || "";

export class ApiError extends Error {
  constructor(
    message: string,
    public readonly status: number
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${baseUrl}${path}`, {
    ...init,
    headers: {
      Accept: "application/json",
      ...init?.headers,
    },
  });
  if (!response.ok) {
    throw new ApiError(`HTTP ${response.status} for ${path}`, response.status);
  }
  return (await response.json()) as T;
}
