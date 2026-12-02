// All requests to the dashboard server: session cookie, CSRF token on mutations, consistent errors.

let csrf = null;
let csrfPromise = null;

export class ApiError extends Error {
  constructor(status, message, code = 'error', retryable = false) {
    super(message);
    this.status = status;
    this.code = code;
    this.retryable = retryable;
  }
}

async function token() {
  if (csrf) return csrf;
  csrfPromise ??= fetch('/api/v2/session', {credentials: 'same-origin', cache: 'no-store'})
    .then(r => (r.status === 401 ? toLogin() : r.json()))
    .then(b => (csrf = b.data.csrf))
    .finally(() => { csrfPromise = null; });
  return csrfPromise;
}

let leaving = false;
function toLogin() {
  if (!leaving) {                     // several requests may see 401 at once: one redirect, not competing ones
    leaving = true;
    location.replace('/login');
  }
  throw new ApiError(401, 'login required', 'login_required');
}

async function parse(response) {
  const text = await response.text();
  let body = null;
  try { body = text ? JSON.parse(text) : null; } catch { body = null; }
  if (response.status === 401) toLogin();
  if (!response.ok || (body && body.ok === false)) {
    const e = (body && body.error) || {};
    const message = typeof e === 'string' ? e : (e.message || (body && (body.msg || body.error)) || `request failed (${response.status})`);
    throw new ApiError(response.status, String(message), e.code || 'error', Boolean(e.retryable));
  }
  return body;
}

/** GET JSON. Legacy endpoints answer their own payload; v2 endpoints answer {ok, data}. */
export async function get(path, {signal} = {}) {
  const response = await fetch(path, {credentials: 'same-origin', cache: 'no-store', signal});
  return parse(response);
}

/** POST JSON with the CSRF token and an idempotency key (a double click runs the action once). */
export async function post(path, body = {}, {idempotencyKey = crypto.randomUUID()} = {}) {
  const response = await fetch(path, {
    method: 'POST',
    credentials: 'same-origin',
    headers: {'Content-Type': 'application/json', 'X-CSRF-Token': await token(), 'X-Dashboard': '1',
              'Idempotency-Key': idempotencyKey},
    body: JSON.stringify(body),
  });
  return parse(response);
}

export async function logout() {
  await post('/api/v2/session/logout', {});
  location.href = '/login';
}
