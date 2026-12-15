import { useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery } from "@tanstack/react-query";

import { PlusIcon } from "../components/icons";
import { MessageBubble } from "../components/JsonView";
import { Layout } from "../components/Layout";
import { GhostButton, PrimaryButton, TextInput } from "../components/ui";
import { api } from "../lib/api";
import { formatCost, formatDuration, formatTokens } from "../lib/format";
import {
  canEditRole,
  type PlaygroundModelResult,
  type ProviderName,
} from "../lib/types";

interface TargetSlot {
  id: string;
  provider: "" | ProviderName;
  model: string;
  temperature: string;
}

interface MessageSlot {
  id: string;
  role: "user" | "assistant";
  content: string;
}

const VAR_REGEX = /\{\{\s*([a-zA-Z0-9_.-]+)\s*\}\}/g;

function extractVariables(system: string, messages: MessageSlot[]): string[] {
  const found = new Set<string>();
  const scan = (text: string) => {
    for (const match of text.matchAll(VAR_REGEX)) {
      if (match[1]) found.add(match[1]);
    }
  };
  scan(system);
  for (const m of messages) scan(m.content);
  return Array.from(found);
}

export function PlaygroundPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const navigate = useNavigate();

  const projects = useQuery({ queryKey: ["projects"], queryFn: api.listProjects });
  const project = projects.data?.find((p) => p.id === projectId);
  const editable = canEditRole(project?.my_role);

  const [system, setSystem] = useState(
    "You are a concise, accurate travel concierge. Outline clear options.",
  );
  const [messages, setMessages] = useState<MessageSlot[]>([
    {
      id: "m1",
      role: "user",
      content: "Plan a 3-day itinerary for {{destination}} with a {{budget}} budget.",
    },
  ]);
  const [variables, setVariables] = useState<Record<string, string>>({
    destination: "Kyoto",
    budget: "mid-range",
  });
  const [promptName, setPromptName] = useState("");
  const [promptRevision, setPromptRevision] = useState("");
  const [maxTokens, setMaxTokens] = useState("1024");
  const [targets, setTargets] = useState<TargetSlot[]>([
    { id: "t1", provider: "", model: "claude-sonnet-5", temperature: "" },
    { id: "t2", provider: "", model: "gemini-2.5-flash", temperature: "" },
  ]);
  const [results, setResults] = useState<PlaygroundModelResult[]>([]);

  const detectedVars = useMemo(() => extractVariables(system, messages), [system, messages]);

  const run = useMutation({
    mutationFn: () =>
      api.runPlayground(projectId!, {
        system: system.trim() || undefined,
        messages: messages.map((m) => ({ role: m.role, content: m.content })),
        variables: detectedVars.length
          ? Object.fromEntries(detectedVars.map((k) => [k, variables[k] ?? ""]))
          : undefined,
        max_tokens: Number(maxTokens) || 1024,
        targets: targets.map((t) => {
          const temp = t.temperature.trim() !== "" ? Number(t.temperature) : undefined;
          return {
            model: t.model.trim() || "claude-sonnet-5",
            provider: t.provider || null,
            params: temp !== undefined && Number.isFinite(temp) ? { temperature: temp } : undefined,
          };
        }),
      }),
    onSuccess: (res) => setResults(res.results),
  });

  const addMessage = () =>
    setMessages((prev) => [
      ...prev,
      { id: `m-${Date.now()}`, role: "user", content: "" },
    ]);

  const addTarget = () => {
    if (targets.length >= 3) return;
    setTargets((prev) => [
      ...prev,
      { id: `t-${Date.now()}`, provider: "", model: "gpt-4.1-mini", temperature: "" },
    ]);
  };

  const saveAsExperiment = () => {
    const firstUser = messages.find((m) => m.role === "user")?.content ?? "{{input}}";
    navigate(`/projects/${projectId}/experiments`, {
      state: {
        prefillExperiment: {
          model: targets[0]?.model || "claude-sonnet-5",
          system,
          prompt: firstUser,
          promptName: promptName.trim() || undefined,
          promptRevision: promptRevision.trim() || undefined,
        },
      },
    });
  };

  return (
    <Layout
      title="Playground"
      actions={
        <div className="flex items-center gap-2">
          {editable && (
            <GhostButton type="button" onClick={saveAsExperiment} className="!py-1 text-xs">
              Save as Experiment
            </GhostButton>
          )}
          <PrimaryButton
            type="button"
            disabled={!editable || run.isPending || targets.length === 0 || messages.length === 0}
            onClick={() => run.mutate()}
            className="!py-1 text-xs"
          >
            {run.isPending
              ? "Running…"
              : `▶ Run across ${targets.length} model${targets.length === 1 ? "" : "s"}`}
          </PrimaryButton>
        </div>
      }
    >
      {!editable && (
        <p className="mb-4 rounded-lg border border-hairline bg-surface-1 px-3 py-2 text-xs text-ink-muted">
          You have read-only viewer access to this project. Ask an admin to upgrade your role to run
          the playground.
        </p>
      )}

      <div className="grid grid-cols-[minmax(0,1fr)] gap-5 xl:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
        {/* Left column: Prompt & Variables */}
        <div className="flex min-w-0 flex-col gap-4">
          <section className="card p-4">
            <div className="mb-2 flex items-center justify-between gap-2">
              <h2 className="mono text-xs font-medium tracking-wider text-ink-secondary uppercase">
                System prompt
              </h2>
              <label className="flex items-center gap-1.5 text-xs text-ink-muted">
                Max tokens
                <TextInput
                  aria-label="Max tokens"
                  value={maxTokens}
                  onChange={(e) => setMaxTokens(e.target.value)}
                  className="mono !w-20 !py-1 text-xs"
                />
              </label>
            </div>
            <textarea
              rows={3}
              aria-label="System prompt"
              value={system}
              onChange={(e) => setSystem(e.target.value)}
              className="mono w-full rounded-lg border border-hairline bg-page p-2.5 text-xs text-ink focus:border-accent/60 focus:outline-none"
            />
            <div className="mt-2.5 grid gap-2 sm:grid-cols-2">
              <label className="flex flex-col gap-1 text-[11px] text-ink-muted">
                Prompt name (optional)
                <TextInput
                  aria-label="Prompt name"
                  value={promptName}
                  onChange={(e) => setPromptName(e.target.value)}
                  placeholder="e.g. travel-concierge"
                  className="mono !py-1 !text-xs"
                />
              </label>
              <label className="flex flex-col gap-1 text-[11px] text-ink-muted">
                Prompt revision (optional)
                <TextInput
                  aria-label="Prompt revision"
                  value={promptRevision}
                  onChange={(e) => setPromptRevision(e.target.value)}
                  placeholder="e.g. v2 or git sha"
                  className="mono !py-1 !text-xs"
                />
              </label>
            </div>
          </section>

          <section className="card p-4">
            <div className="mb-3 flex items-center justify-between">
              <h2 className="mono text-xs font-medium tracking-wider text-ink-secondary uppercase">
                Messages
              </h2>
              <GhostButton type="button" onClick={addMessage} className="!px-2 !py-1 text-xs">
                <PlusIcon size={13} />
                Add message
              </GhostButton>
            </div>
            <div className="flex flex-col gap-3">
              {messages.map((msg, idx) => (
                <div key={msg.id} className="rounded-lg border border-hairline bg-page p-2.5">
                  <div className="mb-2 flex items-center justify-between gap-2">
                    <select
                      aria-label={`Message ${idx + 1} role`}
                      value={msg.role}
                      onChange={(e) =>
                        setMessages((prev) =>
                          prev.map((m) =>
                            m.id === msg.id
                              ? { ...m, role: e.target.value as "user" | "assistant" }
                              : m,
                          ),
                        )
                      }
                      className="mono rounded border border-hairline bg-surface-2 px-2 py-0.5 text-xs text-ink"
                    >
                      <option value="user">user</option>
                      <option value="assistant">assistant</option>
                    </select>
                    {messages.length > 1 && (
                      <button
                        type="button"
                        aria-label={`Remove message ${idx + 1}`}
                        onClick={() =>
                          setMessages((prev) => prev.filter((m) => m.id !== msg.id))
                        }
                        className="text-xs text-ink-muted hover:text-critical"
                      >
                        Remove
                      </button>
                    )}
                  </div>
                  <textarea
                    rows={3}
                    aria-label={`Message ${idx + 1} content`}
                    value={msg.content}
                    onChange={(e) =>
                      setMessages((prev) =>
                        prev.map((m) =>
                          m.id === msg.id ? { ...m, content: e.target.value } : m,
                        ),
                      )
                    }
                    placeholder="Use {{variable}} placeholders to parameterize prompts…"
                    className="mono w-full bg-transparent text-xs text-ink placeholder:text-ink-muted focus:outline-none"
                  />
                </div>
              ))}
            </div>
          </section>

          {detectedVars.length > 0 && (
            <section className="card p-4">
              <h2 className="mono mb-2 text-xs font-medium tracking-wider text-ink-secondary uppercase">
                Template variables
              </h2>
              <div className="grid gap-2.5 sm:grid-cols-2">
                {detectedVars.map((name) => (
                  <label key={name} className="flex flex-col gap-1 text-xs text-ink-muted">
                    <span className="mono text-ink-secondary">{`{{${name}}}`}</span>
                    <TextInput
                      value={variables[name] ?? ""}
                      onChange={(e) =>
                        setVariables((prev) => ({ ...prev, [name]: e.target.value }))
                      }
                      placeholder={`Value for ${name}`}
                      className="mono text-xs"
                    />
                  </label>
                ))}
              </div>
            </section>
          )}
        </div>

        {/* Right column: Models & Side-by-Side Outputs */}
        <div className="flex min-w-0 flex-col gap-4">
          <section className="card p-4">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="mono text-xs font-medium tracking-wider text-ink-secondary uppercase">
                  Model targets (1–3)
                </h2>
                <p className="mt-0.5 text-[11px] text-ink-muted">
                  Without a provider key in{" "}
                  <Link
                    to={`/projects/${projectId}/settings`}
                    className="text-accent hover:underline"
                  >
                    Settings
                  </Link>
                  , Auto uses the offline simulator.
                </p>
              </div>
              {targets.length < 3 && (
                <GhostButton type="button" onClick={addTarget} className="!px-2 !py-1 text-xs">
                  <PlusIcon size={13} />
                  Add model
                </GhostButton>
              )}
            </div>

            <div className="flex flex-col gap-2.5">
              {targets.map((target, idx) => (
                <div
                  key={target.id}
                  className="grid grid-cols-[minmax(0,1fr)] gap-2 rounded-lg border border-hairline bg-surface-2/40 p-2.5 sm:grid-cols-[140px_minmax(0,1fr)_88px_auto]"
                >
                  <select
                    aria-label={`Model ${idx + 1} provider`}
                    value={target.provider}
                    onChange={(e) =>
                      setTargets((prev) =>
                        prev.map((t) =>
                          t.id === target.id
                            ? { ...t, provider: e.target.value as "" | ProviderName }
                            : t,
                        ),
                      )
                    }
                    className="rounded-lg border border-hairline bg-surface-2 px-2 py-1.5 text-xs text-ink"
                  >
                    <option value="">Auto</option>
                    <option value="simulation">Simulation</option>
                    <option value="anthropic">Anthropic</option>
                    <option value="openai">OpenAI-compat</option>
                    <option value="gemini">Google Gemini</option>
                  </select>
                  <TextInput
                    aria-label={`Model ${idx + 1} name`}
                    value={target.model}
                    onChange={(e) =>
                      setTargets((prev) =>
                        prev.map((t) => (t.id === target.id ? { ...t, model: e.target.value } : t)),
                      )
                    }
                    placeholder="claude-sonnet-5 / gemini-2.5-flash / gpt-4.1"
                    className="mono text-xs"
                  />
                  <TextInput
                    aria-label={`Model ${idx + 1} temperature`}
                    value={target.temperature}
                    onChange={(e) =>
                      setTargets((prev) =>
                        prev.map((t) =>
                          t.id === target.id ? { ...t, temperature: e.target.value } : t,
                        ),
                      )
                    }
                    placeholder="temp"
                    className="mono text-xs"
                  />
                  {targets.length > 1 ? (
                    <button
                      type="button"
                      aria-label={`Remove model ${idx + 1}`}
                      onClick={() => setTargets((prev) => prev.filter((t) => t.id !== target.id))}
                      className="px-2 text-xs text-ink-muted hover:text-critical"
                    >
                      ✕
                    </button>
                  ) : (
                    <span />
                  )}
                </div>
              ))}
            </div>

            {run.isError && (
              <p
                role="alert"
                className="mt-3 rounded-lg border border-critical/40 bg-critical/10 px-3 py-2 text-xs text-critical"
              >
                {(run.error as Error).message}
              </p>
            )}
          </section>

          {results.length > 0 ? (
            <div
              className={`grid grid-cols-[minmax(0,1fr)] gap-4 ${
                results.length === 2 ? "lg:grid-cols-2" : results.length >= 3 ? "lg:grid-cols-3" : ""
              }`}
            >
              {results.map((res, idx) => (
                <article key={`${res.model}-${idx}`} className="card flex min-w-0 flex-col p-4">
                  <div className="mb-2 flex flex-wrap items-center gap-2 border-b border-hairline pb-2">
                    <span className="mono truncate text-xs font-medium text-ink">{res.model}</span>
                    <span className="mono rounded bg-surface-2 px-1.5 py-0.5 text-[10px] text-ink-muted">
                      {res.provider}
                    </span>
                    <span
                      className={`ml-auto text-xs font-medium ${
                        res.status === "ok" ? "text-good" : "text-critical"
                      }`}
                    >
                      {res.status === "ok" ? "✓ ok" : "✕ error"}
                    </span>
                  </div>
                  <div className="mono mb-3 flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-ink-muted tabular-nums">
                    <span>{formatDuration(res.latency_ms)}</span>
                    {res.input_tokens !== null && (
                      <span>
                        {formatTokens(res.input_tokens)} → {formatTokens(res.output_tokens)} tok
                      </span>
                    )}
                    {res.cost_usd !== null && <span>{formatCost(res.cost_usd)}</span>}
                  </div>
                  <div className="min-w-0 flex-1">
                    {res.status === "ok" && res.output ? (
                      <MessageBubble
                        role={res.output.role ?? "assistant"}
                        content={res.output.content}
                      />
                    ) : (
                      <p className="mono whitespace-pre-wrap text-xs text-critical">
                        {res.error_message}
                      </p>
                    )}
                  </div>
                </article>
              ))}
            </div>
          ) : (
            <div className="card grid min-h-[220px] place-items-center p-6 text-center text-xs text-ink-muted">
              Click <strong className="text-ink">Run across {targets.length} models</strong> to
              compare latency, token usage, cost, and outputs side by side.
            </div>
          )}
        </div>
      </div>
    </Layout>
  );
}
