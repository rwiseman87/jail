/* Small DOM helpers. Text always goes through textContent; no HTML from data. */

export function h(tag, props, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value == null || value === false) continue;
    if (key === 'class') el.className = value;
    else if (key === 'dataset') Object.assign(el.dataset, value);
    else if (key === 'style') Object.assign(el.style, value);
    else if (key.startsWith('on') && typeof value === 'function') {
      el.addEventListener(key.slice(2).toLowerCase(), value);
    } else if (key === 'value') el.value = value;
    else if (key === 'checked') el.checked = Boolean(value);
    else if (key === 'disabled') el.disabled = Boolean(value);
    else if (key === 'selected') el.selected = Boolean(value);
    else if (key === 'open') el.open = Boolean(value);
    else if (value === true) el.setAttribute(key, '');
    else el.setAttribute(key, String(value));
  }
  append(el, children);
  return el;
}

function append(parent, children) {
  for (const child of children) {
    if (child == null || child === false) continue;
    if (Array.isArray(child)) append(parent, child);
    else if (child instanceof Node) parent.appendChild(child);
    else parent.appendChild(document.createTextNode(String(child)));
  }
  return parent;
}

function clear(el) {
  while (el.firstChild) el.removeChild(el.firstChild);
  return el;
}

export function mount(el, ...children) {
  clear(el);
  append(el, children);
  return el;
}

export function fmtDuration(seconds) {
  if (seconds == null || Number.isNaN(seconds)) return '—';
  const s = Math.max(0, Math.floor(seconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  if (h > 0) return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}`;
  return `${m}m ${String(sec).padStart(2, '0')}s`;
}

export function fmtWhen(iso) {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const pad = (value) => String(value).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

export function timeAgo(epochSeconds) {
  if (epochSeconds == null) return '—';
  const diff = Math.max(0, Date.now() / 1000 - epochSeconds);
  if (diff < 60) return 'just now';
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
  if (diff < 86400 * 30) return `${Math.floor(diff / 86400)}d ago`;
  return fmtWhen(new Date(epochSeconds * 1000).toISOString());
}

export function fmtBytes(bytes) {
  if (bytes == null) return '—';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function runSeconds(run, now = Date.now() / 1000) {
  const start = new Date(run.started_at).getTime() / 1000;
  const end = run.finished_at ? new Date(run.finished_at).getTime() / 1000 : now;
  return Math.max(0, end - start);
}

export function toast(message, kind = 'info', timeout) {
  const box = document.getElementById('toasts');
  if (!box) return;
  const el = h('div', { class: `toast ${kind}` }, message);
  box.appendChild(el);
  const ms = timeout ?? (kind === 'bad' ? 9000 : 4500);
  window.setTimeout(() => el.remove(), ms);
}

let lastFocus = null;

export function openDialog({ title, eyebrow = '', body, footer, wide = false, onClose, className = '' }) {
  const id = `dlg-${Math.random().toString(36).slice(2, 9)}`;
  lastFocus = document.activeElement;
  const titleEl = h('h2', { class: 'h3', id }, title);
  const closeBtn = h('button', { class: 'dialog-close', type: 'button', 'aria-label': 'Close', onclick: () => close() }, '×');
  const head = h('div', { class: 'dialog-head' }, h('div', {}, eyebrow ? h('p', { class: 'eyebrow' }, eyebrow) : null, titleEl), closeBtn);
  const bodyEl = h('div', { class: 'dialog-body' });
  append(bodyEl, [body]);
  const footEl = footer ? h('div', { class: 'dialog-foot' }, footer) : null;
  const dialog = h('div', { class: `dialog${wide ? ' wide' : ''}${className ? ` ${className}` : ''}`, role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': id, tabindex: '-1' }, head, bodyEl, footEl);
  const overlay = h('div', { class: 'overlay' }, dialog);
  let closed = false;

  function close(result) {
    if (closed) return;
    closed = true;
    document.removeEventListener('keydown', onKey, true);
    overlay.remove();
    if (onClose) onClose(result);
    if (lastFocus && typeof lastFocus.focus === 'function') lastFocus.focus();
  }

  function focusables() {
    return [...dialog.querySelectorAll('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])')]
      .filter((el) => !el.disabled && el.offsetParent !== null);
  }

  function onKey(event) {
    if (event.key === 'Escape') {
      event.preventDefault();
      close();
      return;
    }
    if (event.key !== 'Tab') return;
    const items = focusables();
    if (!items.length) { event.preventDefault(); dialog.focus(); return; }
    const first = items[0];
    const last = items[items.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  }

  overlay.addEventListener('mousedown', (event) => {
    if (event.target === overlay) close();
  });
  document.addEventListener('keydown', onKey, true);
  document.getElementById('overlays').appendChild(overlay);
  const firstField = dialog.querySelector('input:not([type="hidden"]), textarea, select');
  window.requestAnimationFrame(() => (firstField || dialog).focus());
  return { overlay, dialog, body: bodyEl, footer: footEl, close };
}

export function confirmDialog({ title, body, confirmLabel = 'Confirm', danger = false }) {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (value) => {
      if (settled) return;
      settled = true;
      dialog.close();
      resolve(value);
    };
    const ok = h('button', { class: `btn ${danger ? 'danger' : 'primary'}`, type: 'button', onclick: () => finish(true) }, confirmLabel);
    const dialog = openDialog({
      title,
      body,
      footer: [h('button', { class: 'btn', type: 'button', onclick: () => finish(null) }, 'Cancel'), ok],
      onClose: () => { if (!settled) { settled = true; resolve(null); } },
    });
    window.requestAnimationFrame(() => ok.focus());
  });
}

export function field(label, control, hint) {
  return h('div', { class: 'field' }, h('label', {}, label), control, hint ? h('div', { class: 'hint' }, hint) : null);
}

export function textInput(props = {}) {
  return h('input', { type: 'text', autocomplete: 'off', spellcheck: 'false', ...props });
}

export function textArea(props = {}) {
  return h('textarea', { spellcheck: 'false', ...props });
}

export function select(options, value, props = {}) {
  const el = h('select', props);
  for (const option of options) {
    el.appendChild(h('option', { value: option.value, selected: String(option.value) === String(value ?? '') }, option.label));
  }
  if (value !== undefined && value !== null && options.some((option) => String(option.value) === String(value))) {
    el.value = String(value);
  }
  return el;
}

export function formError() {
  const el = h('div', { class: 'form-error', role: 'alert', hidden: true });
  el.show = (message) => { el.hidden = false; el.textContent = message; };
  el.hide = () => { el.hidden = true; el.textContent = ''; };
  return el;
}

export function formDialog({ submitLabel, danger = false, body, onSubmit, onDone, ...options }) {
  const id = `form-${Math.random().toString(36).slice(2, 9)}`;
  const error = formError();
  const submit = h('button', { class: `btn ${danger ? 'danger' : 'primary'}`, type: 'submit', form: id }, submitLabel);
  const form = h('form', { id, onsubmit: async (event) => {
    event.preventDefault();
    error.hide();
    submit.disabled = true;
    try {
      const result = await onSubmit();
      dialog.close();
      if (onDone) await onDone(result);
    } catch (err) {
      error.show(err?.message || String(err));
      submit.disabled = false;
    }
  } }, body, error);
  const dialog = openDialog({
    ...options,
    body: form,
    footer: [h('button', { class: 'btn', type: 'button', onclick: () => dialog.close() }, 'Cancel'), submit],
  });
  return { ...dialog, submit };
}
