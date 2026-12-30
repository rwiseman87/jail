/* Embedded terminals: xterm instances, the PTY bridge, tabs and the launch dialog. */

import { base64ToBytes, bytesToBase64, send, stream } from './api.js';
import {
  confirmDialog,
  field,
  formDialog,
  h,
  mount,
  select,
  timeAgo,
  toast,
} from './dom.js';
import { AGENT_OPTIONS, emptyState, isLive, termDot } from './views/common.js';
import { refresh, store } from './store.js';

const instances = new Map();

function cssVar(name, fallback) {
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return value || fallback;
}

function theme() {
  return {
    background: cssVar('--term-bg', '#171410'),
    foreground: cssVar('--term-text', '#ddd7cb'),
    cursor: cssVar('--accent', '#e7885b'),
    cursorAccent: cssVar('--term-bg', '#171410'),
    selectionBackground: 'rgba(231, 136, 91, 0.28)',
    black: '#15130f',
    red: '#ff8174',
    green: '#93c27c',
    yellow: '#e2b15c',
    blue: '#8bb5d6',
    magenta: '#c59bd8',
    cyan: '#88c9c0',
    white: '#d8d2c6',
    brightBlack: '#766f64',
    brightRed: '#ff9b90',
    brightGreen: '#a9d492',
    brightYellow: '#ecc57a',
    brightBlue: '#a3c8e4',
    brightMagenta: '#d5aee5',
    brightCyan: '#9bd9d0',
    brightWhite: '#f1ece2',
  };
}

function updateLink(inst) {
  const label = document.querySelector(`[data-term-connection="${inst.id}"]`);
  if (label) label.textContent = inst.exited ? 'process ended' : inst.connected ? 'connected' : 'reconnecting…';
  const size = document.querySelector('[data-term-size]');
  if (size) size.textContent = `${inst.term.cols}×${inst.term.rows}`;
}

function createInstance(info) {
  const host = h('div', { class: 'term-host', dataset: { terminal: info.id } });
  const term = new window.Terminal({
    cursorBlink: true,
    fontFamily: 'ui-monospace, "SF Mono", Menlo, Consolas, monospace',
    fontSize: 12,
    lineHeight: 1.25,
    letterSpacing: 0,
    scrollback: 6000,
    macOptionIsMeta: true,
    theme: theme(),
    convertEol: false,
    allowProposedApi: false,
  });
  const fit = new window.FitAddon.FitAddon();
  term.loadAddon(fit);
  term.open(host);
  const inst = {
    id: info.id,
    term,
    fit,
    host,
    offset: 0,
    connected: false,
    exited: false,
    stopped: false,
    controller: new AbortController(),
    lastSize: '',
    queue: [],
    queueTimer: null,
    fitTimer: null,
    sending: false,
  };

  const sendInput = async () => {
    if (inst.sending || !inst.queue.length) return;
    inst.sending = true;
    const chunk = inst.queue.join('');
    inst.queue = [];
    const bytes = new TextEncoder().encode(chunk);
    try {
      await send('POST', `/api/terminals/${inst.id}/input`, { data: bytesToBase64(bytes) });
    } catch (err) {
      if (!inst.stopped) toast(err.message, 'bad');
    } finally {
      inst.sending = false;
      if (inst.queue.length) window.setTimeout(sendInput, 0);
    }
  };
  term.onData((data) => {
    inst.queue.push(data);
    if (!inst.queueTimer) {
      inst.queueTimer = window.setTimeout(() => {
        inst.queueTimer = null;
        sendInput();
      }, 12);
    }
  });

  const pushResize = async () => {
    if (inst.stopped) return;
    const size = `${term.cols}x${term.rows}`;
    if (size === inst.lastSize) return;
    inst.lastSize = size;
    updateLink(inst);
    try {
      await send('POST', `/api/terminals/${inst.id}/resize`, { cols: term.cols, rows: term.rows });
    } catch { /* terminal may be gone */ }
  };
  term.onResize(() => pushResize());

  const observer = new ResizeObserver(() => {
    if (!host.isConnected || host.closest('.stash')) return;
    window.clearTimeout(inst.fitTimer);
    inst.fitTimer = window.setTimeout(() => {
      try {
        fit.fit();
      } catch { /* not laid out yet */ }
    }, 40);
  });
  observer.observe(host);
  inst.observer = observer;

  const outputPath = () => `/api/terminals/${inst.id}/output?offset=${inst.offset}`;
  stream(outputPath, (event, data, ) => {
    if (event === 'open') {
      inst.connected = true;
      updateLink(inst);
    } else if (event === 'output' && data) {
      if (data.data) term.write(base64ToBytes(data.data));
      inst.offset = data.offset;
    } else if (event === 'reset' && data) {
      term.reset();
      inst.offset = data.offset;
    } else if (event === 'exit' && data) {
      inst.exited = true;
      inst.connected = false;
      inst.controller.abort();
      updateLink(inst);
      refresh();
    } else if (event === 'fatal') {
      inst.stopped = true;
      inst.connected = false;
      term.write(`\r\n\x1b[31m${data?.message || 'terminal unavailable'}\x1b[0m\r\n`);
      updateLink(inst);
    } else if (event === 'error') {
      inst.connected = false;
      updateLink(inst);
    }
  }, { signal: inst.controller.signal });

  instances.set(info.id, inst);
  window.requestAnimationFrame(() => attach(inst));
  return inst;
}

function attach(inst) {
  if (!inst || inst.stopped) return;
  for (const other of instances.values()) {
    if (other !== inst && other.host.isConnected && !other.host.closest('.stash')) {
      document.getElementById('stash').appendChild(other.host);
    }
  }
  if (!inst.host.isConnected) {
    const stage = document.querySelector('.term-stage');
    if (stage) stage.appendChild(inst.host);
  }
  window.requestAnimationFrame(() => {
    try {
      inst.fit.fit();
      inst.term.focus();
      updateLink(inst);
    } catch { /* hidden */ }
  });
}

export function detachTerminals() {
  const stash = document.getElementById('stash');
  if (!stash) return;
  for (const inst of instances.values()) {
    if (inst.host.isConnected && !inst.host.closest('.stash')) stash.appendChild(inst.host);
  }
}

function disposeInstance(id) {
  const inst = instances.get(id);
  if (!inst) return;
  inst.stopped = true;
  inst.controller.abort();
  inst.observer?.disconnect();
  window.clearTimeout(inst.fitTimer);
  window.clearTimeout(inst.queueTimer);
  if (!inst.host.closest('.stash')) {
    const stash = document.getElementById('stash');
    if (stash) stash.appendChild(inst.host);
  }
  try { inst.term.dispose(); } catch { /* already disposed */ }
  inst.host.remove();
  instances.delete(id);
}

async function closeTerminal(id, title) {
  const ok = await confirmDialog({
    title: 'Close terminal?',
    body: h('p', { class: 'dialog-note' }, `${title || 'This terminal'} runs inside the sandbox. Closing the tab ends the process; its run record and captured log stay in history.`),
    confirmLabel: 'End terminal',
    danger: true,
  });
  if (!ok) return;
  try {
    await send('DELETE', `/api/terminals/${id}`);
  } catch (err) {
    toast(err.message, 'bad');
    return;
  }
  disposeInstance(id);
  await refresh();
  const remaining = store.data?.terminals || [];
  if (location.hash === `#/terminal/${id}`) {
    location.hash = remaining.length ? `#/terminal/${remaining[remaining.length - 1].id}` : '#/runs';
  }
}

export function renderTerminalView(ctx) {
  const terminals = [...(ctx.state.terminals || [])];
  const activeId = ctx.route.id;
  const active = terminals.find((item) => item.id === activeId);
  for (const info of terminals) {
    if (!instances.has(info.id)) createInstance(info);
  }

  if (!terminals.length) {
    detachTerminals();
    return h(
      'div',
      { class: 'terminal-shell' },
      h('div', { class: 'term-empty' }, emptyState('No terminals open', 'Open a terminal to run pi, Claude Code or a shell inside a project sandbox. The session stays connected while you move around the console.', h('button', { class: 'btn primary', type: 'button', onclick: () => openLaunchDialog(ctx.navigate) }, '+ New terminal'))),
    );
  }

  const tabs = terminals.map((info) => {
    return h(
      'div',
      { class: `term-tab${info.id === activeId ? ' active' : ''}` },
      h('a', { class: 'term-tab-link', href: `#/terminal/${info.id}`, title: info.workdir },
        h('span', { class: `dot ${termDot(info)}` }),
        h('span', {}, info.title),
      ),
      h('button', {
        class: 'close', type: 'button', 'aria-label': `Close ${info.title}`, title: 'Close terminal',
        onclick: (event) => { event.preventDefault(); event.stopPropagation(); closeTerminal(info.id, info.title); },
      }, '×'),
    );
  });

  const shell = h(
    'div',
    { class: 'terminal-shell' },
    h('div', { class: 'term-tabs', role: 'tablist', 'aria-label': 'Terminals' }, tabs, h('button', { class: 'term-plus', type: 'button', title: 'New terminal', 'aria-label': 'New terminal', onclick: () => openLaunchDialog(ctx.navigate) }, '+')),
  );

  if (!active) {
    detachTerminals();
    shell.appendChild(h('div', { class: 'term-empty' }, emptyState('Terminal not found', 'That tab is no longer open. Pick another terminal or start a new one.', h('button', { class: 'btn', type: 'button', onclick: () => ctx.navigate('/runs') }, 'Back to runs'))));
    return shell;
  }

  if (!instances.has(active.id)) createInstance(active);
  const inst = instances.get(active.id);
  const stage = h('div', { class: 'term-stage' }, inst.host);
  shell.appendChild(stage);
  shell.appendChild(h(
    'div',
    { class: 'term-status' },
    h('span', {}, h('b', {}, active.project), ` · ${active.target}`),
    h('a', { href: `#/runs/${active.run_id}`, class: 'mono' }, `run ${active.run_id}`),
    h('span', {}, `cwd ${active.workdir}`),
    h('span', { class: 'right' },
      h('span', { 'data-term-connection': active.id }, active.state === 'running' ? 'connected' : `process ${active.state}`),
      active.state !== 'running' && active.exit_code != null ? ` · exit ${active.exit_code}` : '',
      ' · PTY ', h('span', { 'data-term-size': 'true' }, `${active.cols}×${active.rows}`),
    ),
  ));
  window.requestAnimationFrame(() => attach(inst));
  return shell;
}

export function openLaunchDialog(navigate, presetProject = null, preset = {}) {
  const state = store.data;
  const projects = state?.projects || [];
  if (!projects.length) {
    toast('Create a project before opening a terminal.', 'bad');
    return;
  }
  const initialProject = presetProject && projects.some((item) => item.name === presetProject)
    ? presetProject
    : (state.config?.default_project || projects[0].name);
  const presetTarget = ['pi', 'claude', 'shell'].includes(preset.target) ? preset.target : 'pi';
  const projectSelect = select(projects.map((item) => ({ value: item.name, label: `${item.name}${item.is_default ? ' (default)' : ''}` })), initialProject);
  const targetSelect = select([...AGENT_OPTIONS, { value: 'shell', label: 'shell (bash)' }], presetTarget);
  const workdirSelect = h('select');
  const endpointSelect = h('select');
  const sessionSelect = h('select');
  const endpointField = field('Endpoint', endpointSelect);
  const sessionField = field('Session', sessionSelect, 'Start fresh, continue the most recent session, or resume any saved session for this agent in this project.');
  const workdirField = field('Start directory', workdirSelect, 'A configured mount of the project. Work dirs are read/write; reference dirs are read-only.');
  const hint = h('p', { class: 'dialog-note' });
  let currentProject = null;
  let currentTarget = targetSelect.value;
  let pendingSessionId = preset.sessionId || null;

  function projectInfo() {
    return projects.find((item) => item.name === projectSelect.value) || projects[0];
  }

  function sessionsFor(project, agent) {
    return (state.sessions?.[project.name]?.items || []).filter((item) => item.agent === agent);
  }

  function sessionOption(item) {
    const dir = (item.cwd || '').split('/').filter(Boolean).pop() || '—';
    const name = item.name ? `${item.name} · ` : '';
    return { value: `session:${item.id}`, label: `${name}${item.id.slice(0, 8)} · ${timeAgo(item.updated)} · ${dir}`, item };
  }

  function matchWorkdirToSession(project) {
    const value = sessionSelect.value;
    if (!value.startsWith('session:')) return;
    const id = value.slice(8);
    const item = sessionsFor(project, currentTarget).find((session) => session.id === id);
    if (!item?.cwd) return;
    const mount = project.mounts.find((entry) => entry.valid && entry.resolved && (item.cwd === entry.resolved || item.cwd.startsWith(`${entry.resolved.replace(/\/$/, '')}/`)));
    if (mount) workdirSelect.value = mount.resolved;
  }

  function refreshWorkdir() {
    const project = projectInfo();
    mount(workdirSelect);
    for (const mountItem of project.mounts.filter((item) => item.valid && item.resolved)) {
      workdirSelect.appendChild(h('option', { value: mountItem.resolved }, `${mountItem.mode === 'ro' ? 'ro' : 'rw'}  ${mountItem.resolved}`));
    }
    const valid = project.mounts.filter((item) => item.valid && item.resolved);
    workdirSelect.disabled = !valid.length;
    if (!valid.length) workdirSelect.appendChild(h('option', { value: '' }, 'No valid mounts'));
  }

  function refreshAgents() {
    const project = projectInfo();
    const agent = currentTarget === 'shell' ? null : currentTarget;
    const isAgent = agent !== null;
    endpointField.hidden = !isAgent;
    sessionField.hidden = !isAgent;
    if (!isAgent) return;
    const defaultEndpoint = project.agents[agent].endpoint;
    const available = (state.endpoints || []).filter((item) => item.agents.includes(agent));
    mount(
      endpointSelect,
      h('option', { value: '' }, `Project default (${defaultEndpoint})`),
      ...available.map((item) => h('option', { value: item.name }, `${item.name}${item.key && !item.key_set ? ' · key unset' : ''}`)),
      h('option', { value: 'account' }, 'account (own sign-in)'),
    );
    const sessions = sessionsFor(project, agent);
    const options = [{ value: 'new', label: 'New session' }];
    if (sessions.length) options.push({ value: 'continue', label: `Continue most recent (${sessions[0].id.slice(0, 8)})` });
    for (const item of sessions) options.push(sessionOption(item));
    mount(sessionSelect, ...options.map((option) => h('option', { value: option.value }, option.label)));
    sessionSelect.value = 'new';
    if (pendingSessionId) {
      const wanted = `session:${pendingSessionId}`;
      if (options.some((option) => option.value === wanted)) {
        sessionSelect.value = wanted;
        matchWorkdirToSession(project);
      }
      pendingSessionId = null;
    }
  }

  function syncForm() {
    const project = projectInfo();
    if (currentProject !== project.name) {
      currentProject = project.name;
      refreshWorkdir();
    }
    refreshAgents();
    const valid = project.mounts.filter((item) => item.valid && item.resolved);
    const inUse = (state.terminals || []).find((item) => item.project === project.name && isLive(item));
    if (!valid.length) {
      hint.textContent = `Project ${project.name} has no valid mounts. Add one in project settings before launching.`;
    } else if (inUse) {
      mount(hint, `Project ${project.name} is already in use by an open terminal. `, h('button', {
        class: 'link-btn', type: 'button',
        onclick: () => { dialog.close(); navigate(`/terminal/${inUse.id}`); },
      }, 'Focus terminal'));
    } else {
      hint.textContent = 'The terminal runs jail inside a real PTY. Closing the browser tab or navigating away keeps it alive; closing the terminal tab ends the process.';
    }
    submit.disabled = !valid.length || Boolean(inUse);
  }

  projectSelect.addEventListener('change', syncForm);
  targetSelect.addEventListener('change', () => { currentTarget = targetSelect.value; refreshAgents(); });
  sessionSelect.addEventListener('change', () => matchWorkdirToSession(projectInfo()));

  const dialog = formDialog({
    title: 'New terminal',
    eyebrow: 'Launch in the sandbox',
    submitLabel: 'Open terminal',
    body: [
      hint,
      h('div', { class: 'form-grid' },
        field('Project', projectSelect),
        field('Run', targetSelect),
        h('div', { class: 'full' }, workdirField),
        endpointField,
        sessionField,
      ),
    ],
    onSubmit: () => {
      const project = projectInfo();
      const payload = {
        project: project.name,
        target: targetSelect.value,
        workdir: workdirSelect.value || undefined,
      };
      const sessionValue = sessionSelect.value;
      if (targetSelect.value !== 'shell') {
        if (endpointSelect.value) payload.endpoint = endpointSelect.value;
        if (sessionValue === 'new') payload.session_mode = 'new';
        else if (sessionValue === 'continue') payload.session_mode = 'continue';
        else if (sessionValue.startsWith('session:')) payload.session_id = sessionValue.slice(8);
      }
      return send('POST', '/api/terminals', payload);
    },
    onDone: async (response) => {
      await refresh();
      navigate(`/terminal/${response.terminal.id}`);
    },
  });
  const { submit } = dialog;
  syncForm();
}
