/* Console shell: routing, chrome, command palette and view mounting. */

import { h, mount, openDialog, toast } from './dom.js';
import { act, refresh, startEvents, store, subscribe } from './store.js';
import { detachTerminals, openLaunchDialog, renderTerminalView } from './terminals.js';
import { renderEndpoints } from './views/endpoints.js';
import { renderMcp } from './views/mcp.js';
import { renderProject, renderProjects } from './views/projects.js';
import { renderRunDetail, renderRuns } from './views/runs.js';
import { renderSetup } from './views/setup.js';
import { agentLabel, errorFrom, shortId, termDot } from './views/common.js';

const viewEl = document.getElementById('view');
const state = () => store.data || {};
let currentHash = '';
const scrollPositions = new Map();

function parseRoute() {
  const raw = location.hash.replace(/^#\/?/, '');
  const parts = raw.split('/').filter(Boolean).map((part) => { try { return decodeURIComponent(part); } catch { return part; } });
  if (!parts.length) return { name: 'runs' };
  const [head, second, third] = parts;
  if (head === 'runs') return second ? { name: 'run', id: second } : { name: 'runs' };
  if (head === 'projects') return second ? { name: 'project', project: second, tab: third || 'overview' } : { name: 'projects' };
  if (head === 'endpoints') return { name: 'endpoints' };
  if (head === 'mcp') return { name: 'mcp', project: second || '' };
  if (head === 'setup') return { name: 'setup' };
  if (head === 'terminal') return second ? { name: 'terminal', id: second } : { name: 'terminal', id: '' };
  return { name: 'runs' };
}

function navigate(path) {
  const target = path.startsWith('#') ? path : `#${path.startsWith('/') ? path : `/${path}`}`;
  if (location.hash === target) render();
  else location.hash = target;
}

function updateChrome(route, data) {
  const navKey = { runs: 'runs', run: 'runs', projects: 'projects', project: 'projects', endpoints: 'endpoints', mcp: 'mcp', setup: 'setup' }[route.name] || '';
  document.querySelectorAll('.nav-item').forEach((el) => {
    const active = el.dataset.nav === navKey;
    el.classList.toggle('active', active);
    if (active) el.setAttribute('aria-current', 'page'); else el.removeAttribute('aria-current');
  });

  const counts = {
    'count-runs': (data.runs || []).length || '',
    'count-projects': (data.projects || []).length || '',
    'count-endpoints': (data.endpoints || []).length || '',
    'count-mcp': (data.mcp?.shared || []).length || '',
    'count-setup': data.image && !data.image.ok ? '!' : '',
  };
  for (const [id, value] of Object.entries(counts)) {
    const el = document.getElementById(id);
    if (el) el.textContent = String(value);
  }
  const setupCount = document.getElementById('count-setup');
  if (setupCount && data.image && !data.image.ok) setupCount.style.color = 'var(--warn)';

  const terminals = data.terminals || [];
  const termCount = document.getElementById('count-terminals');
  if (termCount) termCount.textContent = String(terminals.length);
  const railTerms = document.getElementById('rail-terminals');
  if (railTerms) {
    mount(railTerms, terminals.length
      ? terminals.map((terminal) => {
          return h('a', { class: `term-link${route.name === 'terminal' && route.id === terminal.id ? ' active' : ''}`, href: `#/terminal/${terminal.id}`, title: terminal.title },
            h('span', { class: `dot ${termDot(terminal)}` }),
            h('span', { class: 'label' }, terminal.title),
          );
        })
      : h('div', { class: 'rail-empty' }, 'None open'));
  }
  const host = document.getElementById('rail-host');
  if (host) host.textContent = location.host || '127.0.0.1';
  const image = document.getElementById('rail-image');
  if (image) image.textContent = `image ${data.config?.image || '—'}`;

  const btn = document.getElementById('new-terminal-btn');
  const blocked = Boolean(data.image && !data.image.ok);
  btn.disabled = blocked || Boolean(data.error);
  btn.title = blocked ? 'Build the image in Setup before launching' : data.error ? 'Fix the config first' : '';
}

function crumbFor(route, data) {
  const link = (label, href) => h('a', { href, style: { color: 'var(--faint)', textDecoration: 'none' } }, label);
  const sep = () => h('span', { class: 'sep' }, '/');
  switch (route.name) {
    case 'runs': return [link('jail', '#/runs'), sep(), h('b', {}, 'runs')];
    case 'run': return [link('jail', '#/runs'), sep(), link('runs', '#/runs'), sep(), h('b', {}, route.id)];
    case 'projects': return [link('jail', '#/runs'), sep(), h('b', {}, 'projects')];
    case 'project': return [link('jail', '#/runs'), sep(), link('projects', '#/projects'), sep(), h('b', {}, route.project)];
    case 'endpoints': return [link('jail', '#/runs'), sep(), h('b', {}, 'endpoints')];
    case 'mcp': return [link('jail', '#/runs'), sep(), h('b', {}, 'mcp'), route.project ? [sep(), h('b', {}, route.project)] : null];
    case 'setup': return [link('jail', '#/runs'), sep(), h('b', {}, 'setup')];
    case 'terminal': {
      const terminal = (data.terminals || []).find((item) => item.id === route.id);
      return [link('jail', '#/runs'), sep(), link('terminals', '#/runs'), sep(), h('b', {}, terminal ? terminal.title : 'terminal')];
    }
    default: return [h('b', {}, 'jail')];
  }
}

function banners(data) {
  const items = [];
  if (data.error) {
    items.push(h('div', { class: 'banner bad' }, h('strong', {}, 'Config error'), h('span', {}, data.error)));
  }
  if (data._connectionError) {
    items.push(h('div', { class: 'banner bad' }, h('strong', {}, 'Console disconnected'), h('span', {}, data._connectionError), h('a', { href: '#/setup' }, 'retry')));
  }
  if (!data.error && data.image && !data.image.ok) {
    items.push(h('div', { class: 'banner' }, h('strong', {}, 'Image needs a build'), h('span', {}, data.image.problems.join('; ')), h('a', { href: '#/setup' }, 'Open Setup →')));
  }
  return items;
}

function render() {
  const route = parseRoute();
  const data = state();
  if (location.hash === '' || location.hash === '#') history.replaceState(null, '', '#/runs');
  const hashKey = location.hash;
  const sameRoute = currentHash === hashKey;
  if (!store.data) {
    viewEl.className = 'view';
    mount(viewEl, h('p', { class: 'faint mono small' }, 'Loading jail state…'));
    return;
  }
  updateChrome(route, data);
  mount(document.getElementById('banners'), banners(data));
  mount(document.getElementById('crumb'), crumbFor(route, data));

  if (!sameRoute) detachTerminals();
  const previousHash = currentHash;
  const previousScroll = scrollPositions.get(currentHash) || 0;

  if (data.error) {
    viewEl.className = 'view';
    mount(viewEl,
      h('div', { class: 'page-head' }, h('div', {}, h('p', { class: 'eyebrow' }, 'Config error'), h('h1', { class: 'h1' }, 'The config could not be loaded'), h('p', { class: 'sub' }, data.error))),
      data.config_missing
        ? h('div', { class: 'panel' },
            h('p', { class: 'note' }, 'There is no config yet. Create the starter config (the same as `jail init`): an endpoint for Unsloth Studio and a default project.'),
            h('p', { class: 'note mono break' }, data.config?.path || ''),
            h('div', { class: 'form-actions' }, h('button', { class: 'btn primary', type: 'button', onclick: async () => {
              try { const result = await act('config/init', {}); toast(`Wrote ${result.path}`, 'ok'); }
              catch (err) { toast(errorFrom(err), 'bad'); }
            } }, 'Create starter config')))
        : h('div', { class: 'panel' }, h('p', { class: 'note' }, 'Fix the file with `jail config edit` or by hand. This console reloads when the file changes.'), h('p', { class: 'note mono break' }, data.config?.path || '~/.config/jail/config.toml')),
    );
    return;
  }

  const ctx = {
    state: data,
    route,
    navigate,
    rerender: () => render(),
  };

  let node;
  let terminalView = false;
  if (route.name === 'terminal') { node = renderTerminalView(ctx); terminalView = true; }
  else if (route.name === 'runs') node = renderRuns(ctx);
  else if (route.name === 'run') node = renderRunDetail(ctx);
  else if (route.name === 'projects') node = renderProjects(ctx);
  else if (route.name === 'project') node = renderProject(ctx);
  else if (route.name === 'endpoints') node = renderEndpoints(ctx);
  else if (route.name === 'mcp') node = renderMcp(ctx);
  else if (route.name === 'setup') node = renderSetup(ctx);
  else node = renderRuns(ctx);

  viewEl.className = terminalView ? 'view terminal-view' : 'view';
  const focusId = document.activeElement?.id && viewEl.contains(document.activeElement) ? document.activeElement.id : null;
  mount(viewEl, node);
  if (sameRoute && !terminalView && focusId) {
    const again = document.getElementById(focusId);
    if (again) again.focus();
  }

  if (sameRoute && terminalView) {
    // keep terminal scroll/position untouched
  } else if (sameRoute && previousHash) {
    viewEl.scrollTop = previousScroll;
  } else {
    viewEl.scrollTop = 0;
  }
  currentHash = hashKey;
}

function paletteItems(data) {
  const items = [
    { kind: 'Screen', label: 'Runs', go: () => navigate('/runs') },
    { kind: 'Screen', label: 'Projects', go: () => navigate('/projects') },
    { kind: 'Screen', label: 'Endpoints', go: () => navigate('/endpoints') },
    { kind: 'Screen', label: 'MCP', go: () => navigate('/mcp') },
    { kind: 'Screen', label: 'Setup', go: () => navigate('/setup') },
    { kind: 'Action', label: 'New terminal', go: () => openLaunchDialog(navigate) },
  ];
  for (const terminal of data.terminals || []) items.push({ kind: 'Terminal', label: `${terminal.project} · ${terminal.target}`, go: () => navigate(`/terminal/${terminal.id}`) });
  for (const project of data.projects || []) {
    items.push({ kind: 'Project', label: project.name, go: () => navigate(`/projects/${project.name}`) });
    items.push({ kind: 'Project', label: `${project.name} · sessions`, go: () => navigate(`/projects/${project.name}/sessions`) });
    items.push({ kind: 'Project', label: `${project.name} · context`, go: () => navigate(`/projects/${project.name}/context`) });
    items.push({ kind: 'Project', label: `${project.name} · settings`, go: () => navigate(`/projects/${project.name}/settings`) });
  }
  for (const run of (data.runs || []).slice(0, 12)) {
    items.push({ kind: 'Run', label: `${run.project} · ${agentLabel(run.agent)} · ${shortId(run.id)}`, go: () => navigate(`/runs/${run.id}`) });
  }
  for (const endpoint of data.endpoints || []) items.push({ kind: 'Endpoint', label: endpoint.name, go: () => navigate('/endpoints') });
  return items;
}

function openPalette() {
  const data = state();
  if (!data.config) return;
  const all = paletteItems(data);
  const input = h('input', { type: 'text', placeholder: 'Jump to a screen, project, terminal or run…', autocomplete: 'off', spellcheck: 'false', 'aria-label': 'Jump to' });
  const list = h('div', { class: 'palette-list', role: 'listbox' });
  let filtered = all.slice(0, 12);
  let index = 0;
  const draw = () => {
    mount(list, filtered.length
      ? filtered.map((item, i) => h('button', {
          class: 'palette-item', type: 'button', role: 'option', 'aria-selected': i === index ? 'true' : 'false',
          style: i === index ? { background: 'var(--surface-2)', color: 'var(--text)' } : null,
          onmouseenter: () => { index = i; draw(); },
          onclick: () => { dialog.close(); item.go(); },
        }, h('span', {}, item.label), h('span', { class: 'kind' }, item.kind)))
      : h('div', { class: 'palette-empty' }, 'No matches.'));
    const chosen = list.children[index];
    if (chosen && typeof chosen.scrollIntoView === 'function') chosen.scrollIntoView({ block: 'nearest' });
  };
  input.addEventListener('input', () => {
    const query = input.value.trim().toLowerCase();
    filtered = all.filter((item) => `${item.kind} ${item.label}`.toLowerCase().includes(query)).slice(0, 20);
    index = 0;
    draw();
  });
  input.addEventListener('keydown', (event) => {
    if (event.key === 'ArrowDown') { event.preventDefault(); index = Math.min(filtered.length - 1, index + 1); draw(); }
    else if (event.key === 'ArrowUp') { event.preventDefault(); index = Math.max(0, index - 1); draw(); }
    else if (event.key === 'Enter') { event.preventDefault(); const item = filtered[index]; if (item) { dialog.close(); item.go(); } }
  });
  const dialog = openDialog({ title: 'Jump', eyebrow: 'Command palette', body: [input, list], className: 'palette' });
  draw();
}

function init() {
  const btn = document.getElementById('new-terminal-btn');
  btn.addEventListener('click', () => openLaunchDialog(navigate));
  document.getElementById('palette-btn').addEventListener('click', openPalette);
  window.addEventListener('keydown', (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
      event.preventDefault();
      openPalette();
    }
  });
  viewEl.addEventListener('scroll', () => { if (currentHash) scrollPositions.set(currentHash, viewEl.scrollTop); }, { passive: true });
  window.addEventListener('hashchange', () => render());
  subscribe(() => render());
  refresh().then(() => {
    currentHash = location.hash;
    render();
  });
  startEvents();
}

init();
