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

async function buildApiError(response: Response, path: string): Promise<ApiError> {
  const fallbackMessage = `HTTP ${response.status} for ${path}`;
  const contentType = response.headers.get("content-type") ?? "";

  if (contentType.includes("application/json")) {
    const payload = (await response.json()) as { detail?: unknown };
    if (typeof payload.detail === "string" && payload.detail.length > 0) {
      return new ApiError(payload.detail, response.status);
    }
  }

  const text = await response.text();
  const message = text.trim() || fallbackMessage;
  return new ApiError(message, response.status);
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
    throw await buildApiError(response, path);
  }
  return (await response.json()) as T;
}
