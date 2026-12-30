import { base64ToBytes, getJson, send, stream } from '../api.js';
import { act, refresh } from '../store.js';
import {
  field,
  formError,
  h,
  mount,
  select,
  timeAgo,
  toast,
} from '../dom.js';
import { AGENT_OPTIONS, errorFrom } from './common.js';

let active = null;

function stopActive() {
  if (!active) return;
  active.controller.abort();
  active = null;
}

function selectJob(job) {
  if (active && active.id === job.id) return active;
  stopActive();
  const log = h('pre', { class: 'code-block job-log', tabindex: '0' }, '');
  const status = h('div', { class: 'job-status' }, h('span', { class: 'dot run' }), h('span', {}, `${job.kind} · running`));
  const controller = new AbortController();
  const decoder = new TextDecoder('utf-8');
  let offset = 0;
  const view = { id: job.id, log, status, controller, kind: job.kind };
  active = view;
  stream(() => `/api/jobs/${job.id}/output?offset=${offset}`, (event, data) => {
    if (event === 'output' && data) {
      offset = data.offset;
      log.textContent += decoder.decode(base64ToBytes(data.data), { stream: true });
      log.scrollTop = log.scrollHeight;
    } else if (event === 'reset' && data) {
      offset = data.offset;
      log.textContent = '';
      decoder.decode();
    } else if (event === 'exit' && data) {
      log.textContent += decoder.decode();
      controller.abort();
      mount(status, h('span', { class: `dot ${data.exit_code === 0 ? 'ok' : 'bad'}` }), h('span', {}, `${job.kind} · ${data.state}${data.exit_code == null ? '' : ` · exit ${data.exit_code}`}`));
      refresh();
    } else if (event === 'fatal' && data) {
      mount(status, h('span', { class: 'dot bad' }), h('span', {}, data.message || 'job unavailable'));
    }
  }, { signal: controller.signal });
  return view;
}

async function startJob(kind, project, options = {}) {
  try {
    const payload = { kind, ...options };
    if (project) payload.project = project;
    const response = await send('POST', '/api/jobs', payload);
    selectJob(response.job);
    await refresh();
    toast(`${kind} started`, 'ok');
  } catch (err) {
    toast(errorFrom(err), 'bad');
  }
}

export function renderSetup(ctx) {
  const state = ctx.state;
  const config = state.config;
  const image = state.image || { ok: false, problems: ['image status unavailable'] };
  const projectSelect = select((state.projects || []).map((item) => ({ value: item.name, label: item.name })), config.default_project);
  const jobs = state.jobs || [];
  const pull = h('input', { type: 'checkbox' });
  const noCache = h('input', { type: 'checkbox' });

  const imagePanel = h('div', { class: 'panel' },
    h('div', { class: 'heading-row mb-8' },
      h('div', {},
        h('p', { class: 'eyebrow' }, 'Sandbox image'),
        h('h2', { class: 'h2' }, image.name),
      ),
      h('span', { class: `badge ${image.ok ? 'ok' : 'warn'}` }, image.ok ? 'current' : 'needs build'),
    ),
    image.ok
      ? h('p', { class: 'note' }, 'Built for this uid/gid with the pinned agents and image files. Rebuild after changing extra_packages, the Dockerfile or agent lockfiles.')
      : h('ul', { class: 'note', style: { paddingLeft: '18px', margin: '8px 0' } }, image.problems.map((problem) => h('li', {}, problem))),
    h('div', { class: 'form-actions mt-10' },
      h('label', { class: 'check' }, pull, ' Re-pull base images (--pull)'),
      h('label', { class: 'check' }, noCache, ' No layer cache (--no-cache)'),
      h('button', { class: 'btn', type: 'button', onclick: () => startJob('build', null, { pull: pull.checked, no_cache: noCache.checked }) }, image.ok ? 'Rebuild image' : 'Build image'),
    ),
  );

  const skills = state.skills || { path: '', names: [] };
  const skillsPanel = h('div', { class: 'panel' },
    h('p', { class: 'panel-label' }, 'Shared skills'),
    skills.names.length
      ? h('div', { class: 'tag-row' }, skills.names.map((name) => h('span', { class: 'tag' }, name)))
      : h('p', { class: 'faint small' }, 'No shared skills yet.'),
    h('p', { class: 'note mt-10' }, 'Every sandbox loads these read-only, in both agents. Copy a skill dir (one with a SKILL.md) into:'),
    h('p', { class: 'note mono break' }, skills.path),
  );

  const containerList = h('div', {}, h('p', { class: 'faint small' }, 'Loading…'));
  const loadContainers = async () => {
    try {
      const { containers } = await getJson('/api/containers');
      mount(containerList, containers.length
        ? h('div', { class: 'item-list' }, containers.map((item) => h('div', { class: 'item-row', style: { gridTemplateColumns: 'minmax(0, 1fr) auto' } },
            h('div', { class: 'item-main' }, `${item.project} · ${item.agent}`, h('span', { class: 'item-note mono' }, `${item.name} · run ${item.run_id}`)),
            h('span', { class: 'badge live' }, item.status),
          )))
        : h('p', { class: 'faint small' }, 'No jail containers are running.'));
    } catch (err) {
      mount(containerList, h('p', { class: 'faint small' }, errorFrom(err)));
    }
  };
  loadContainers();
  const containersPanel = h('div', { class: 'panel' },
    h('div', { class: 'heading-row' },
      h('p', { class: 'panel-label' }, 'Running containers'),
      h('button', { class: 'btn small', type: 'button', onclick: loadContainers }, 'Refresh'),
    ),
    h('p', { class: 'note mb-10' }, 'Every running jail sandbox, including ones started from a shell (`jail ps`).'),
    containerList,
  );

  const doctorPanel = h('div', { class: 'panel' },
    h('p', { class: 'panel-label' }, 'Doctor'),
    h('p', { class: 'note mb-10' }, 'Checks Docker, the image, mounts, keys, endpoints and served models, agent config, MCP and skills for one project. It runs in the background and streams here.'),
    h('form', { class: 'inline-form', onsubmit: (event) => { event.preventDefault(); startJob('doctor', projectSelect.value); } },
      field('Project', projectSelect),
      h('button', { class: 'btn', type: 'submit' }, 'Run doctor'),
    ),
  );

  const defaultProject = select((state.projects || []).map((item) => ({ value: item.name, label: item.name })), config.default_project);
  const defaultAgent = select(AGENT_OPTIONS, config.default_agent);
  const configError = formError();
  const configPanel = h('div', { class: 'panel' },
    h('p', { class: 'panel-label' }, 'Config defaults'),
    h('form', { onsubmit: async (event) => {
      event.preventDefault();
      configError.hide();
      try {
        await act('config/default', { default_project: defaultProject.value, default_agent: defaultAgent.value });
        toast('Config defaults saved', 'ok');
      } catch (err) { configError.show(errorFrom(err)); }
    } },
    h('div', { class: 'form-grid' },
      field('Default project', defaultProject, 'Used by `jail` and `jail run` when no -P is given.'),
      field('Default agent', defaultAgent, 'What `jail` and `jail run` start.'),
    ),
    configError,
    h('div', { class: 'form-actions' }, h('button', { class: 'btn small', type: 'submit' }, 'Save defaults')),
    ),
    h('dl', { class: 'kv mt-14' },
      h('dt', {}, 'Config'), h('dd', { class: 'mono break' }, config.path),
      h('dt', {}, 'Image'), h('dd', { class: 'mono' }, config.image),
      h('dt', {}, 'Network'), h('dd', { class: 'mono' }, config.network_mode),
      h('dt', {}, 'Extra pkgs'), h('dd', { class: 'mono break' }, config.extra_packages.length ? config.extra_packages.join(', ') : 'none'),
    ),
    h('p', { class: 'note mt-10' }, 'Change extra packages and other file-level settings with `jail config edit`.'),
  );

  const jobsPanel = h('div', { class: 'panel' },
    h('p', { class: 'panel-label' }, 'Recent jobs'),
    jobs.length
      ? h('div', { class: 'item-list' }, jobs.slice(0, 8).map((job) => h('div', { class: 'item-row', style: { gridTemplateColumns: 'minmax(0, 1fr) auto auto' } },
          h('div', { class: 'item-main' }, `${job.kind}${job.project ? ` · ${job.project}` : ''}`, h('span', { class: 'item-note' }, `${job.id} · ${timeAgo(job.created_at)}`)),
          h('span', { class: `badge ${job.state === 'running' ? 'live' : job.exit_code === 0 ? 'ok' : 'bad'}` }, job.state === 'running' ? 'running' : job.exit_code == null ? job.state : `exit ${job.exit_code}`),
          h('button', { class: 'btn small', type: 'button', onclick: () => { const view = selectJob(job); mount(jobMount, view.status, view.log); } }, 'View'),
        )))
      : h('p', { class: 'faint small' }, 'Nothing has run in this console session yet.'),
  );

  const jobMount = h('div', {});
  if (active) {
    jobMount.appendChild(active.status);
    jobMount.appendChild(active.log);
  }

  return [
    h('div', { class: 'page-head' },
      h('div', {},
        h('p', { class: 'eyebrow' }, 'Image, checks and defaults'),
        h('h1', { class: 'h1' }, 'Setup'),
        h('p', { class: 'sub' }, 'Build the sandbox image, run the same checks as `jail doctor`, and see shared skills and running sandboxes. Long jobs stream their output below.'),
      ),
    ),
    h('div', { class: 'setup-grid' }, imagePanel, configPanel),
    h('div', { class: 'setup-grid mt-14' }, doctorPanel, jobsPanel),
    h('div', { class: 'setup-grid mt-14' }, skillsPanel, containersPanel),
    h('div', { class: 'section' },
      h('div', { class: 'section-head' },
        h('span', { class: 'section-title' }, active ? `Output · ${active.kind}` : 'Output'),
        active ? h('button', { class: 'btn small', type: 'button', onclick: () => { stopActive(); ctx.rerender(); } }, 'Clear') : null,
      ),
      jobMount,
    ),
  ];
}
