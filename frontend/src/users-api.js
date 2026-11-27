// Same-origin Stage 3 user routes. Auth0 owns token acquisition and renewal.
// Each request acquires a token, sends it once, then maps the API response.
export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

const REQUEST_TIMEOUT_MS = 20000;
const fieldNames = { name: "Name", age: "Age", birth_state: "Birth state" };

function errorMessage(status, detail) {
  if (status === 401) return "Your session has expired. Sign in again.";
  if (status === 403)
    return "Your account does not have permission for this action.";
  if (status === 422 && Array.isArray(detail)) {
    return detail
      .map(({ loc, msg }) => {
        const label = fieldNames[loc?.at(-1)] ?? "Request";
        return `${label}: ${msg}`;
      })
      .join("\n");
  }
  if (status === 404)
    return "This record could not be found. Refresh the directory.";
  if (status === 503)
    return "The service is temporarily unavailable. Try again later.";
  return "The request could not be completed. Refresh the directory before retrying.";
}

export function createUsersApi(getAccessToken) {
  async function request(path, { method = "GET", body, signal } = {}) {
    let token;
    try {
      token = await getAccessToken();
    } catch {
      throw new ApiError(401, errorMessage(401));
    }
    if (!token) throw new ApiError(401, errorMessage(401));
    signal?.throwIfAborted();
    const headers = { Authorization: `Bearer ${token}` };
    if (body !== undefined) headers["Content-Type"] = "application/json";
    const timeout = AbortSignal.timeout(REQUEST_TIMEOUT_MS);
    let response;
    try {
      response = await fetch("/api/users" + path, {
        method,
        headers,
        signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
        credentials: "omit",
        mode: "same-origin",
        redirect: "error",
        body: JSON.stringify(body),
        cache: "no-store",
      });
    } catch (error) {
      if (signal?.aborted) throw error;
      throw new ApiError(
        0,
        "Connection interrupted. Refresh the directory before retrying.",
      );
    }
    if (!response.ok) {
      const data = await response.json().catch(() => null);
      throw new ApiError(
        response.status,
        errorMessage(response.status, data?.detail),
      );
    }
    return response.status === 204 ? null : response.json();
  }

  return {
    list: (state, signal) =>
      request(state ? "?" + new URLSearchParams({ birth_state: state }) : "", {
        signal,
      }),
    create: (fields) => request("", { method: "POST", body: fields }),
    replace: (id, fields) => request("/" + id, { method: "PUT", body: fields }),
    remove: (id) => request("/" + id, { method: "DELETE" }),
  };
}

// This unverified claim controls visible buttons only. FastAPI verifies every request.
export function permissionsForDisplay(accessToken) {
  try {
    const payload = accessToken
      .split(".")[1]
      .replace(/-/g, "+")
      .replace(/_/g, "/");
    const { permissions } = JSON.parse(atob(payload));
    return new Set(Array.isArray(permissions) ? permissions : []);
  } catch {
    return new Set();
  }
}
