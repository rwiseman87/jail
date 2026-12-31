import { getJson } from '../api.js';
import { act } from '../store.js';
import {
  confirmDialog,
  field,
  fmtBytes,
  formDialog,
  formError,
  h,
  mount,
  select,
  textArea,
  textInput,
  timeAgo,
  toast,
} from '../dom.js';
import { openLaunchDialog } from '../terminals.js';
import {
  AGENT_OPTIONS,
  agentLabel,
  announce,
  boundaryBand,
  emptyState,
  errorFrom,
  projectRunLedger,
} from './common.js';

const TABS = ['overview', 'sessions', 'context', 'settings'];
const TAB_LABELS = { overview: 'Overview', sessions: 'Sessions', context: 'Context', settings: 'Settings' };

function openCreateProjectDialog(ctx) {
  const state = ctx.state;
  const name = textInput({ placeholder: 'payments-api', required: true });
  const copy = select([
    { value: '', label: 'Start fresh: each agent uses its own sign-in' },
    ...(state.projects || []).map((item) => ({ value: item.name, label: `Copy endpoints and pass_env from ${item.name}` })),
  ], '');
  formDialog({
    title: 'New project',
    eyebrow: 'Project',
    submitLabel: 'Create project',
    body: [
      h('p', { class: 'dialog-note' }, 'A project is a sandbox setup: mounts, forwarded variable names, endpoints, and its own sessions and sign-ins. Shared MCP servers and skills apply to every project.'),
      h('div', { class: 'form-grid' },
        h('div', { class: 'full' }, field('Name', name, 'Lowercase letters, digits, dashes and underscores; up to 40 characters.')),
        h('div', { class: 'full' }, field('Settings', copy)),
      ),
    ],
    onSubmit: () => act('project/create', { name: name.value.trim(), copy_from: copy.value || null }),
    onDone: (result) => {
      announce(`Created project ${result.project}`, result);
      ctx.navigate(`/projects/${result.project}`);
    },
  });
}

export function renderProjects(ctx) {
  const state = ctx.state;
  const projects = state.projects || [];
  return [
    h('div', { class: 'page-head' },
      h('div', {},
        h('p', { class: 'eyebrow' }, 'Sandbox setups'),
        h('h1', { class: 'h1' }, 'Projects'),
        h('p', { class: 'sub' }, 'Each project is its own boundary, state, endpoints and sessions. Shared MCP servers and skills apply everywhere.'),
      ),
      h('button', { class: 'btn primary', type: 'button', onclick: () => openCreateProjectDialog(ctx) }, '+ New project'),
    ),
    projects.length
      ? h('div', { class: 'project-list' }, projects.map((project) => {
          const active = project.active_terminals || [];
          return h('a', { class: 'project-row', href: `#/projects/${project.name}` },
            h('div', {},
              h('div', { class: 'project-row-name' }, project.name, project.is_default ? h('span', { class: 'badge' }, 'default') : null, active.length ? h('span', { class: 'badge live' }, h('span', { class: 'dot run' }), 'in use') : null),
              h('div', { class: 'project-row-meta' }, `${project.mounts.length} mount${project.mounts.length === 1 ? '' : 's'} · ${project.resources.memory} · ${project.resources.cpus} cpu`),
            ),
            h('div', { class: 'project-row-routes' },
              h('span', {}, h('b', {}, 'pi '), project.agents.pi.endpoint),
              h('span', {}, h('b', {}, 'claude '), project.agents.claude.endpoint),
              h('span', {}, h('b', {}, 'sessions '), String((state.sessions?.[project.name]?.total) || 0)),
            ),
            h('div', { class: 'project-row-side' }, active.length ? h('span', { class: 'status run' }, h('span', { class: 'dot run' }), 'running') : h('span', { class: 'faint mono small' }, 'open →')),
          );
        }))
      : emptyState('No projects yet', 'Create a project, add at least one work dir, then open a terminal.', h('button', { class: 'btn primary', type: 'button', onclick: () => openCreateProjectDialog(ctx) }, '+ New project')),
  ];
}

export function renderProject(ctx) {
  const state = ctx.state;
  const project = (state.projects || []).find((item) => item.name === ctx.route.project);
  if (!project) {
    return [
      h('a', { class: 'back-link', href: '#/projects' }, '← Projects'),
      emptyState('Project not found', 'It may have been removed in the config.', h('button', { class: 'btn', type: 'button', onclick: () => ctx.navigate('/projects') }, 'Back to projects')),
    ];
  }
  const tab = TABS.includes(ctx.route.tab) ? ctx.route.tab : 'overview';
  const active = project.active_terminals || [];
  const session = state.sessions?.[project.name] || { items: [], total: 0 };
  const tabs = h('nav', { class: 'tabs', role: 'tablist', 'aria-label': 'Project sections' },
    TABS.map((key) => h('a', { class: `tab${key === tab ? ' active' : ''}`, href: `#/projects/${project.name}/${key}`, role: 'tab', 'aria-selected': key === tab ? 'true' : 'false' },
      TAB_LABELS[key],
      key === 'sessions' ? h('span', { class: 'tab-count' }, String(session.total || 0)) : null,
    )),
  );
  let body;
  if (tab === 'sessions') body = sessionsTab(ctx, project, session);
  else if (tab === 'context') body = contextTab(ctx, project);
  else if (tab === 'settings') body = settingsTab(ctx, project);
  else body = overviewTab(ctx, project);

  return [
    h('a', { class: 'back-link', href: '#/projects' }, '← Projects'),
    h('div', { class: 'project-top' },
      h('div', {},
        h('p', { class: 'eyebrow' }, 'Project'),
        h('div', { class: 'project-name' },
          h('h1', { class: 'h1' }, project.name),
          project.is_default ? h('span', { class: 'badge' }, 'default') : null,
          active.length ? h('span', { class: 'badge live' }, h('span', { class: 'dot run' }), 'in use') : null,
        ),
      ),
      h('div', { class: 'page-actions' },
        h('button', { class: 'btn primary', type: 'button', disabled: Boolean(state.image && !state.image.ok), title: state.image && !state.image.ok ? 'Build the image in Setup before launching' : '', onclick: () => openLaunchDialog(ctx.navigate, project.name) }, 'Open terminal'),
      ),
    ),
    boundaryBand(project, state),
    tabs,
    body,
  ];
}

function endpointInfo(state, name) {
  if (name === 'account') return { name, url: 'own sign-in · no endpoint key forwarded', missing: false };
  const endpoint = (state.endpoints || []).find((item) => item.name === name);
  if (!endpoint) return { name, url: 'missing endpoint', missing: true };
  return { name, url: endpoint.url, missing: Boolean(endpoint.key && !endpoint.key_set), model: endpoint.model, contextWindow: endpoint.context_window };
}

function overviewTab(ctx, project) {
  const state = ctx.state;
  const projectRuns = (state.runs || []).filter((run) => run.project === project.name);
  const mcpCount = (state.mcp?.projects?.[project.name] || []).length;
  const context = state.context?.projects?.[project.name] || { notes: [] };
  const route = (agent) => {
    const info = endpointInfo(state, project.agents[agent].endpoint);
    return h('div', { class: 'route' },
      h('div', { class: 'route-agent' }, h('span', {}, agentLabel(agent)), h('span', {}, `${info.name} →`)),
      h('p', { class: 'route-note' }, `${info.url}${info.model ? ` · ${info.model}` : ''}${info.contextWindow ? ` · ${info.contextWindow} tokens` : ''}${info.missing ? ' · key not set' : ''}`),
    );
  };
  return [
    h('div', { class: 'panel-grid' },
      h('div', { class: 'panel' },
        h('p', { class: 'panel-label' }, 'Routing'),
        route('pi'),
        route('claude'),
      ),
      h('div', { class: 'panel' },
        h('p', { class: 'panel-label' }, 'At a glance'),
        h('div', { class: 'stat-row' },
          h('div', { class: 'stat' }, h('b', {}, String(project.mounts.length)), h('span', {}, 'mounts')),
          h('div', { class: 'stat' }, h('b', {}, String(state.sessions?.[project.name]?.total || 0)), h('span', {}, 'sessions')),
          h('div', { class: 'stat' }, h('b', {}, String(mcpCount)), h('span', {}, 'MCP servers')),
          h('div', { class: 'stat' }, h('b', {}, String(context.notes?.length || 0)), h('span', {}, 'notes')),
        ),
        h('p', { class: 'note mt-14' },
          h('strong', {}, 'Context'), ' · ', context.brief ? 'project brief present' : 'no project brief yet',
          ' · ', h('a', { href: `#/projects/${project.name}/context` }, 'edit context'),
        ),
      ),
    ),
    h('div', { class: 'section' },
      h('div', { class: 'section-head' },
        h('span', { class: 'section-title' }, 'Recent runs'),
        h('a', { href: '#/runs', class: 'faint small mono' }, 'All runs →'),
      ),
      projectRuns.length
        ? projectRunLedger(projectRuns, (run) => ctx.navigate(`/runs/${run.id}`), 6)
        : h('div', { class: 'ledger' }, h('div', { class: 'ledger-empty' }, 'This project has no recorded runs yet.')),
    ),
  ];
}

function sessionsTab(ctx, project, session) {
  const state = ctx.state;
  const name = project.name;
  const query = textInput({ type: 'search', placeholder: 'Search transcripts…', 'aria-label': 'Search session transcripts' });
  const agent = select([{ value: '', label: 'Both agents' }, ...AGENT_OPTIONS], '');
  const results = h('div', { class: 'search-results' });
  const searchError = h('p', { class: 'form-error', hidden: true });

  const runSearch = async (event) => {
    event.preventDefault();
    searchError.hidden = true;
    mount(results);
    const text = query.value.trim();
    if (!text) return;
    try {
      const params = new URLSearchParams({ project: name, q: text, limit: '5' });
      if (agent.value) params.set('agent', agent.value);
      const data = await getJson(`/api/sessions/search?${params}`);
      if (!data.results.length) {
        results.appendChild(h('p', { class: 'faint small mono' }, `No matches for “${text}”.`));
        return;
      }
      results.appendChild(h('div', { class: 'section-title' }, `Matches for “${text}”`));
      for (const item of data.results) {
        results.appendChild(h('div', { class: 'search-result' },
          h('div', { class: 'search-result-head' },
            h('span', {}, `${agentLabel(item.agent)} · ${item.id.slice(0, 12)}`),
            h('span', { class: 'faint break' }, item.cwd || ''),
          ),
          item.matches.map((match) => h('div', { class: 'match' }, h('span', {}, String(match.line)), h('span', {}, match.text))),
        ));
      }
    } catch (err) {
      searchError.hidden = false;
      searchError.textContent = errorFrom(err);
    }
  };

  const list = session.items || [];
  const rows = list.map((item) => h('div', { class: 'session-row' },
    h('div', { class: 'session-id' },
      h('span', { class: `dot ${item.agent === 'claude' ? 'warn' : 'ok'}` }),
      h('span', {}, `${item.agent}:${item.id.slice(0, 12)}`),
      item.name ? h('span', { class: 'name' }, `[${item.name}]`) : null,
    ),
    h('div', { class: 'session-cwd break' }, item.cwd || '—'),
    h('div', { class: 'session-meta' }, `${timeAgo(item.updated)} · ${fmtBytes(item.size)}`),
    h('div', { class: 'session-actions' },
      h('button', { class: 'btn small primary', type: 'button', title: 'Open a terminal resuming this session', onclick: () => openLaunchDialog(ctx.navigate, project.name, { target: item.agent, sessionId: item.id }) }, 'Resume'),
      h('button', { class: 'btn small', type: 'button', onclick: () => openSessionNameDialog(ctx, project, item) }, item.name ? 'Rename' : 'Name'),
      item.name ? h('button', { class: 'btn small', type: 'button', onclick: async () => {
        try { await act('session/unname', { project: name, name: item.name }); toast(`Removed name ${item.name}`, 'ok'); }
        catch (err) { toast(errorFrom(err), 'bad'); }
      } }, 'Unname') : null,
      h('button', { class: 'btn small', type: 'button', onclick: () => openSessionForkDialog(ctx, project, item) }, 'Fork'),
    ),
  ));

  return [
    h('div', { class: 'section' },
      h('div', { class: 'heading-row' },
        h('div', {},
          h('p', { class: 'eyebrow' }, 'Saved by the agents in this project'),
          h('h2', { class: 'h2' }, 'Sessions'),
        ),
        h('button', { class: 'btn', type: 'button', onclick: () => openSessionPruneDialog(ctx, project) }, 'Prune old…'),
      ),
      h('form', { class: 'inline-form', onsubmit: runSearch },
        h('div', { class: 'field', style: { flex: '2 1 260px' } }, h('label', {}, 'Search transcripts'), query),
        field('Agent', agent),
        h('button', { class: 'btn', type: 'submit' }, 'Search'),
      ),
      searchError,
      results,
    ),
    h('div', { class: 'section' },
      h('div', { class: 'section-head' },
        h('span', { class: 'section-title' }, `${session.total || 0} session${session.total === 1 ? '' : 's'}${session.total > list.length ? ` · showing ${list.length}` : ''}`),
        h('span', { class: 'faint small mono' }, 'transcripts are never rendered here'),
      ),
      rows.length ? h('div', { class: 'session-list' }, rows) : h('div', { class: 'ledger' }, h('div', { class: 'ledger-empty' }, 'No saved sessions in this project yet.')),
    ),
  ];
}

function openSessionNameDialog(ctx, project, session) {
  const input = textInput({ value: session.name || '', placeholder: 'auth-fix', required: true });
  formDialog({
    title: session.name ? 'Rename session' : 'Name session',
    eyebrow: `${session.agent}:${session.id.slice(0, 12)}`,
    submitLabel: session.name ? 'Rename' : 'Name session',
    body: [
      h('p', { class: 'dialog-note' }, 'The name stays in this project and can be used with `jail pi --session NAME` or `jail claude --session NAME`.'),
      field('Name', input, 'Letters, digits, dots, dashes and underscores; up to 64 characters.'),
    ],
    onSubmit: () => act('session/name', { project: project.name, name: input.value.trim(), ref: session.id, agent: session.agent, replace: Boolean(session.name) }),
    onDone: () => toast(`Named session ${input.value.trim()}`, 'ok'),
  });
}

function openSessionForkDialog(ctx, project, session) {
  const input = textInput({ placeholder: 'optional name for the fork' });
  formDialog({
    title: 'Fork session',
    eyebrow: `${session.agent}:${session.id.slice(0, 12)}`,
    submitLabel: 'Fork session',
    body: [
      h('p', { class: 'dialog-note' }, 'A fork is a separate copy with a new id. The original session is not changed.'),
      field('Name for the fork', input, 'Optional. Leave blank to keep the fork unnamed.'),
    ],
    onSubmit: () => act('session/fork', { project: project.name, ref: session.id, agent: session.agent, name: input.value.trim() || null }),
    onDone: (result) => toast(`Forked to ${result.session.slice(0, 12)}${result.name ? ` as ${result.name}` : ''}`, 'ok'),
  });
}

function openSessionPruneDialog(ctx, project) {
  const days = textInput({ type: 'number', value: '30', min: '0.001', step: '1', required: true });
  const agent = select([{ value: '', label: 'Both agents' }, ...AGENT_OPTIONS], '');
  formDialog({
    title: 'Prune sessions',
    eyebrow: project.name,
    submitLabel: 'Prune sessions',
    danger: true,
    body: [
      h('p', { class: 'dialog-note' }, 'Deletes sessions last modified more than this many days ago, and any names pointing at them. This cannot be undone.'),
      h('div', { class: 'form-grid' }, field('Older than (days)', days), field('Agent', agent)),
    ],
    onSubmit: () => act('session/prune', { project: project.name, days: Number(days.value), agent: agent.value || null }),
    onDone: (result) => toast(result.deleted ? `Deleted ${result.deleted} session${result.deleted === 1 ? '' : 's'}.` : 'No matching sessions.', 'ok'),
  });
}

function briefEditor(scope, project, text) {
  const isGlobal = scope === 'global';
  const brief = textArea({ class: 'tall', value: text || '', placeholder: isGlobal ? 'Instructions for every project: how you work, conventions and preferences.' : "Describe the project's goal, current state, conventions and constraints." });
  const error = formError();
  const save = h('button', { class: isGlobal ? 'btn' : 'btn primary', type: 'button', onclick: async () => {
    error.hide();
    try { await act('context/brief', { scope, project: project?.name, text: brief.value }); toast(isGlobal ? 'Global brief saved' : 'Project brief saved', 'ok'); }
    catch (err) { error.show(errorFrom(err)); }
  } }, isGlobal ? 'Save global brief' : 'Save brief');
  return [brief, h('div', { class: 'form-actions' }, save), error];
}

function noteAdder(scope, project) {
  const isGlobal = scope === 'global';
  const text = textArea({ placeholder: isGlobal ? 'Add a note to every project.' : 'Add a note both agents will see in the context bundle.' });
  const error = formError();
  const add = h('button', { class: 'btn', type: 'button', onclick: async () => {
    error.hide();
    if (!text.value.trim()) { error.show('Note text is empty.'); return; }
    try { await act('context/note/add', { scope, project: project?.name, text: text.value }); text.value = ''; toast(isGlobal ? 'Global note added' : 'Note added', 'ok'); }
    catch (err) { error.show(errorFrom(err)); }
  } }, isGlobal ? 'Add global note' : 'Add note');
  return [
    h('div', { class: 'field mt-12' }, h('label', {}, isGlobal ? 'Add a global note' : 'Add a note'), text),
    h('div', { class: 'form-actions' }, add),
    error,
  ];
}

function contextTab(ctx, project) {
  const state = ctx.state;
  const projectContext = state.context?.projects?.[project.name] || { brief: null, notes: [], bundle: '' };
  const globalContext = state.context?.global || { brief: null, notes: [] };
  const noteCards = (notes) => notes.length
    ? h('div', { class: 'note-list' }, notes.map((note) => h('div', { class: 'note-card' }, h('div', { class: 'note-stamp' }, note.id), h('p', { class: 'note-text' }, note.text))))
    : h('p', { class: 'faint small' }, 'No notes yet.');

  return [
    h('p', { class: 'note mb-14' }, 'Both briefs and the recent notes below are rendered into the bundle agents read at ~/.jail/context.md. Claude Code records a session’s system prompt at the start, so an active session keeps the context it started with; start a new session to pick up edits.'),
    h('div', { class: 'context-grid' },
      h('div', {},
        h('div', { class: 'panel' },
          h('p', { class: 'panel-label' }, 'Project brief'),
          briefEditor('project', project, projectContext.brief),
        ),
        h('div', { class: 'panel mt-14' },
          h('p', { class: 'panel-label' }, 'Project notes · newest first'),
          noteCards(projectContext.notes || []),
          noteAdder('project', project),
        ),
      ),
      h('div', { class: 'panel' },
        h('p', { class: 'panel-label' }, 'Bundle · exactly what the agent receives'),
        h('pre', { class: 'code-block', style: { maxHeight: '560px' } }, projectContext.bundle || ''),
      ),
    ),
    h('details', { class: 'disclosure mt-16' },
      h('summary', {}, 'Global brief and notes · every project gets these first'),
      h('div', { class: 'disclosure-body' },
        h('div', { class: 'panel-grid' },
          h('div', {},
            h('div', { class: 'panel-label' }, 'Global brief'),
            briefEditor('global', null, globalContext.brief),
          ),
          h('div', {},
            h('div', { class: 'panel-label' }, 'Global notes'),
            noteCards(globalContext.notes || []),
            noteAdder('global', null),
          ),
        ),
      ),
    ),
  ];
}

function settingsTab(ctx, project) {
  const state = ctx.state;
  const name = project.name;
  const errorSlot = (err) => toast(errorFrom(err), 'bad');

  // mounts
  const mountPath = textInput({ placeholder: '/Users/you/code/shared-lib', 'aria-label': 'Mount path' });
  const mountMode = select([{ value: 'rw', label: 'read/write (work dir)' }, { value: 'ro', label: 'read-only (reference dir)' }], 'rw');
  const addMount = async (event) => {
    event.preventDefault();
    try { await act('project/mount/add', { project: name, path: mountPath.value.trim(), mode: mountMode.value }); mountPath.value = ''; toast('Mount added', 'ok'); }
    catch (err) { errorSlot(err); }
  };
  const mountsPanel = h('div', { class: 'panel' },
    h('p', { class: 'panel-label' }, 'Mounts'),
    project.mounts.length
      ? h('div', { class: 'item-list' }, project.mounts.map((item) => h('div', { class: 'item-row' },
          h('div', { class: 'item-main' }, `${item.mode}  ${item.path}`, item.valid ? null : h('span', { class: 'item-note', style: { color: 'var(--bad)' } }, item.problem), item.outside_shared ? h('span', { class: 'item-note' }, 'outside Docker Desktop’s shared dirs') : null),
          h('span', { class: 'badge' }, item.mode === 'ro' ? 'reference' : 'work'),
          h('button', { class: 'btn small danger', type: 'button', onclick: async () => {
            const ok = await confirmDialog({ title: 'Remove mount?', body: h('p', { class: 'dialog-note' }, `${item.path} will no longer be visible to this project.`, ), confirmLabel: 'Remove mount', danger: true });
            if (!ok) return;
            try { await act('project/mount/remove', { project: name, index: item.index }); toast('Mount removed', 'ok'); } catch (err) { errorSlot(err); }
          } }, 'Remove'),
        )))
      : h('p', { class: 'faint small' }, 'No mounts yet. A sandbox needs at least one mount to launch.'),
    h('form', { class: 'inline-form mt-12', onsubmit: addMount }, field('Add directory', mountPath), field('Access', mountMode), h('button', { class: 'btn', type: 'submit' }, 'Add mount')),
  );

  // routing
  const routingPanel = h('div', { class: 'panel' },
    h('p', { class: 'panel-label' }, 'Default routing'),
    ['pi', 'claude'].map((agent) => {
      const current = project.agents[agent].endpoint;
      const options = [{ value: 'account', label: 'account (own sign-in)' }, ...(state.endpoints || []).filter((ep) => ep.agents.includes(agent)).map((ep) => ({ value: ep.name, label: `${ep.name}${ep.key && !ep.key_set ? ' · key unset' : ''}` }))];
      const choose = select(options, current);
      return h('form', { class: 'inline-form mt-8', onsubmit: async (event) => {
        event.preventDefault();
        try { await act('project/routing', { project: name, agent, endpoint: choose.value }); toast(`${agentLabel(agent)} now uses ${choose.value}`, 'ok'); }
        catch (err) { errorSlot(err); }
      } }, field(`${agentLabel(agent)} endpoint`, choose), h('button', { class: 'btn small', type: 'submit' }, 'Save'));
    }),
  );

  // pass_env
  const passPanel = h('div', { class: 'panel' },
    h('p', { class: 'panel-label' }, 'Forwarded variables · names only'),
    [['shared', 'Both agents', project.pass_env], ['pi', 'pi only', project.agents.pi.pass_env], ['claude', 'Claude Code only', project.agents.claude.pass_env]].map(([scope, label, list]) => {
      const input = textInput({ value: list.map((item) => item.name).join(', '), placeholder: 'GIT_AUTHOR_NAME, ANTHROPIC_API_KEY' });
      return h('form', { class: 'mt-10', onsubmit: async (event) => {
        event.preventDefault();
        try { await act('project/pass_env', { project: name, scope, names: input.value.split(',').map((item) => item.trim()).filter(Boolean) }); toast('pass_env saved', 'ok'); }
        catch (err) { errorSlot(err); }
      } },
      field(label, input, 'Comma-separated host variable names. Values are read from the shell that started the console and never stored.'),
      h('div', { class: 'tag-row mt-6' }, list.length ? list.map((item) => h('span', { class: `tag${item.set ? '' : ' unset'}`, title: item.set ? 'set on host' : 'not set on host' }, h('span', { class: `dot ${item.set ? 'ok' : ''}` }), item.name)) : h('span', { class: 'faint small' }, 'None')),
      h('div', { class: 'form-actions' }, h('button', { class: 'btn small', type: 'submit' }, 'Save')));
    }),
  );

  // env
  const envName = textInput({ placeholder: 'GIT_AUTHOR_NAME' });
  const envValue = textInput({ type: 'password', placeholder: 'value (write-only)', autocomplete: 'new-password' });
  const addEnv = async (event) => {
    event.preventDefault();
    try { await act('project/env/set', { project: name, name: envName.value.trim(), value: envValue.value }); envName.value = ''; envValue.value = ''; toast('Environment value stored', 'ok'); }
    catch (err) { errorSlot(err); }
  };
  const envPanel = h('div', { class: 'panel' },
    h('p', { class: 'panel-label' }, 'Non-secret container env'),
    project.env.length
      ? h('div', { class: 'tag-row' }, project.env.map((item) => h('span', { class: 'tag' }, h('span', { class: `dot ${item.set ? 'ok' : ''}` }), item.name, h('button', { type: 'button', title: `Remove ${item.name}`, 'aria-label': `Remove ${item.name}`, onclick: async () => {
          try { await act('project/env/remove', { project: name, name: item.name }); toast('Removed', 'ok'); } catch (err) { errorSlot(err); }
        } }, '×'))))
      : h('p', { class: 'faint small' }, 'No literal env values.'),
    h('form', { class: 'inline-form mt-12', onsubmit: addEnv }, field('Name', envName), field('Value', envValue, 'Stored in config.toml; never shown again.'), h('button', { class: 'btn', type: 'submit' }, 'Set value')),
  );

  // resources
  const memory = textInput({ value: project.resources.memory });
  const cpus = textInput({ value: String(project.resources.cpus), type: 'number', min: '0.1', step: '0.1' });
  const pids = textInput({ value: String(project.resources.pids), type: 'number', min: '64', step: '1' });
  const resourcesPanel = h('div', { class: 'panel' },
    h('p', { class: 'panel-label' }, 'Limits'),
    h('form', { onsubmit: async (event) => {
      event.preventDefault();
      try { await act('project/resources', { project: name, resources: { memory: memory.value.trim(), cpus: Number(cpus.value), pids: Number(pids.value) } }); toast('Limits saved', 'ok'); }
      catch (err) { errorSlot(err); }
    } },
    h('div', { class: 'form-grid' }, field('Memory', memory, 'e.g. 8g, 512m'), field('CPUs', cpus), field('PIDs', pids)),
    h('div', { class: 'form-actions' }, h('button', { class: 'btn small', type: 'submit' }, 'Save limits'))),
  );

  const deletePanel = h('div', { class: 'panel' },
    h('p', { class: 'panel-label' }, 'Delete project'),
    project.is_default
      ? h('p', { class: 'faint small' }, 'This is the default project. Set another project as default in Setup before deleting it.')
      : h('div', {},
          h('p', { class: 'note mb-10' }, 'By default the project is removed from the config and its sessions, sign-ins and project-only MCP servers stay on disk, ready if you create it again. Purging also deletes that state and its uv volume.'),
          h('button', { class: 'btn danger', type: 'button', onclick: () => openDeleteProjectDialog(ctx, project) }, 'Delete project…'),
        ),
  );

  return [
    h('div', { class: 'panel-grid' }, mountsPanel, routingPanel),
    h('div', { class: 'panel-grid mt-14' }, passPanel, envPanel),
    h('div', { class: 'panel-grid mt-14' }, resourcesPanel, deletePanel),
  ];
}

function openDeleteProjectDialog(ctx, project) {
  const purge = select([{ value: 'keep', label: 'Keep state on disk (sessions, sign-ins, project MCP)' }, { value: 'purge', label: 'Purge state and uv volume' }], 'keep');
  const confirmName = textInput({ placeholder: project.name, autocomplete: 'off' });
  const { submit } = formDialog({
    title: 'Delete project',
    eyebrow: project.name,
    submitLabel: 'Delete project',
    danger: true,
    body: [
      h('p', { class: 'dialog-note' }, 'This removes the project from config.toml. A running sandbox in this project should be stopped first.'),
      field('State', purge),
      field('Type the project name to confirm', confirmName),
    ],
    onSubmit: () => {
      if (confirmName.value.trim() !== project.name) throw new Error('Type the project name to confirm.');
      return act('project/delete', { project: project.name, name: project.name, purge_state: purge.value === 'purge' });
    },
    onDone: (result) => {
      announce(`Deleted project ${project.name}`, result);
      ctx.navigate('/projects');
    },
  });
  submit.disabled = true;
  confirmName.addEventListener('input', () => { submit.disabled = confirmName.value.trim() !== project.name; });
}
