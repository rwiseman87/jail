/**
 * jail model discovery for pi.
 *
 * Registers jail's endpoints as providers, from the ~/.jail/pi-endpoints.json
 * that jail writes on every launch, and discovers the models of providers in
 * the project's ~/.pi/agent/models.json that have a `baseUrl`, an OpenAI-style
 * `api` and no `models` list. For each, it asks `GET <baseUrl>/models` at
 * startup and registers what the server serves:
 *
 * - Servers that flag models as `loaded` (Unsloth Studio) contribute only
 *   loaded models; other servers contribute every model they list. An
 *   endpoint with a pinned `model` contributes just that one, unasked.
 * - The provider entry is the template: every setting in it (`compat`,
 *   `headers`, ...) is kept, and its `modelOverrides` for a discovered id are
 *   merged into that model. Discovered models otherwise default to
 *   `reasoning: true`, and to the endpoint's `contextWindow` (jail's
 *   `context_window`) or 128000.
 * - A new session starts on the project's endpoint for pi (`preferred`).
 * - If the session's model is a discovered one the server no longer serves
 *   (another model was loaded), the session switches to one it does.
 *
 * Every `jail pi` loads this. It is root-owned on the image's read-only root
 * filesystem, so the agent cannot change it.
 */

import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";

const DISCOVERABLE_APIS = new Set(["openai-completions", "openai-responses"]);
const DEFAULT_CONTEXT_WINDOW = 128000;
const TIMEOUT_MS = 5000;
const VARIABLE = /^\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?$/;

interface ProviderEntry {
	baseUrl?: unknown;
	api?: unknown;
	apiKey?: unknown;
	models?: unknown;
	modelOverrides?: unknown;
	[setting: string]: unknown;
}

function isRecord(value: unknown): value is Record<string, unknown> {
	return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * A discovered model: pi's defaults for a local server, the provider's
 * `compat` (registered providers do not apply it to their models), then the
 * user's override for this id.
 */
function discoveredModel(
	id: string,
	contextWindow: number,
	compat: unknown,
	override: unknown,
): Record<string, unknown> {
	return {
		id,
		name: id,
		reasoning: true,
		input: ["text"],
		cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
		contextWindow,
		maxTokens: 16384,
		...(isRecord(compat) ? { compat } : {}),
		...(isRecord(override) ? override : {}),
	};
}

interface ListedModel {
	id?: unknown;
	loaded?: unknown;
}

function readProviders(): Record<string, ProviderEntry> {
	const dir = process.env.PI_CODING_AGENT_DIR ?? join(homedir(), ".pi", "agent");
	try {
		const data = JSON.parse(readFileSync(join(dir, "models.json"), "utf8"));
		return data && typeof data.providers === "object" && data.providers ? data.providers : {};
	} catch {
		return {};
	}
}

interface JailEndpoints {
	preferred: string | undefined;
	providers: Record<string, ProviderEntry>;
}

/** jail's endpoints for this launch (written by jail; see agents/pi.py). */
function readJailEndpoints(): JailEndpoints {
	try {
		const data = JSON.parse(readFileSync(join(homedir(), ".jail", "pi-endpoints.json"), "utf8"));
		return {
			preferred: typeof data?.preferred === "string" ? data.preferred : undefined,
			providers: isRecord(data?.providers) ? (data.providers as Record<string, ProviderEntry>) : {},
		};
	} catch {
		return { preferred: undefined, providers: {} };
	}
}

/** The key to list models with: `$NAME` and `${NAME}` from the environment. */
function resolveKey(apiKey: unknown): string | undefined {
	if (typeof apiKey !== "string") return undefined;
	const match = VARIABLE.exec(apiKey);
	if (match) return process.env[match[1]];
	return apiKey.startsWith("!") ? undefined : apiKey;
}

/** The ids a server serves: only the loaded ones when it flags them. */
function servedModels(listed: ListedModel[]): string[] {
	const models = listed.filter((m): m is { id: string; loaded?: unknown } => typeof m.id === "string");
	const flagged = models.some((m) => typeof m.loaded === "boolean");
	return models.filter((m) => !flagged || m.loaded === true).map((m) => m.id);
}

async function listModels(baseUrl: string, apiKey: unknown): Promise<string[]> {
	const key = resolveKey(apiKey);
	const response = await fetch(`${baseUrl.replace(/\/+$/, "")}/models`, {
		headers: key ? { Authorization: `Bearer ${key}` } : {},
		signal: AbortSignal.timeout(TIMEOUT_MS),
	});
	if (!response.ok) throw new Error(`HTTP ${response.status}`);
	const payload = (await response.json()) as { data?: unknown };
	return servedModels(Array.isArray(payload.data) ? payload.data : []);
}

export default async function (pi: ExtensionAPI) {
	const discovered = new Map<string, string[]>();
	const problems: string[] = [];
	const jail = readJailEndpoints();

	// jail's endpoints win over a models.json provider of the same name.
	for (const [name, provider] of Object.entries({ ...readProviders(), ...jail.providers })) {
		const fromJail = name in jail.providers;
		// A models.json provider with a models list is pi's own: pi registers it.
		if (!fromJail && provider.models !== undefined) continue;
		if (typeof provider.baseUrl !== "string") continue;
		if (typeof provider.api !== "string" || !DISCOVERABLE_APIS.has(provider.api)) continue;
		let ids: string[];
		if (fromJail && typeof provider.model === "string") {
			ids = [provider.model]; // pinned in jail's endpoint
		} else {
			try {
				ids = await listModels(provider.baseUrl, provider.apiKey);
			} catch (error) {
				problems.push(`jail: cannot list ${name}'s models at ${provider.baseUrl}/models (${String(error)})`);
				continue;
			}
		}
		if (ids.length === 0) problems.push(`jail: ${name} at ${provider.baseUrl} serves no loaded models`);
		discovered.set(name, ids);
		const { models: _models, model: _model, modelOverrides, contextWindow, ...settings } = provider;
		const overrides = isRecord(modelOverrides) ? modelOverrides : {};
		const window = fromJail && typeof contextWindow === "number" ? contextWindow : DEFAULT_CONTEXT_WINDOW;
		pi.registerProvider(name, {
			...settings,
			baseUrl: provider.baseUrl,
			api: provider.api,
			// pi shows a provider's models only when it has some key.
			apiKey: typeof provider.apiKey === "string" ? provider.apiKey : "none",
			models: ids.map((id) => discoveredModel(id, window, provider.compat, overrides[id])),
		} as Parameters<ExtensionAPI["registerProvider"]>[1]);
	}

	pi.on("session_start", async (event, ctx) => {
		for (const problem of problems) {
			if (ctx.hasUI) ctx.ui.notify(problem, "warning");
			else console.error(problem);
		}
		const current = ctx.model;
		// A new session starts on the project's endpoint; a resumed one keeps its model.
		const preferred = jail.preferred ? discovered.get(jail.preferred) : undefined;
		if ((event.reason === "startup" || event.reason === "new") && preferred?.length) {
			if (current?.provider === jail.preferred && preferred.includes(current.id)) return;
			const model = ctx.modelRegistry.find(jail.preferred as string, preferred[0]);
			if (model && (await pi.setModel(model))) return;
		}
		if (current && !discovered.has(current.provider)) return;
		if (current && discovered.get(current.provider)?.includes(current.id)) return;
		for (const [provider, ids] of discovered) {
			const model = ids.length > 0 ? ctx.modelRegistry.find(provider, ids[0]) : undefined;
			if (model && (await pi.setModel(model))) return;
		}
	});
}
