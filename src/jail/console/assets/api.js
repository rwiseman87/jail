/* Console API client: token from the URL fragment, token header, JSON requests, and fetch-based SSE streams. */

// `jail console` opens the page as /#token=...; the fragment never reaches the server.
// Keep the token for this tab only and take it out of the address bar.
const TOKEN_KEY = 'jail-token';
const TOKEN_PREFIX = '#token=';
if (location.hash.startsWith(TOKEN_PREFIX)) {
  sessionStorage.setItem(TOKEN_KEY, decodeURIComponent(location.hash.slice(TOKEN_PREFIX.length)));
  history.replaceState(null, '', location.pathname);
}
const token = sessionStorage.getItem(TOKEN_KEY) || '';

export class ApiError extends Error {
  constructor(message, status = 0, data = null) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.data = data;
  }
}

async function parseError(response) {
  let data = null;
  let message = `${response.status} ${response.statusText}`;
  try {
    data = await response.json();
    if (data && typeof data.error === 'string') message = data.error;
  } catch {
    // keep the HTTP status text
  }
  return new ApiError(message, response.status, data);
}

async function rawRequest(method, path, body) {
  const headers = { 'X-Jail-Token': token };
  const init = { method, headers, cache: 'no-store' };
  if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(path, init);
  } catch (err) {
    throw new ApiError(`cannot reach the console server: ${err.message}`);
  }
  if (!response.ok) throw await parseError(response);
  return response;
}

export async function getJson(path) {
  const response = await rawRequest('GET', path);
  return response.json();
}

export async function send(method, path, body) {
  const response = await rawRequest(method, path, body);
  return response.json();
}

export async function getText(path) {
  const response = await rawRequest('GET', path);
  return response.text();
}

export async function stream(pathOrFn, onEvent, { signal } = {}) {
  let delay = 300;
  while (!signal?.aborted) {
    const path = typeof pathOrFn === 'function' ? pathOrFn() : pathOrFn;
    let response;
    try {
      response = await rawRequest('GET', path);
      if (!response.body) throw new ApiError('streaming is not available in this browser');
      delay = 300;
      if (onEvent) onEvent('open', null, null);
      await readSSE(response.body, onEvent, signal);
    } catch (err) {
      if (signal?.aborted) return;
      if (err instanceof ApiError && (err.status === 401 || err.status === 403 || err.status === 404)) {
        if (onEvent) onEvent('fatal', err, null);
        return;
      }
      if (onEvent) onEvent('error', err, null);
    }
    if (signal?.aborted) return;
    await new Promise((resolve) => setTimeout(resolve, delay));
    delay = Math.min(delay * 2, 5000);
  }
}

async function readSSE(body, onEvent, signal) {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  try {
    while (true) {
      if (signal?.aborted) break;
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let boundary;
      while ((boundary = buffer.indexOf('\n\n')) !== -1) {
        const frame = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        handleFrame(frame, onEvent);
      }
    }
  } catch (err) {
    if (signal?.aborted) return;
    throw err;
  } finally {
    try { await reader.cancel(); } catch { /* already closed */ }
  }
}

function handleFrame(frame, onEvent) {
  let event = 'message';
  let id = null;
  const dataLines = [];
  for (const rawLine of frame.split('\n')) {
    const line = rawLine.endsWith('\r') ? rawLine.slice(0, -1) : rawLine;
    if (!line || line.startsWith(':')) continue;
    if (line.startsWith('event:')) event = line.slice(6).trim();
    else if (line.startsWith('data:')) dataLines.push(line.slice(5).trimStart());
    else if (line.startsWith('id:')) id = line.slice(3).trim();
  }
  if (!dataLines.length) return;
  const text = dataLines.join('\n');
  let data = text;
  try { data = JSON.parse(text); } catch { /* plain text event */ }
  if (onEvent) onEvent(event, data, id);
}

export function base64ToBytes(value) {
  const binary = atob(value);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return bytes;
}

export function bytesToBase64(bytes) {
  let binary = '';
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}
