import { act } from '../store.js';
import {
  confirmDialog,
  field,
  formDialog,
  h,
  select,
  textArea,
  textInput,
  toast,
} from '../dom.js';
import { agentChecks, agentLabel, announce, emptyState, errorFrom } from './common.js';

function parsePairs(text, separator) {
  const pairs = [];
  for (const rawLine of text.split('\n')) {
    const line = rawLine.trim();
    if (!line) continue;
    const index = line.indexOf(separator);
    if (index <= 0) throw new Error(`Expected NAME${separator}VALUE, got: ${line}`);
    pairs.push({ key: line.slice(0, index).trim(), value: line.slice(index + 1).trim() });
  }
  return pairs;
}

function openMcpDialog(ctx, existing, { scope, project }) {
  const isEdit = Boolean(existing);
  const name = textInput({ value: existing?.name || '', disabled: isEdit, placeholder: 'docs', required: true });
  const type = select([{ value: 'stdio', label: 'stdio · command' }, { value: 'http', label: 'http · URL' }, { value: 'sse', label: 'sse · URL (Claude Code only)' }], existing?.type || 'stdio');
  const command = textInput({ value: existing?.command || '', placeholder: 'uvx' });
  const args = textArea({ value: (existing?.args || []).join('\n'), placeholder: 'mcp-server-fetch\n--flag value', style: { minHeight: '76px' } });
  const url = textInput({ value: existing?.url || '', placeholder: 'https://example.com/mcp' });
  const timeout = textInput({ value: existing?.timeout ?? '', type: 'number', min: '1', step: '1', placeholder: 'none' });
  const enabled = h('input', { type: 'checkbox', checked: existing ? existing.enabled : true });
  const agents = agentChecks(existing?.agents);
  const envNew = textArea({ placeholder: 'API_KEY=${API_KEY}\nMODE=readonly', style: { minHeight: '70px' } });
  const headersNew = textArea({ placeholder: 'Authorization: Bearer ${DOCS_TOKEN}', style: { minHeight: '70px' } });
  const removeEnv = new Set();
  const removeHeaders = new Set();
  const oauthId = textInput({ value: existing?.oauth?.clientId || '', placeholder: 'client id' });
  const oauthPort = textInput({ value: existing?.oauth?.callbackPort ?? '', type: 'number', min: '1', max: '65535', placeholder: 'callback port' });
  const oauthUrl = textInput({ value: existing?.oauth?.authServerMetadataUrl || '', placeholder: 'https://…' });
  const oauthScopes = textInput({ value: existing?.oauth?.scopes || '', placeholder: 'scope another' });

  const existingList = (entries, removed) => entries?.length
    ? h('div', { class: 'pair-list mb-8' }, entries.map((entry) => {
        const checkbox = h('input', { type: 'checkbox' });
        checkbox.addEventListener('change', () => { if (checkbox.checked) removed.add(entry.key); else removed.delete(entry.key); });
        return h('div', { class: 'pair-row', style: { gridTemplateColumns: 'auto minmax(0, 1fr) auto auto' } },
          checkbox,
          h('span', { class: 'pair-key' }, entry.key),
          h('span', { class: 'pair-tag' }, entry.kind === 'literal' ? 'literal value kept · hidden' : `from \${${entry.vars.join('}, \${')}}${entry.set ? '' : ' · not set'}`),
          h('span', { class: 'faint small' }, 'remove'),
        );
      }))
    : h('p', { class: 'faint small' }, 'None stored.');

  const stdioFields = h('div', {},
    field('Command', command),
    h('div', { class: 'field mt-12' }, h('label', {}, 'Arguments · one per line'), args),
    h('div', { class: 'fieldset mt-12' },
      h('legend', {}, 'Environment · stdio'),
      h('div', { class: 'label mb-6' }, h('span', { class: 'panel-label' }, 'Stored keys · values are never shown')),
      existingList(existing?.env || [], removeEnv),
      field('Add or replace keys', envNew, 'NAME=VALUE, one per line. Use ${VAR} to forward a host variable; literal values are stored in mcp.json and never shown again.'),
    ),
  );
  const remoteFields = h('div', {},
    field('URL', url),
    h('div', { class: 'fieldset mt-12' },
      h('legend', {}, 'Headers · http/sse'),
      h('div', { class: 'label mb-6' }, h('span', { class: 'panel-label' }, 'Stored headers · values are never shown')),
      existingList(existing?.headers || [], removeHeaders),
      field('Add or replace headers', headersNew, 'Name: value, one per line. Use ${VAR} for secrets.'),
    ),
    h('details', { class: 'disclosure mt-12' },
      h('summary', {}, 'OAuth · optional'),
      h('div', { class: 'disclosure-body' },
        h('div', { class: 'form-grid' }, field('Client ID', oauthId), field('Callback port', oauthPort), h('div', { class: 'full' }, field('Auth server metadata URL', oauthUrl)), h('div', { class: 'full' }, field('Scopes', oauthScopes, 'Space-separated.'))),
      ),
    ),
  );

  function toggleType() {
    const stdio = type.value === 'stdio';
    stdioFields.hidden = !stdio;
    remoteFields.hidden = stdio;
  }
  type.addEventListener('change', toggleType);
  toggleType();

  function serverPayload() {
    const transport = type.value;
    const server = {
      type: transport,
      enabled: enabled.checked,
      agents: agents.selected(),
      timeout: timeout.value.trim() ? Number(timeout.value) : null,
      remove_env: [...removeEnv],
      remove_headers: [...removeHeaders],
    };
    if (transport === 'stdio') { server.command = command.value.trim(); server.args = args.value.split('\n').map((line) => line.trim()).filter(Boolean); server.env = parsePairs(envNew.value, '='); }
    else {
      server.url = url.value.trim();
      server.headers = parsePairs(headersNew.value, ':');
      const oauth = {};
      if (oauthId.value.trim()) oauth.clientId = oauthId.value.trim();
      if (oauthPort.value.trim()) oauth.callbackPort = Number(oauthPort.value);
      if (oauthUrl.value.trim()) oauth.authServerMetadataUrl = oauthUrl.value.trim();
      if (oauthScopes.value.trim()) oauth.scopes = oauthScopes.value.trim();
      if (Object.keys(oauth).length) server.oauth = oauth;
    }
    return server;
  }

  formDialog({
    title: isEdit ? `Edit ${existing.name}` : 'Add MCP server',
    eyebrow: scope === 'shared' ? 'Shared MCP server' : `Project ${project} · MCP server`,
    wide: true,
    submitLabel: isEdit ? 'Save server' : 'Add server',
    body: [
      h('p', { class: 'dialog-note' }, `Stored in ${scope === 'shared' ? 'the shared definition (every project)' : `project ${project}'s own definition`}. Missing host variables leave the server out of a launch with a warning.`),
      h('div', { class: 'form-grid' },
        field('Name', name, 'Letters, digits, dashes and underscores.'),
        field('Transport', type),
        field('Agents', agents, 'sse works only in Claude Code.'),
        field('Timeout · seconds', timeout, 'Optional per-request timeout.'),
        h('div', { class: 'full' }, h('label', { class: 'check' }, enabled, ' Enabled')),
      ),
      stdioFields,
      remoteFields,
    ],
    onSubmit: () => act('mcp/save', { scope, project: project || null, name: name.value.trim(), server: serverPayload(), replace: isEdit }),
    onDone: (result) => announce(isEdit ? `Saved MCP server ${name.value.trim()}` : `Added MCP server ${name.value.trim()}`, result),
  });
}

function serverRow(ctx, server, projectName) {
  const editableScope = server.scope === 'project' ? 'project' : 'shared';
  const scopeProject = server.scope === 'project' ? projectName : null;
  return h('div', { class: 'server-row' },
    h('div', {},
      h('div', { class: 'server-name' },
        h('span', { class: 'name' }, server.name),
        h('span', { class: `badge ${server.scope === 'project' ? 'accent' : ''}` }, server.scope),
        h('span', { class: 'badge' }, server.type),
        server.enabled ? null : h('span', { class: 'badge warn' }, 'disabled'),
      ),
      h('div', { class: 'server-summary break' }, server.summary || '—'),
      h('div', { class: 'server-meta' }, server.agents.map((agent) => h('span', { class: 'tag' }, agentLabel(agent)))),
    ),
    h('div', {},
      server.env?.length || server.headers?.length
        ? h('div', { class: 'tag-row' }, [...(server.env || []), ...(server.headers || [])].map((entry) => h('span', { class: 'tag' }, entry.key, h('span', { class: 'faint' }, entry.kind === 'literal' ? ' · stored' : ` · \${${entry.vars.join('}, \${')}}${entry.set ? '' : ' · unset'}`))))
        : h('span', { class: 'faint small' }, 'No env or headers'),
      server.missing?.length ? h('div', { class: 'server-meta' }, h('span', { class: 'badge warn' }, `missing: ${server.missing.join(', ')} · skipped at launch`)) : null,
    ),
    h('div', { class: 'server-actions' },
      h('button', { class: 'btn small', type: 'button', onclick: () => openMcpDialog(ctx, server, { scope: editableScope, project: scopeProject }) }, server.scope === 'shared' && projectName ? 'Edit shared' : 'Edit'),
      h('button', { class: 'btn small', type: 'button', onclick: async () => {
        try {
          await act('mcp/enabled', { scope: editableScope, project: scopeProject, name: server.name, enabled: !server.enabled });
          toast(`${server.enabled ? 'Disabled' : 'Enabled'} MCP server ${server.name}`, 'ok');
        } catch (err) { toast(errorFrom(err), 'bad'); }
      } }, server.enabled ? 'Disable' : 'Enable'),
      h('button', { class: 'btn small danger', type: 'button', onclick: async () => {
        const ok = await confirmDialog({ title: `Remove MCP server ${server.name}?`, body: h('p', { class: 'dialog-note' }, `Remove it from ${server.scope === 'project' ? `project ${projectName}` : 'the shared definition (every project)'}?`), confirmLabel: 'Remove server', danger: true });
        if (!ok) return;
        try { await act('mcp/remove', { scope: editableScope, project: scopeProject, name: server.name }); toast(`Removed MCP server ${server.name}`, 'ok'); }
        catch (err) { toast(errorFrom(err), 'bad'); }
      } }, 'Remove'),
    ),
  );
}

async function importAgentFile(project, agent) {
  const replace = h('input', { type: 'checkbox' });
  const ok = await confirmDialog({
    title: `Import ${agent}'s MCP file?`,
    body: h('div', {},
      h('p', { class: 'dialog-note' }, `Takes the servers in ${agent}'s own MCP file in project ${project} into the project's definition, so every agent gets them, and jail generates that file from then on (the same as \`jail mcp import --agent ${agent} -P ${project}\`).`),
      h('label', { class: 'check' }, replace, " Replace the project's servers instead of adding to them"),
    ),
    confirmLabel: 'Import',
  });
  if (!ok) return;
  try {
    const result = await act('mcp/import', { project, agent, replace: replace.checked });
    toast(`Imported ${result.imported} MCP server(s)`, 'ok');
  } catch (err) { toast(errorFrom(err), 'bad'); }
}

export function renderMcp(ctx) {
  const state = ctx.state;
  const projects = state.projects || [];
  const selected = ctx.route.project || '';
  const project = projects.find((item) => item.name === selected) || null;
  if (selected && !project) {
    return emptyState('Project not found', 'Pick another scope.', h('a', { class: 'btn', href: '#/mcp' }, 'Shared servers'));
  }
  const servers = project ? (state.mcp?.projects?.[project.name] || []) : (state.mcp?.shared || []);
  const scopeOptions = [{ value: '', label: 'Shared · every project' }, ...projects.map((item) => ({ value: item.name, label: `Project · ${item.name}` }))];
  const scopeSelect = select(scopeOptions, selected, { id: 'mcp-scope' });
  scopeSelect.addEventListener('change', () => ctx.navigate(scopeSelect.value ? `/mcp/${scopeSelect.value}` : '/mcp'));

  return [
    h('div', { class: 'page-head' },
      h('div', {},
        h('p', { class: 'eyebrow' }, 'Model Context Protocol servers'),
        h('h1', { class: 'h1' }, 'MCP'),
        h('p', { class: 'sub' }, 'One shared list for every project and both agents, plus servers only one project gets. jail converts them into each agent’s format at launch.'),
      ),
      h('button', { class: 'btn primary', type: 'button', onclick: () => openMcpDialog(ctx, null, { scope: project ? 'project' : 'shared', project: project?.name || null }) }, '+ Add server'),
    ),
    h('div', { class: 'scope-bar' }, h('label', { for: 'mcp-scope' }, 'Scope'), scopeSelect),
    state.mcp?.shared_error ? h('div', { class: 'banner bad mb-14' }, state.mcp.shared_error) : null,
    project && (state.mcp_import_agents || []).length
      ? h('div', { class: 'form-actions mb-14' }, state.mcp_import_agents.map((agent) => h('button', { class: 'btn small', type: 'button', onclick: () => importAgentFile(project.name, agent) }, `Import ${agent}'s MCP file`)))
      : null,
    project ? h('p', { class: 'note mb-14' }, `Showing the servers ${project.name} receives. Shared rows come from the shared list; project rows override a shared server of the same name.`) : null,
    servers.length
      ? h('div', { class: 'server-list' }, servers.map((server) => serverRow(ctx, server, project?.name || null)))
      : emptyState('No MCP servers here', project ? `Project ${project.name} has no servers of its own yet. Shared servers, if any, appear above.` : 'Add a server to the shared list and every project gets it.', h('button', { class: 'btn primary', type: 'button', onclick: () => openMcpDialog(ctx, null, { scope: project ? 'project' : 'shared', project: project?.name || null }) }, '+ Add server')),
    h('p', { class: 'note mt-14' }, 'Literal env and header values are write-only: enter new values or remove stored keys, but stored values are never sent back to the browser.'),
  ];
}
