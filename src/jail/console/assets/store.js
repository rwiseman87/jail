/* In-memory state hydrated from /api/state and refreshed on server events. */

import { ApiError, getJson, send, stream } from './api.js';

export const store = {
  data: null,
  listeners: new Set(),
  _refreshing: null,
  _again: false,
};

export function subscribe(listener) {
  store.listeners.add(listener);
  return () => store.listeners.delete(listener);
}

function notify() {
  for (const listener of store.listeners) listener(store.data);
}

export async function refresh() {
  if (store._refreshing) {
    store._again = true;
    return store._refreshing;
  }
  store._refreshing = (async () => {
    try {
      const data = await getJson('/api/state');
      store.data = data;
    } catch (err) {
      if (!store.data) store.data = { error: err.message, revision: '' };
      else store.data = { ...store.data, _connectionError: err.message };
    } finally {
      store._refreshing = null;
      notify();
      if (store._again) {
        store._again = false;
        queueMicrotask(refresh);
      }
    }
    return store.data;
  })();
  return store._refreshing;
}

export async function act(verb, payload = {}) {
  const revision = store.data?.revision;
  try {
    const response = await send('POST', `/api/actions/${encodeURIComponent(verb)}`, { ...payload, revision });
    if (store.data && response.revision) store.data = { ...store.data, revision: response.revision };
    await refresh();
    return response.result;
  } catch (err) {
    if (err instanceof ApiError && err.status === 409) await refresh();
    throw err;
  }
}

export function startEvents() {
  const controller = new AbortController();
  stream('/api/events', (event, data) => {
    if (event === 'state' && data) {
      if (!store.data || data.revision !== store.data.revision) refresh();
    } else if (event === 'open') {
      refresh();
    }
  }, { signal: controller.signal });
  window.addEventListener('focus', () => refresh());
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
  return controller;
}
