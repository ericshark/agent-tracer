import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import {
  CodeIcon,
  CoinIcon,
  FolderIcon,
  GaugeIcon,
  KeyIcon,
  ReplayIcon,
} from "../components/icons";
import { Layout } from "../components/Layout";
import {
  CopyButton,
  GhostButton,
  IconChip,
  Modal,
  PrimaryButton,
  Spinner,
  TextInput,
} from "../components/ui";
import { api } from "../lib/api";
import { formatTimeAgo } from "../lib/format";
import type {
  ApiKey,
  ApiKeyCreated,
  ApiKeyScope,
  Credential,
  ModelPrice,
  ScoreConfig,
  ScoreDataType,
} from "../lib/types";

const ALL_SCOPES: ApiKeyScope[] = ["ingest", "read", "write"];

function ErrorBanner({ message }: { message: string | null | undefined }) {
  if (!message) return null;
  return (
    <p
      role="alert"
      className="mt-3 rounded-lg border border-critical/40 bg-critical/10 px-3 py-2 text-xs text-critical"
    >
      {message}
    </p>
  );
}

export function SettingsPage() {
  const { projectId } = useParams<{ projectId: string }>();
  if (!projectId) return null;
  return (
    <Layout title="Settings">
      <div className="mx-auto flex max-w-4xl flex-col gap-5">
        <ProjectSettingsSection projectId={projectId} />
        <ApiKeysSection projectId={projectId} />
        <QuickstartSection />
        <CredentialsSection projectId={projectId} />
        <ModelPricesSection projectId={projectId} />
        <ScoreConfigsSection projectId={projectId} />
      </div>
    </Layout>
  );
}

function SectionTitle({ icon, children }: { icon: ReactNode; children: ReactNode }) {
  return (
    <h2 className="flex items-center gap-2.5">
      <IconChip>{icon}</IconChip>
      <span className="mono text-[14px] text-ink">{children}</span>
    </h2>
  );
}

/* ---------------------------------------------------------- Project settings */

function ProjectSettingsSection({ projectId }: { projectId: string }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.listProjects });
  const project = projects.data?.find((p) => p.id === projectId);

  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [savedNotice, setSavedNotice] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);

  useEffect(() => {
    if (project) {
      setName(project.name);
      setDescription(project.description ?? "");
    }
  }, [project?.id, project?.name, project?.description]);

  const update = useMutation({
    mutationFn: () =>
      api.updateProject(projectId, {
        name: name.trim(),
        description: description.trim(),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["projects"] });
      setSavedNotice(true);
      setTimeout(() => setSavedNotice(false), 2000);
    },
  });

  const remove = useMutation({
    mutationFn: () => api.deleteProject(projectId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["projects"] });
      navigate("/projects");
    },
  });

  return (
    <section className="card p-5">
      <SectionTitle icon={<FolderIcon size={14} />}>Project settings</SectionTitle>
      <p className="mt-2 text-xs text-ink-muted">
        Rename this project, update its description, or permanently delete it and all its data.
      </p>

      <form
        className="mt-4 flex flex-col gap-3"
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          if (name.trim()) update.mutate();
        }}
      >
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="flex flex-col gap-1 text-xs text-ink-muted">
            Project name
            <TextInput
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Project name"
              required
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-ink-muted">
            Description
            <TextInput
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Optional description"
            />
          </label>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <PrimaryButton type="submit" disabled={update.isPending || !name.trim()}>
            {update.isPending ? "Saving…" : "Save changes"}
          </PrimaryButton>
          {savedNotice && <span className="mono text-xs text-good">Saved ✓</span>}
          <GhostButton
            type="button"
            className="ml-auto !py-1.5 text-xs hover:!text-critical"
            onClick={() => {
              remove.reset();
              setConfirmDelete(true);
            }}
          >
            Delete project
          </GhostButton>
        </div>
      </form>

      <ErrorBanner message={update.isError ? (update.error as Error).message : null} />
      <ErrorBanner
        message={!confirmDelete && remove.isError ? (remove.error as Error).message : null}
      />

      {confirmDelete && (
        <Modal
          title="Delete project"
          onClose={() => {
            if (!remove.isPending) setConfirmDelete(false);
          }}
        >
          <p className="text-sm text-ink-secondary">
            Permanently delete project{" "}
            <span className="mono text-ink">{project?.name ?? projectId}</span> and all of its
            traces, API keys, datasets, evaluators, and experiments? This cannot be undone.
          </p>
          <ErrorBanner message={remove.isError ? (remove.error as Error).message : null} />
          <div className="mt-5 flex justify-end gap-2">
            <GhostButton
              type="button"
              disabled={remove.isPending}
              onClick={() => setConfirmDelete(false)}
            >
              Cancel
            </GhostButton>
            <PrimaryButton
              type="button"
              disabled={remove.isPending}
              onClick={() => remove.mutate()}
              className="!bg-critical !text-white hover:!bg-critical/90"
            >
              {remove.isPending ? "Deleting…" : "Delete project"}
            </PrimaryButton>
          </div>
        </Modal>
      )}
    </section>
  );
}

/* ------------------------------------------------------------------ API keys */

function ApiKeysSection({ projectId }: { projectId: string }) {
  const queryClient = useQueryClient();
  const keys = useQuery({
    queryKey: ["api-keys", projectId],
    queryFn: () => api.listApiKeys(projectId),
  });
  const [name, setName] = useState("");
  const [scopes, setScopes] = useState<ApiKeyScope[]>([...ALL_SCOPES]);
  const [createdKey, setCreatedKey] = useState<ApiKeyCreated | null>(null);
  const [confirmRevoke, setConfirmRevoke] = useState<ApiKey | null>(null);

  const toggleScope = (scope: ApiKeyScope) => {
    setScopes((prev) =>
      prev.includes(scope) ? prev.filter((s) => s !== scope) : [...prev, scope],
    );
  };

  const create = useMutation({
    mutationFn: () => api.createApiKey(projectId, name.trim() || "default", scopes),
    onSuccess: (key) => {
      setCreatedKey(key);
      setName("");
      setScopes([...ALL_SCOPES]);
      void queryClient.invalidateQueries({ queryKey: ["api-keys", projectId] });
    },
  });

  const revoke = useMutation({
    mutationFn: (keyId: string) => api.revokeApiKey(projectId, keyId),
    onSuccess: () => {
      setConfirmRevoke(null);
      void queryClient.invalidateQueries({ queryKey: ["api-keys", projectId] });
    },
  });

  return (
    <section className="card p-5">
      <SectionTitle icon={<KeyIcon size={14} />}>API keys</SectionTitle>
      <p className="mt-2 text-xs text-ink-muted">
        The SDK authenticates with a project API key. Keys are stored hashed — the full key is
        shown only once, at creation. Limit production services to <code className="mono">ingest</code>{" "}
        if they do not need read or write access.
      </p>

      <form
        className="mt-4 flex flex-col gap-3"
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          if (scopes.length > 0) create.mutate();
        }}
      >
        <div className="flex flex-wrap items-center gap-2">
          <TextInput
            placeholder="Key name (e.g. production)"
            aria-label="API key name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            className="w-full sm:w-64"
          />
          <PrimaryButton type="submit" disabled={create.isPending || scopes.length === 0}>
            {create.isPending ? "Generating…" : "Generate key"}
          </PrimaryButton>
        </div>
        <fieldset className="flex flex-wrap items-center gap-4 text-xs text-ink-secondary">
          <legend className="sr-only">API key scopes</legend>
          <span className="mono text-[11px] text-ink-muted">Scopes:</span>
          {ALL_SCOPES.map((scope) => (
            <label key={scope} className="mono flex cursor-pointer items-center gap-1.5">
              <input
                type="checkbox"
                checked={scopes.includes(scope)}
                onChange={() => toggleScope(scope)}
              />
              {scope}
            </label>
          ))}
          {scopes.length === 0 && (
            <span className="text-critical">Select at least one scope.</span>
          )}
        </fieldset>
      </form>

      <ErrorBanner message={create.isError ? (create.error as Error).message : null} />
      <ErrorBanner
        message={!confirmRevoke && revoke.isError ? (revoke.error as Error).message : null}
      />

      {keys.isLoading ? (
        <div className="mt-4">
          <Spinner />
        </div>
      ) : (
        <ul className="mt-4 flex flex-col gap-2">
          {(keys.data ?? []).map((key) => {
            const keyScopes = key.scopes && key.scopes.length > 0 ? key.scopes : ALL_SCOPES;
            return (
              <li
                key={key.id}
                className="flex flex-wrap items-center gap-2 rounded-lg border border-hairline bg-surface-2/50 px-3 py-2 text-sm"
              >
                <span className="mono text-[13px] text-ink">{key.name}</span>
                <span className="mono text-xs text-ink-muted">{key.key_prefix}…</span>
                <span className="flex flex-wrap items-center gap-1">
                  {keyScopes.map((scope) => (
                    <span
                      key={scope}
                      className="mono rounded border border-hairline bg-surface-1 px-1.5 py-0.5 text-[10px] text-ink-secondary"
                    >
                      {scope}
                    </span>
                  ))}
                </span>
                <span className="text-xs text-ink-muted">
                  created {formatTimeAgo(key.created_at)}
                  {key.last_used_at && ` · last used ${formatTimeAgo(key.last_used_at)}`}
                </span>
                {key.revoked_at ? (
                  <span className="ml-auto text-xs text-critical">revoked</span>
                ) : (
                  <GhostButton
                    className="ml-auto !px-2 !py-1 text-xs"
                    onClick={() => {
                      revoke.reset();
                      setConfirmRevoke(key);
                    }}
                  >
                    Revoke
                  </GhostButton>
                )}
              </li>
            );
          })}
          {(keys.data ?? []).length === 0 && (
            <p className="text-xs text-ink-muted">No keys yet.</p>
          )}
        </ul>
      )}

      {createdKey && (
        <Modal title="API key created" onClose={() => setCreatedKey(null)}>
          <p className="mb-3 text-xs text-ink-muted">
            Copy this key now — for security it will never be shown again.
          </p>
          <div className="flex items-center gap-2 rounded-lg border border-hairline bg-surface-2 px-3 py-2">
            <code className="mono min-w-0 flex-1 break-all text-xs">{createdKey.key}</code>
            <CopyButton text={createdKey.key} />
          </div>
        </Modal>
      )}

      {confirmRevoke && (
        <Modal
          title="Revoke API key"
          onClose={() => {
            if (!revoke.isPending) setConfirmRevoke(null);
          }}
        >
          <p className="text-sm text-ink-secondary">
            Revoke API key <span className="mono text-ink">{confirmRevoke.name}</span> (
            <span className="mono text-ink">{confirmRevoke.key_prefix}…</span>)? Any services
            using it will immediately lose access.
          </p>
          <ErrorBanner message={revoke.isError ? (revoke.error as Error).message : null} />
          <div className="mt-5 flex justify-end gap-2">
            <GhostButton
              type="button"
              disabled={revoke.isPending}
              onClick={() => setConfirmRevoke(null)}
            >
              Cancel
            </GhostButton>
            <PrimaryButton
              type="button"
              disabled={revoke.isPending}
              onClick={() => revoke.mutate(confirmRevoke.id)}
              className="!bg-critical !text-white hover:!bg-critical/90"
            >
              {revoke.isPending ? "Revoking…" : "Revoke key"}
            </PrimaryButton>
          </div>
        </Modal>
      )}
    </section>
  );
}

/* ---------------------------------------------------------------- quickstart */

type QuickstartTab = "python" | "typescript" | "otel";

const QUICKSTART_TABS: Array<{ id: QuickstartTab; label: string }> = [
  { id: "python", label: "Python" },
  { id: "typescript", label: "TypeScript" },
  { id: "otel", label: "OpenTelemetry" },
];

function buildSnippets(origin: string): Record<QuickstartTab, string> {
  const python = `pip install -e sdk

# Auto-instrument OpenAI / Anthropic / Google GenAI in one line:
from agent_tracer import AgentTracer

tracer = AgentTracer(
    api_key="at_…",                      # or AGENT_TRACER_API_KEY env var
    base_url="${origin}",   # or your API base URL if hosted separately
    redact=True,                         # scrub API keys, Bearer tokens, emails, SSNs, cards
)
tracer.instrument_openai()               # also: instrument_anthropic(), instrument_google_genai()

with tracer.trace("support-run", session_id="user-42"):
    with tracer.agent("router"):
        with tracer.llm(model="claude-opus-5", messages=msgs) as llm:
            reply = call_model(msgs)          # your existing code
            llm.set_output(reply)
            llm.set_usage(input_tokens=812, output_tokens=310)

        with tracer.tool("search", input={"q": "refund policy"}) as tool:
            tool.set_output(run_search())

# Decorate sync, async, or streaming generator functions:
@tracer.observe(kind="TOOL")
def lookup_order(order_id: str): ...`;

  const typescript = `npm install @agent-tracer/sdk   # or workspace package in sdk-ts/

import { AgentTracer } from "@agent-tracer/sdk";
import OpenAI from "openai";

const tracer = new AgentTracer({
  apiKey: process.env.AGENT_TRACER_API_KEY,
  baseUrl: "${origin}",
  redact: true,
});

const openai = new OpenAI();
tracer.instrumentOpenAI(openai); // also: tracer.instrumentAnthropic(anthropic)

await tracer.trace("support-run", { sessionId: "user-42" }, async () => {
  await tracer.agent("router", async () => {
    const reply = await openai.chat.completions.create({
      model: "gpt-4.1",
      messages: [{ role: "user", content: "Summarize my invoice" }],
    });
    return reply;
  });
});

await tracer.shutdown();`;

  const otel = `# Standard OTLP/HTTP endpoint — accepts Protobuf (default) and JSON, with optional gzip:
export OTEL_EXPORTER_OTLP_ENDPOINT=${origin}
export OTEL_EXPORTER_OTLP_HEADERS="Authorization=Bearer at_…"
export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf   # or http/json
export OTEL_EXPORTER_OTLP_COMPRESSION=gzip

# Automatically maps OTel GenAI (gen_ai.operation.name, gen_ai.usage.*, gen_ai.system),
# OpenInference (openinference.span.kind, llm.*), and resource.attributes
# (service.name, service.version, deployment.environment.name).`;

  return { python, typescript, otel };
}

function QuickstartSection() {
  const origin = typeof window !== "undefined" ? window.location.origin : "http://localhost:8000";
  const snippets = buildSnippets(origin);
  const [activeTab, setActiveTab] = useState<QuickstartTab>("python");
  const currentSnippet = snippets[activeTab];

  return (
    <section className="card p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <SectionTitle icon={<CodeIcon size={14} />}>Instrument your app</SectionTitle>
        <CopyButton text={currentSnippet} label="Copy snippet" />
      </div>
      <div
        role="tablist"
        aria-label="SDK quickstart languages"
        className="mt-3 flex flex-wrap items-center gap-1 border-b border-hairline pb-2"
      >
        {QUICKSTART_TABS.map((tab) => {
          const selected = activeTab === tab.id;
          return (
            <button
              key={tab.id}
              id={`quickstart-tab-${tab.id}`}
              type="button"
              role="tab"
              aria-selected={selected}
              aria-controls={`quickstart-panel-${tab.id}`}
              onClick={() => setActiveTab(tab.id)}
              className={`mono rounded-md px-2.5 py-1 text-xs transition-colors ${
                selected
                  ? "bg-accent/15 text-ink ring-1 ring-accent/40"
                  : "text-ink-muted hover:bg-surface-2 hover:text-ink"
              }`}
            >
              {tab.label}
            </button>
          );
        })}
      </div>
      <div
        id={`quickstart-panel-${activeTab}`}
        role="tabpanel"
        aria-labelledby={`quickstart-tab-${activeTab}`}
      >
        <pre className="mono panel-scroll mt-3 overflow-x-auto rounded-lg border border-hairline bg-page p-4 text-[12px] leading-relaxed text-ink-secondary">
          {currentSnippet}
        </pre>
      </div>
    </section>
  );
}

/* --------------------------------------------------------------- credentials */

function CredentialsSection({ projectId }: { projectId: string }) {
  const queryClient = useQueryClient();
  const credentials = useQuery({
    queryKey: ["credentials", projectId],
    queryFn: () => api.listCredentials(projectId),
  });
  const [provider, setProvider] = useState("anthropic");
  const [apiKey, setApiKey] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [confirmRemove, setConfirmRemove] = useState<Credential | null>(null);

  const save = useMutation({
    mutationFn: () =>
      api.putCredential(projectId, {
        provider,
        api_key: apiKey,
        base_url: baseUrl.trim() || null,
      }),
    onSuccess: () => {
      setApiKey("");
      setBaseUrl("");
      void queryClient.invalidateQueries({ queryKey: ["credentials", projectId] });
    },
  });

  const remove = useMutation({
    mutationFn: (p: string) => api.deleteCredential(projectId, p),
    onSuccess: () => {
      setConfirmRemove(null);
      void queryClient.invalidateQueries({ queryKey: ["credentials", projectId] });
    },
  });

  return (
    <section className="card p-5">
      <SectionTitle icon={<ReplayIcon size={14} />}>Model provider credentials</SectionTitle>
      <p className="mt-2 text-xs text-ink-muted">
        Optional model-provider keys used for <strong>Replay</strong>,{" "}
        <strong>LLM Judges</strong>, and <strong>Prompt Experiments</strong>. Encrypted at rest.
        Without a key, replays, judges, and experiments fall back to the offline simulator.
      </p>

      <form
        className="mt-4 flex flex-wrap items-end gap-2"
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        <label className="flex flex-col gap-1 text-xs text-ink-muted">
          Provider
          <select
            value={provider}
            onChange={(e) => {
              setProvider(e.target.value);
              save.reset();
            }}
            className="rounded-lg border border-hairline bg-surface-2 px-2 py-1.5 text-sm text-ink focus:border-accent/60"
          >
            <option value="anthropic">Anthropic</option>
            <option value="openai">OpenAI-compatible</option>
          </select>
        </label>
        <label className="flex flex-col gap-1 text-xs text-ink-muted">
          API key
          <TextInput
            type="password"
            value={apiKey}
            onChange={(e) => setApiKey(e.target.value)}
            placeholder="sk-…"
            className="w-full sm:w-64"
            required
          />
        </label>
        {provider === "openai" && (
          <label className="flex flex-col gap-1 text-xs text-ink-muted">
            Base URL (optional)
            <TextInput
              value={baseUrl}
              onChange={(e) => setBaseUrl(e.target.value)}
              placeholder="https://api.openai.com"
              className="w-full sm:w-64"
            />
          </label>
        )}
        <PrimaryButton type="submit" disabled={save.isPending || apiKey.length < 8}>
          {save.isPending ? "Saving…" : "Save"}
        </PrimaryButton>
      </form>

      <ErrorBanner message={save.isError ? (save.error as Error).message : null} />
      <ErrorBanner
        message={!confirmRemove && remove.isError ? (remove.error as Error).message : null}
      />

      {credentials.data && credentials.data.length > 0 && (
        <ul className="mt-4 flex flex-col gap-2">
          {credentials.data.map((cred) => (
            <li
              key={cred.provider}
              className="flex flex-wrap items-center gap-3 rounded-lg border border-hairline bg-surface-2/50 px-3 py-2 text-sm"
            >
              <span className="mono text-[13px] text-ink capitalize">{cred.provider}</span>
              <span className="mono text-xs text-ink-muted">{cred.masked_key}</span>
              {cred.base_url && (
                <span className="mono text-xs text-ink-muted">{cred.base_url}</span>
              )}
              <GhostButton
                className="ml-auto !px-2 !py-1 text-xs"
                onClick={() => {
                  remove.reset();
                  setConfirmRemove(cred);
                }}
              >
                Remove
              </GhostButton>
            </li>
          ))}
        </ul>
      )}

      {confirmRemove && (
        <Modal
          title="Remove provider credential"
          onClose={() => {
            if (!remove.isPending) setConfirmRemove(null);
          }}
        >
          <p className="text-sm text-ink-secondary">
            Remove the stored <span className="mono text-ink capitalize">{confirmRemove.provider}</span>{" "}
            API key? Future replays, LLM judges, and prompt experiments will fall back to the
            offline simulator until a new key is added.
          </p>
          <ErrorBanner message={remove.isError ? (remove.error as Error).message : null} />
          <div className="mt-5 flex justify-end gap-2">
            <GhostButton
              type="button"
              disabled={remove.isPending}
              onClick={() => setConfirmRemove(null)}
            >
              Cancel
            </GhostButton>
            <PrimaryButton
              type="button"
              disabled={remove.isPending}
              onClick={() => remove.mutate(confirmRemove.provider)}
              className="!bg-critical !text-white hover:!bg-critical/90"
            >
              {remove.isPending ? "Removing…" : "Remove credential"}
            </PrimaryButton>
          </div>
        </Modal>
      )}
    </section>
  );
}

/* ----------------------------------------------------- Model price overrides */

function ModelPricesSection({ projectId }: { projectId: string }) {
  const queryClient = useQueryClient();
  const prices = useQuery({
    queryKey: ["model-prices", projectId],
    queryFn: () => api.listModelPrices(projectId),
  });

  const [prefix, setPrefix] = useState("");
  const [inputPerMtok, setInputPerMtok] = useState("");
  const [outputPerMtok, setOutputPerMtok] = useState("");
  const [cacheReadPerMtok, setCacheReadPerMtok] = useState("");
  const [cacheWritePerMtok, setCacheWritePerMtok] = useState("");
  const [formError, setFormError] = useState<string | null>(null);

  const save = useMutation({
    mutationFn: () =>
      api.putModelPrice(projectId, {
        model_prefix: prefix.trim(),
        input_per_mtok: Number(inputPerMtok),
        output_per_mtok: Number(outputPerMtok),
        cache_read_per_mtok: cacheReadPerMtok.trim() !== "" ? Number(cacheReadPerMtok) : null,
        cache_write_per_mtok: cacheWritePerMtok.trim() !== "" ? Number(cacheWritePerMtok) : null,
      }),
    onSuccess: () => {
      setPrefix("");
      setInputPerMtok("");
      setOutputPerMtok("");
      setCacheReadPerMtok("");
      setCacheWritePerMtok("");
      setFormError(null);
      void queryClient.invalidateQueries({ queryKey: ["model-prices", projectId] });
    },
  });

  const remove = useMutation({
    mutationFn: (priceId: string) => api.deleteModelPrice(projectId, priceId),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["model-prices", projectId] }),
  });

  const loadForEdit = (p: ModelPrice) => {
    setPrefix(p.model_prefix);
    setInputPerMtok(String(p.input_per_mtok));
    setOutputPerMtok(String(p.output_per_mtok));
    setCacheReadPerMtok(p.cache_read_per_mtok != null ? String(p.cache_read_per_mtok) : "");
    setCacheWritePerMtok(p.cache_write_per_mtok != null ? String(p.cache_write_per_mtok) : "");
    setFormError(null);
  };

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    const inp = Number(inputPerMtok);
    const out = Number(outputPerMtok);
    if (!prefix.trim() || !Number.isFinite(inp) || inp < 0 || !Number.isFinite(out) || out < 0) {
      setFormError("Provide a model prefix and non-negative input/output prices per 1M tokens.");
      return;
    }
    setFormError(null);
    save.mutate();
  };

  return (
    <section className="card p-5">
      <SectionTitle icon={<CoinIcon size={14} />}>Model price overrides</SectionTitle>
      <p className="mt-2 text-xs text-ink-muted">
        Override USD per 1M tokens for custom or negotiated models (matched by model-name prefix).
        Applies to newly ingested spans.
      </p>

      <form className="mt-4 flex flex-col gap-3" onSubmit={handleSubmit}>
        <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-5">
          <label className="flex flex-col gap-1 text-xs text-ink-muted">
            Model prefix
            <TextInput
              value={prefix}
              onChange={(e) => setPrefix(e.target.value)}
              placeholder="e.g. gpt-5-custom"
              className="mono"
              required
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-ink-muted">
            Input ($ / 1M tok)
            <TextInput
              type="number"
              step="any"
              min="0"
              value={inputPerMtok}
              onChange={(e) => setInputPerMtok(e.target.value)}
              placeholder="2.50"
              className="mono"
              required
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-ink-muted">
            Output ($ / 1M tok)
            <TextInput
              type="number"
              step="any"
              min="0"
              value={outputPerMtok}
              onChange={(e) => setOutputPerMtok(e.target.value)}
              placeholder="10.00"
              className="mono"
              required
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-ink-muted">
            Cache read (opt.)
            <TextInput
              type="number"
              step="any"
              min="0"
              value={cacheReadPerMtok}
              onChange={(e) => setCacheReadPerMtok(e.target.value)}
              placeholder="0.25"
              className="mono"
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-ink-muted">
            Cache write (opt.)
            <TextInput
              type="number"
              step="any"
              min="0"
              value={cacheWritePerMtok}
              onChange={(e) => setCacheWritePerMtok(e.target.value)}
              placeholder="3.125"
              className="mono"
            />
          </label>
        </div>
        <div>
          <PrimaryButton
            type="submit"
            disabled={save.isPending || !prefix.trim() || inputPerMtok === "" || outputPerMtok === ""}
          >
            {save.isPending ? "Saving…" : "Save price override"}
          </PrimaryButton>
        </div>
      </form>

      <ErrorBanner
        message={
          formError ??
          (save.isError ? (save.error as Error).message : null) ??
          (remove.isError ? (remove.error as Error).message : null)
        }
      />

      {prices.isLoading ? (
        <div className="mt-4">
          <Spinner />
        </div>
      ) : (
        <ul className="mt-4 flex flex-col gap-2">
          {(prices.data ?? []).map((p) => (
            <li
              key={p.id}
              className="flex flex-wrap items-center gap-3 rounded-lg border border-hairline bg-surface-2/50 px-3 py-2 text-xs"
            >
              <span className="mono text-[13px] font-medium text-ink">{p.model_prefix}</span>
              <span className="mono text-ink-secondary tabular-nums">
                in ${p.input_per_mtok} / out ${p.output_per_mtok}
                {p.cache_read_per_mtok != null && ` · cache r $${p.cache_read_per_mtok}`}
                {p.cache_write_per_mtok != null && ` · cache w $${p.cache_write_per_mtok}`}
              </span>
              <div className="ml-auto flex items-center gap-1.5">
                <GhostButton
                  type="button"
                  className="!px-2 !py-1 text-xs"
                  onClick={() => loadForEdit(p)}
                >
                  Edit
                </GhostButton>
                <GhostButton
                  type="button"
                  className="!px-2 !py-1 text-xs hover:!text-critical"
                  disabled={remove.isPending}
                  onClick={() => remove.mutate(p.id)}
                >
                  Delete
                </GhostButton>
              </div>
            </li>
          ))}
          {(prices.data ?? []).length === 0 && (
            <p className="text-xs text-ink-muted">No custom model prices configured.</p>
          )}
        </ul>
      )}
    </section>
  );
}

/* ------------------------------------------------------------- Score configs */

function ScoreConfigsSection({ projectId }: { projectId: string }) {
  const queryClient = useQueryClient();
  const configs = useQuery({
    queryKey: ["score-configs", projectId],
    queryFn: () => api.listScoreConfigs(projectId),
  });

  const [name, setName] = useState("");
  const [dataType, setDataType] = useState<ScoreDataType>("numeric");
  const [minValue, setMinValue] = useState("");
  const [maxValue, setMaxValue] = useState("");
  const [categories, setCategories] = useState("");
  const [description, setDescription] = useState("");
  const [formError, setFormError] = useState<string | null>(null);

  const save = useMutation({
    mutationFn: () => {
      const parsedCategories =
        dataType === "categorical"
          ? categories
              .split(",")
              .map((c) => c.trim())
              .filter(Boolean)
          : null;
      return api.putScoreConfig(projectId, {
        name: name.trim(),
        data_type: dataType,
        min_value: dataType === "numeric" && minValue.trim() !== "" ? Number(minValue) : null,
        max_value: dataType === "numeric" && maxValue.trim() !== "" ? Number(maxValue) : null,
        categories: parsedCategories,
        description: description.trim() || null,
      });
    },
    onSuccess: () => {
      setName("");
      setDataType("numeric");
      setMinValue("");
      setMaxValue("");
      setCategories("");
      setDescription("");
      setFormError(null);
      void queryClient.invalidateQueries({ queryKey: ["score-configs", projectId] });
    },
  });

  const remove = useMutation({
    mutationFn: (configId: string) => api.deleteScoreConfig(projectId, configId),
    onSuccess: () =>
      void queryClient.invalidateQueries({ queryKey: ["score-configs", projectId] }),
  });

  const loadForEdit = (cfg: ScoreConfig) => {
    setName(cfg.name);
    setDataType(cfg.data_type);
    setMinValue(cfg.min_value != null ? String(cfg.min_value) : "");
    setMaxValue(cfg.max_value != null ? String(cfg.max_value) : "");
    setCategories(cfg.categories ? cfg.categories.join(", ") : "");
    setDescription(cfg.description ?? "");
    setFormError(null);
  };

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (!name.trim()) {
      setFormError("Score config name is required.");
      return;
    }
    if (dataType === "categorical") {
      const cats = categories
        .split(",")
        .map((c) => c.trim())
        .filter(Boolean);
      if (cats.length === 0) {
        setFormError("Provide at least one comma-separated category.");
        return;
      }
    }
    if (
      dataType === "numeric" &&
      minValue.trim() !== "" &&
      maxValue.trim() !== "" &&
      Number(minValue) > Number(maxValue)
    ) {
      setFormError("Min value cannot be greater than max value.");
      return;
    }
    setFormError(null);
    save.mutate();
  };

  return (
    <section className="card p-5">
      <SectionTitle icon={<GaugeIcon size={14} />}>Score configs</SectionTitle>
      <p className="mt-2 text-xs text-ink-muted">
        Define schemas for human annotations and scores. Configured scores render typed controls
        (dropdowns for categories, min/max validated inputs for numbers) in the span inspector.
      </p>

      <form className="mt-4 flex flex-col gap-3" onSubmit={handleSubmit}>
        <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
          <label className="flex flex-col gap-1 text-xs text-ink-muted">
            Score name
            <TextInput
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. tone or quality"
              className="mono"
              required
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-ink-muted">
            Data type
            <select
              value={dataType}
              onChange={(e) => setDataType(e.target.value as ScoreDataType)}
              className="rounded-lg border border-hairline bg-surface-2 px-2 py-1.5 text-sm text-ink focus:border-accent/60"
            >
              <option value="numeric">Numeric</option>
              <option value="boolean">Boolean</option>
              <option value="categorical">Categorical</option>
            </select>
          </label>
          {dataType === "numeric" && (
            <>
              <label className="flex flex-col gap-1 text-xs text-ink-muted">
                Min value (opt.)
                <TextInput
                  type="number"
                  step="any"
                  value={minValue}
                  onChange={(e) => setMinValue(e.target.value)}
                  placeholder="0"
                  className="mono"
                />
              </label>
              <label className="flex flex-col gap-1 text-xs text-ink-muted">
                Max value (opt.)
                <TextInput
                  type="number"
                  step="any"
                  value={maxValue}
                  onChange={(e) => setMaxValue(e.target.value)}
                  placeholder="1"
                  className="mono"
                />
              </label>
            </>
          )}
          {dataType === "categorical" && (
            <label className="flex flex-col gap-1 text-xs text-ink-muted sm:col-span-2">
              Categories (comma-separated)
              <TextInput
                value={categories}
                onChange={(e) => setCategories(e.target.value)}
                placeholder="friendly, formal, concise"
                className="mono"
                required
              />
            </label>
          )}
        </div>
        <div className="flex flex-wrap items-end gap-2">
          <label className="flex min-w-0 flex-1 flex-col gap-1 text-xs text-ink-muted">
            Description (optional)
            <TextInput
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Guidelines for annotators"
            />
          </label>
          <PrimaryButton type="submit" disabled={save.isPending || !name.trim()}>
            {save.isPending ? "Saving…" : "Save score config"}
          </PrimaryButton>
        </div>
      </form>

      <ErrorBanner
        message={
          formError ??
          (save.isError ? (save.error as Error).message : null) ??
          (remove.isError ? (remove.error as Error).message : null)
        }
      />

      {configs.isLoading ? (
        <div className="mt-4">
          <Spinner />
        </div>
      ) : (
        <ul className="mt-4 flex flex-col gap-2">
          {(configs.data ?? []).map((cfg) => (
            <li
              key={cfg.id}
              className="flex flex-wrap items-center gap-3 rounded-lg border border-hairline bg-surface-2/50 px-3 py-2 text-xs"
            >
              <span className="mono text-[13px] font-medium text-ink">{cfg.name}</span>
              <span className="mono rounded border border-hairline bg-surface-1 px-1.5 py-0.5 text-[10px] text-ink-secondary">
                {cfg.data_type}
              </span>
              {cfg.data_type === "numeric" &&
                (cfg.min_value != null || cfg.max_value != null) && (
                  <span className="mono text-ink-muted tabular-nums">
                    [{cfg.min_value ?? "−∞"}, {cfg.max_value ?? "∞"}]
                  </span>
                )}
              {cfg.data_type === "categorical" && cfg.categories && (
                <span className="mono text-ink-muted">{cfg.categories.join(" · ")}</span>
              )}
              {cfg.description && <span className="text-ink-secondary">{cfg.description}</span>}
              <div className="ml-auto flex items-center gap-1.5">
                <GhostButton
                  type="button"
                  className="!px-2 !py-1 text-xs"
                  onClick={() => loadForEdit(cfg)}
                >
                  Edit
                </GhostButton>
                <GhostButton
                  type="button"
                  className="!px-2 !py-1 text-xs hover:!text-critical"
                  disabled={remove.isPending}
                  onClick={() => remove.mutate(cfg.id)}
                >
                  Delete
                </GhostButton>
              </div>
            </li>
          ))}
          {(configs.data ?? []).length === 0 && (
            <p className="text-xs text-ink-muted">No score configs defined yet.</p>
          )}
        </ul>
      )}
    </section>
  );
}
