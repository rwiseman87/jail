import { act } from '../store.js';
import {
  confirmDialog,
  field,
  formDialog,
  h,
  textInput,
  toast,
} from '../dom.js';
import { agentChecks, agentLabel, emptyState, errorFrom } from './common.js';

function openEndpointDialog(ctx, existing) {
  const isEdit = Boolean(existing);
  const name = textInput({ value: existing?.name || '', placeholder: 'local', disabled: isEdit, required: true });
  const url = textInput({ value: existing?.url || '', placeholder: 'http://host.docker.internal:8888', required: true });
  const key = textInput({ value: existing?.key || '', placeholder: 'UNSLOTH_API_KEY' });
  const model = textInput({ value: existing?.model || '', placeholder: 'leave blank to use the loaded model' });
  const contextWindow = textInput({ value: existing?.context_window ?? '', type: 'number', min: '1', step: '1', placeholder: 'each agent’s default' });
  const agents = agentChecks(existing?.agents);
  formDialog({
    title: isEdit ? `Edit ${existing.name}` : 'Add endpoint',
    eyebrow: 'Model server',
    submitLabel: isEdit ? 'Save endpoint' : 'Add endpoint',
    body: [
      h('p', { class: 'dialog-note' }, 'Endpoints are shared by every project. The key field names the host variable that holds the key; its value never enters the config or the browser.'),
      h('div', { class: 'form-grid' },
        field('Name', name, 'Used as [endpoints.NAME] in config.toml.'),
        field('Agents', agents, 'Only agents that support the endpoint receive it.'),
        h('div', { class: 'full' }, field('URL', url, 'No /v1: pi gets <url>/v1, Claude Code gets <url>. Servers on this Mac use host.docker.internal.')),
        field('Key variable', key, 'Name of the host variable, never the key. Leave blank for a keyless server.'),
        field('Model', model, 'Optional. Without it, agents use whichever model the server has loaded.'),
        field('Context window · tokens', contextWindow, 'Optional. The context length the server loads the model with; both agents compact before it.'),
      ),
    ],
    onSubmit: () => act('endpoint/save', {
      name: name.value.trim(),
      url: url.value.trim(),
      key: key.value.trim() || null,
      model: model.value.trim() || null,
      context_window: contextWindow.value.trim() ? Number(contextWindow.value) : null,
      agents: agents.selected(),
      replace: isEdit,
    }),
    onDone: () => toast(isEdit ? `Saved endpoint ${name.value.trim()}` : `Added endpoint ${name.value.trim()}`, 'ok'),
  });
}

export function renderEndpoints(ctx) {
  const state = ctx.state;
  const endpoints = state.endpoints || [];
  const usedBy = (name) => (state.projects || []).filter((project) => project.agents.pi.endpoint === name || project.agents.claude.endpoint === name).map((project) => project.name);

  const rows = endpoints.map((endpoint) => h('div', { class: 'server-row' },
    h('div', {},
      h('div', { class: 'server-name' }, h('span', { class: 'name' }, endpoint.name), endpoint.agents.map((agent) => h('span', { class: 'badge' }, agentLabel(agent)))),
      h('div', { class: 'server-summary break' }, endpoint.url),
      usedBy(endpoint.name).length ? h('div', { class: 'server-meta' }, h('span', { class: 'faint small mono' }, `default in ${usedBy(endpoint.name).join(', ')}`)) : null,
    ),
    h('div', {},
      h('div', { class: 'server-summary' },
        h('span', {}, 'key '), h('span', { class: 'mono' }, endpoint.key || 'none'),
        endpoint.key ? h('span', { class: `badge ${endpoint.key_set ? 'ok' : 'warn'}` }, endpoint.key_set ? 'set on host' : 'not set') : null,
      ),
      h('div', { class: 'server-meta' },
        h('span', { class: 'tag' }, `model: ${endpoint.model || 'loaded model'}`),
        h('span', { class: 'tag' }, `context: ${endpoint.context_window ? `${endpoint.context_window} tokens` : 'default window'}`),
        endpoint.advanced.pi || endpoint.advanced.claude ? h('span', { class: 'tag' }, `advanced: ${[endpoint.advanced.pi ? 'pi' : null, endpoint.advanced.claude ? 'claude' : null].filter(Boolean).join(', ')}`) : null,
      ),
    ),
    h('div', { class: 'server-actions' },
      h('button', { class: 'btn small', type: 'button', onclick: () => openEndpointDialog(ctx, endpoint) }, 'Edit'),
      h('button', { class: 'btn small danger', type: 'button', onclick: async () => {
        const ok = await confirmDialog({ title: `Remove endpoint ${endpoint.name}?`, body: h('p', { class: 'dialog-note' }, 'Projects that use it as their default must switch to another endpoint or account first.'), confirmLabel: 'Remove endpoint', danger: true });
        if (!ok) return;
        try { await act('endpoint/remove', { name: endpoint.name }); toast(`Removed endpoint ${endpoint.name}`, 'ok'); }
        catch (err) { toast(errorFrom(err), 'bad'); }
      } }, 'Remove'),
    ),
  ));

  return [
    h('div', { class: 'page-head' },
      h('div', {},
        h('p', { class: 'eyebrow' }, 'Model servers · shared by every project'),
        h('h1', { class: 'h1' }, 'Endpoints'),
        h('p', { class: 'sub' }, 'Define a server once; pi gets it as a provider and Claude Code as its API endpoint. Keys stay in the host environment, referenced by variable name.'),
      ),
      h('button', { class: 'btn primary', type: 'button', onclick: () => openEndpointDialog(ctx, null) }, '+ Add endpoint'),
    ),
    h('div', { class: 'panel mb-14' },
      h('p', { class: 'panel-label' }, 'Inherited endpoint'),
      h('div', { class: 'server-row', style: { border: '0', padding: '0', background: 'transparent' } },
        h('div', {}, h('div', { class: 'server-name' }, 'account'), h('div', { class: 'server-summary' }, 'Each agent’s own sign-in or built-in providers. No endpoint key is forwarded.')),
        h('div', {}, h('span', { class: 'faint small mono' }, 'selectable per project')),
      ),
    ),
    endpoints.length
      ? h('div', { class: 'server-list' }, rows)
      : emptyState('No endpoints yet', 'Add a model server, or let each agent use account (its own sign-in).', h('button', { class: 'btn primary', type: 'button', onclick: () => openEndpointDialog(ctx, null) }, '+ Add endpoint')),
    h('p', { class: 'note mt-14' }, 'Per-agent settings under [endpoints.NAME.pi] and [endpoints.NAME.claude] are kept when you edit here. Change those advanced options with `jail config edit`.'),
  ];
}
