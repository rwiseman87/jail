import { h, fmtDuration, fmtWhen, runSeconds, toast } from '../dom.js';

const AGENT_LABEL = { pi: 'pi', claude: 'Claude Code', shell: 'shell' };

export function agentLabel(agent) {
  return AGENT_LABEL[agent] || agent;
}

export const AGENT_OPTIONS = ['pi', 'claude'].map((agent) => ({ value: agent, label: agentLabel(agent) }));

export function agentChecks(agents = ['pi', 'claude']) {
  const boxes = ['pi', 'claude'].map((agent) => h('input', { type: 'checkbox', value: agent, checked: agents.includes(agent) }));
  const el = h('div', { class: 'check-row' }, boxes.map((box) => h('label', { class: 'check' }, box, ` ${agentLabel(box.value)}`)));
  el.selected = () => {
    const chosen = boxes.filter((box) => box.checked).map((box) => box.value);
    if (!chosen.length) throw new Error('Choose at least one agent.');
    return chosen;
  };
  return el;
}

export function isLive(terminal) {
  return ['starting', 'running'].includes(terminal.state);
}

export function termDot(terminal) {
  return isLive(terminal) ? 'run' : terminal.state === 'failed' ? 'bad' : 'ok';
}

export function runState(run) {
  if (!run.finished_at) {
    return { label: 'running', cls: 'run', dot: 'run' };
  }
  if (run.exit_code === 0) return { label: 'exit 0', cls: 'ok', dot: 'ok' };
  if (run.exit_code === 130) return { label: 'stopped', cls: 'warn', dot: 'warn' };
  return { label: `exit ${run.exit_code ?? '?'}`, cls: 'bad', dot: 'bad' };
}

export function shortId(id) {
  return String(id || '').split('-').pop() || String(id || '');
}

function runDuration(run) {
  const seconds = runSeconds(run);
  return fmtDuration(seconds);
}

export function projectRunLedger(runs, onOpen, limit = 100) {
  const list = runs.slice(0, limit);
  if (!list.length) {
    return h('div', { class: 'ledger' }, h('div', { class: 'ledger-empty' }, 'No runs recorded yet.'));
  }
  const head = h(
    'div',
    { class: 'ledger-head', role: 'row' },
    h('span', {}, 'Run'),
    h('span', {}, 'Project'),
    h('span', {}, 'Agent'),
    h('span', {}, 'Endpoint'),
    h('span', {}, 'Duration'),
    h('span', {}, 'Result'),
  );
  const rows = list.map((run) => {
    const status = runState(run);
    return h(
      'button',
      { class: 'ledger-row', type: 'button', role: 'row', onclick: () => onOpen && onOpen(run) },
      h('span', { class: 'cell mono', title: run.id }, h('span', {}, shortId(run.id)), h('span', { class: 'faint' }, ` · ${fmtWhen(run.started_at).slice(5)}`)),
      h('span', { class: 'cell proj', title: run.project }, run.project),
      h('span', { class: 'cell agent' }, h('span', { class: `dot ${status.dot}` }), agentLabel(run.agent)),
      h('span', { class: 'cell mono' }, run.endpoint || '—'),
      h('span', { class: 'cell mono' }, runDuration(run)),
      h('span', { class: `cell status ${status.cls}` }, status.label),
    );
  });
  return h('div', { class: 'ledger', role: 'table', 'aria-label': 'Recent runs' }, head, rows);
}

export function boundaryBand(project, state) {
  const rw = project.mounts.filter((m) => m.mode === 'rw');
  const ro = project.mounts.filter((m) => m.mode === 'ro');
  const paths = (list, emptyText) => {
    if (!list.length) return h('span', { class: 'faint small' }, emptyText);
    return list.map((mount) =>
      h(
        'span',
        { class: `b-path${mount.valid ? '' : ' bad'}`, title: mount.problem || mount.resolved || mount.path },
        h('i', { class: `access ${mount.mode}`, 'aria-hidden': 'true' }),
        h('span', { class: 'break' }, mount.path),
      ),
    );
  };

  const names = new Map();
  const add = (name, set, literal = false) => {
    const existing = names.get(name);
    if (existing) {
      existing.set = existing.set || set;
      existing.literal = existing.literal || literal;
    } else {
      names.set(name, { name, set, literal });
    }
  };
  for (const item of project.pass_env || []) add(item.name, item.set);
  for (const agentName of ['pi', 'claude']) {
    const agent = project.agents?.[agentName];
    for (const item of agent?.pass_env || []) add(item.name, item.set);
    const endpoint = (state.endpoints || []).find((item) => item.name === agent?.endpoint);
    if (endpoint?.key) add(endpoint.key, Boolean(endpoint.key_set));
  }
  for (const item of project.env || []) add(item.name, true, true);
  const envTags = [...names.values()].map((item) =>
    h(
      'span',
      {
        class: `tag${item.set ? '' : ' unset'}`,
        title: item.literal ? 'literal value in config; not shown' : item.set ? 'set on host' : 'not set on host',
      },
      h('span', { class: `dot ${item.set ? 'ok' : ''}` }),
      item.name,
    ),
  );

  return h(
    'section',
    { class: 'boundary', 'aria-label': 'Sandbox boundary' },
    h(
      'div',
      { class: 'boundary-head' },
      h('span', { class: 'boundary-title' }, 'Boundary'),
      h('span', { class: 'boundary-sub' }, 'what this sandbox can see'),
    ),
    h(
      'div',
      { class: 'boundary-grid' },
      h('div', { class: 'b-cell' }, h('span', { class: 'b-label' }, 'Work dirs · read/write'), paths(rw, 'No work dirs yet')),
      h('div', { class: 'b-cell' }, h('span', { class: 'b-label' }, 'Reference dirs · read-only'), paths(ro, 'No reference dirs')),
      h(
        'div',
        { class: 'b-cell' },
        h('span', { class: 'b-label' }, 'Forwarded names · values stay on host'),
        envTags.length ? h('div', { class: 'b-env' }, envTags) : h('span', { class: 'faint small' }, 'No variables referenced'),
      ),
      h(
        'div',
        { class: 'b-cell' },
        h('span', { class: 'b-label' }, 'Limits'),
        h('span', { class: 'b-value' }, `${project.resources.memory} · ${project.resources.cpus} cpu`, h('small', {}, `${project.resources.pids} pids · network ${state.config.network_mode}`)),
      ),
    ),
    h(
      'div',
      { class: 'boundary-foot' },
      h('span', {}, 'Everything else on this Mac is ', h('b', {}, 'not mounted'), '.'),
      h('span', {}, 'denylist checked on every launch'),
    ),
  );
}

export function emptyState(title, body, action) {
  return h('div', { class: 'empty' }, h('h3', { class: 'h3' }, title), h('p', {}, body), action || null);
}

/* The success toast, plus one per warning the action returned (the CLI prints the same text). */
export function announce(message, result) {
  toast(message, 'ok');
  for (const warning of result?.warnings || []) toast(warning, 'info', 9000);
}

export function errorFrom(err) {
  return err && err.message ? err.message : String(err);
}
