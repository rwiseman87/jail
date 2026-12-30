import { getText } from '../api.js';
import { h, fmtWhen, fmtDuration, runSeconds } from '../dom.js';
import { agentLabel, emptyState, errorFrom, isLive, projectRunLedger, runState } from './common.js';

let filter = 'all';

function activeCards(state, ctx) {
  const terminals = (state.terminals || []).filter(isLive);
  if (!terminals.length) return null;
  return h(
    'div',
    { class: 'live-list' },
    terminals.map((terminal) => h(
      'div',
      { class: 'live-card' },
      h('div', { class: 'live-id' },
        h('span', { class: 'dot run' }),
        h('div', {},
          h('div', { class: 'live-title' }, terminal.project),
          h('div', { class: 'live-meta' }, `${terminal.target} · ${terminal.workdir}`),
        ),
      ),
      h('span', { class: 'live-time' }, terminal.title),
      h('button', { class: 'btn small', type: 'button', onclick: () => ctx.navigate(`/terminal/${terminal.id}`) }, 'Focus terminal'),
    )),
  );
}

export function renderRuns(ctx) {
  const state = ctx.state;
  const runs = state.runs || [];
  const counts = {
    all: runs.length,
    running: runs.filter((run) => !run.finished_at).length,
    failed: runs.filter((run) => run.finished_at && run.exit_code !== 0).length,
  };
  const shown = runs.filter((run) => {
    if (filter === 'running') return !run.finished_at;
    if (filter === 'failed') return run.finished_at && run.exit_code !== 0;
    return true;
  });
  const chips = [
    ['all', `All ${counts.all}`],
    ['running', `Running ${counts.running}`],
    ['failed', `Failed ${counts.failed}`],
  ].map(([key, label]) => h('button', {
    class: `chip${filter === key ? ' active' : ''}`, type: 'button',
    onclick: () => { filter = key; ctx.rerender(); },
  }, label));

  return [
    h('div', { class: 'page-head' },
      h('div', {},
        h('p', { class: 'eyebrow' }, 'This Mac · recent history'),
        h('h1', { class: 'h1' }, 'Runs'),
        h('p', { class: 'sub' }, 'Live sandboxes and recent history. Prompts and keys never appear here.'),
      ),
      h('div', { class: 'chips', 'aria-label': 'Filters' }, chips),
    ),
    h('div', { class: 'section-head' },
      h('span', { class: 'section-title' }, 'Live terminals'),
      h('span', { class: 'faint small mono' }, `${counts.running} running`),
    ),
    activeCards(state, ctx) || h('p', { class: 'faint small' }, 'No sandbox is running right now.'),
    h('div', { class: 'section' },
      h('div', { class: 'section-head' },
        h('span', { class: 'section-title' }, 'History'),
        h('span', { class: 'faint small mono' }, 'metadata only · logs kept per run'),
      ),
      shown.length
        ? projectRunLedger(shown, (run) => ctx.navigate(`/runs/${run.id}`))
        : h('div', { class: 'ledger' }, h('div', { class: 'ledger-empty' }, filter === 'all' ? 'No runs recorded yet. Start a terminal to see one here.' : 'No runs match this filter.')),
    ),
  ];
}

export function renderRunDetail(ctx) {
  const state = ctx.state;
  const run = (state.runs || []).find((item) => item.id === ctx.route.id);
  if (!run) {
    return [
      h('a', { class: 'back-link', href: '#/runs' }, '← Runs'),
      emptyState('Run not found', 'It may be outside the recent history window. Only the latest runs are shown here.', h('button', { class: 'btn', type: 'button', onclick: () => ctx.navigate('/runs') }, 'Back to runs')),
    ];
  }
  const terminal = (state.terminals || []).find((item) => item.run_id === run.id);
  const status = runState(run);
  const log = h('pre', { class: 'code-block job-log' }, 'Loading captured log…');
  const note = h('p', { class: 'faint small' }, '');
  const reload = async () => {
    note.textContent = '';
    log.textContent = 'Loading captured log…';
    try {
      log.textContent = await getText(`/api/runs/${encodeURIComponent(run.id)}/log`);
    } catch (err) {
      log.textContent = '';
      note.textContent = `${errorFrom(err)}. Logs are written when the run exits.`;
    }
  };
  reload();

  return [
    h('a', { class: 'back-link', href: '#/runs' }, '← Runs'),
    h('div', { class: 'page-head' },
      h('div', {},
        h('p', { class: 'eyebrow' }, 'Run record · metadata only'),
        h('h1', { class: 'h1 mono', style: { fontSize: '22px' } }, run.id),
        h('p', { class: 'sub' }, `${run.project} · ${agentLabel(run.agent)} · ${fmtWhen(run.started_at)}`),
      ),
      h('div', { class: 'page-actions' },
        terminal ? h('button', { class: 'btn primary', type: 'button', onclick: () => ctx.navigate(`/terminal/${terminal.id}`) }, 'Open terminal') : null,
        h('button', { class: 'btn', type: 'button', onclick: () => { reload(); ctx.rerender(); } }, 'Reload log'),
      ),
    ),
    h('div', { class: 'panel-grid' },
      h('div', { class: 'panel' },
        h('p', { class: 'panel-label' }, 'Details'),
        h('dl', { class: 'kv' },
          h('dt', {}, 'Status'), h('dd', {}, h('span', { class: `status ${status.cls}` }, status.label)),
          h('dt', {}, 'Project'), h('dd', { class: 'mono' }, run.project),
          h('dt', {}, 'Agent'), h('dd', {}, agentLabel(run.agent)),
          h('dt', {}, 'Endpoint'), h('dd', { class: 'mono' }, run.endpoint || '—'),
          h('dt', {}, 'Session'), h('dd', { class: 'mono' }, run.session || '—'),
          h('dt', {}, 'Workdir'), h('dd', { class: 'mono break' }, run.workdir || '—'),
          h('dt', {}, 'Started'), h('dd', { class: 'mono' }, fmtWhen(run.started_at)),
          h('dt', {}, 'Finished'), h('dd', { class: 'mono' }, run.finished_at ? fmtWhen(run.finished_at) : 'still running'),
          h('dt', {}, 'Duration'), h('dd', { class: 'mono' }, fmtDuration(runSeconds(run))),
          h('dt', {}, 'Image'), h('dd', { class: 'mono' }, run.image || '—'),
          h('dt', {}, 'Container'), h('dd', { class: 'mono break' }, run.container || '—'),
          h('dt', {}, 'Exit code'), h('dd', { class: 'mono' }, run.exit_code == null ? '—' : String(run.exit_code)),
        ),
      ),
      h('div', { class: 'panel' },
        h('p', { class: 'panel-label' }, 'Boundary at launch'),
        run.mounts?.length
          ? h('div', { class: 'tag-row' }, run.mounts.map((item) => h('span', { class: 'tag' }, h('span', { class: 'dot ok' }), `${item.mode}  ${item.path}`)))
          : h('p', { class: 'faint small' }, 'No mounts recorded.'),
        h('p', { class: 'panel-label mt-16' }, 'Forwarded variable names'),
        run.env_names?.length
          ? h('div', { class: 'tag-row' }, run.env_names.map((name) => h('span', { class: 'tag' }, name)))
          : h('p', { class: 'faint small' }, 'No variables were forwarded.'),
        h('p', { class: 'note mt-16' }, 'Only names are stored in the record. Values never leave the host environment.'),
      ),
    ),
    h('div', { class: 'section' },
      h('div', { class: 'section-head' },
        h('span', { class: 'section-title' }, 'Captured log'),
        h('span', { class: 'faint small mono' }, 'last 200 KB'),
      ),
      log,
      note,
    ),
  ];
}
