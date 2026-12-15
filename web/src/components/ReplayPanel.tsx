import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router-dom";

import { api, ApiError } from "../lib/api";
import { formatCost, formatDuration, formatTimeAgo, formatTokens } from "../lib/format";
import { extractSpanPrompt } from "../lib/spanTree";
import {
  canEditRole,
  type PlaygroundModelResult,
  type ProviderName,
  type Replay,
  type Span,
} from "../lib/types";
import { asChatInput, MessageBubble } from "./JsonView";
import { GhostButton, PrimaryButton, Spinner, TextInput } from "./ui";

interface CompareSlot {
  id: string;
  provider: "" | ProviderName;
  model: string;
}

export function ReplayPanel({ span, projectId }: { span: Span; projectId: string }) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.listProjects });
  const project = projects.data?.find((p) => p.id === projectId);
  const editable = canEditRole(project?.my_role);

  const replays = useQuery({
    queryKey: ["replays", span.id],
    queryFn: () => api.listReplays(span.id),
  });

  const chat = useMemo(() => asChatInput(span.input), [span.input]);
  const [mode, setMode] = useState<"single" | "compare">("single");
  const [editing, setEditing] = useState(false);
  const [provider, setProvider] = useState<string>("");
  const [model, setModel] = useState(span.model ?? "");
  const [messagesText, setMessagesText] = useState(() =>
    JSON.stringify(chat?.messages ?? [{ role: "user", content: "" }], null, 2),
  );
  const [system, setSystem] = useState(chat?.system ?? "");
  const [maxTokens, setMaxTokens] = useState("1024");
  const [jsonError, setJsonError] = useState<string | null>(null);

  const [compareTargets, setCompareTargets] = useState<CompareSlot[]>([
    { id: "c1", provider: "", model: span.model ?? "claude-sonnet-5" },
    { id: "c2", provider: "", model: "gemini-2.5-flash" },
  ]);
  const [compareResults, setCompareResults] = useState<PlaygroundModelResult[]>([]);

  const parseMessages = (): Array<{ role: string; content: unknown }> => {
    if (!editing && chat?.messages) {
      return chat.messages.map((m) => ({ role: m.role ?? "user", content: m.content ?? "" }));
    }
    const parsed = JSON.parse(messagesText);
    if (!Array.isArray(parsed)) throw new Error("messages must be a JSON array");
    return parsed;
  };

  const runReplay = useMutation({
    mutationFn: async () => {
      let payload: Parameters<typeof api.createReplay>[1] = {};
      if (editing) {
        let messages: Array<{ role: string; content: unknown }>;
        try {
          messages = parseMessages();
        } catch (error) {
          setJsonError(error instanceof Error ? error.message : "Invalid JSON");
          throw error;
        }
        payload = {
          messages,
          model: model || undefined,
          system: system || undefined,
          params: { max_tokens: Number(maxTokens) || 1024 },
        };
      }
      if (provider) payload.provider = provider;
      setJsonError(null);
      return api.createReplay(span.id, payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["replays", span.id] });
    },
  });

  const runCompare = useMutation({
    mutationFn: async () => {
      let messages: Array<{ role: string; content: unknown }>;
      try {
        messages = parseMessages();
      } catch (error) {
        setJsonError(error instanceof Error ? error.message : "Invalid JSON");
        throw error;
      }
      setJsonError(null);
      return api.runPlayground(projectId, {
        system: (editing ? system : chat?.system) || undefined,
        messages,
        max_tokens: Number(maxTokens) || 1024,
        targets: compareTargets.map((t) => ({
          model: t.model.trim() || "claude-sonnet-5",
          provider: t.provider || null,
        })),
      });
    },
    onSuccess: (res) => setCompareResults(res.results),
  });

  const promoteToExperiment = () => {
    let promptText = "{{input}}";
    try {
      const msgs = parseMessages();
      const firstUser = msgs.find((m) => m.role === "user");
      if (firstUser && typeof firstUser.content === "string") {
        promptText = firstUser.content;
      }
    } catch {
      /* fallback */
    }
    const promptInfo = extractSpanPrompt(span.attributes);
    navigate(`/projects/${projectId}/experiments`, {
      state: {
        prefillExperiment: {
          model: model || span.model || "claude-sonnet-5",
          system: editing ? system : (chat?.system ?? ""),
          prompt: promptText,
          promptName: promptInfo.name ?? undefined,
          promptRevision: promptInfo.revision ?? undefined,
        },
      },
    });
  };

  const activeError =
    runReplay.error instanceof ApiError
      ? runReplay.error.message
      : runCompare.error instanceof ApiError
        ? runCompare.error.message
        : jsonError;

  return (
    <div className="flex flex-col gap-4">
      <div className="rounded-lg border border-hairline bg-surface-2/50 px-3 py-2 text-xs text-ink-muted">
        Replays re-run <em>only this model call</em> with the recorded (or edited) input — no
        tools execute, and the original trace is never modified. Without a provider key (
        <Link className="text-accent hover:underline" to={`/projects/${projectId}/settings`}>
          Settings → Replay credentials
        </Link>
        ) the built-in simulator responds instead.
      </div>

      {/* Mode toggle + Promote to Experiment */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div
          role="tablist"
          aria-label="Replay mode"
          className="inline-flex rounded-lg border border-hairline bg-surface-1 p-0.5 text-xs"
        >
          {(
            [
              ["single", "Single replay"],
              ["compare", "Side-by-side compare"],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={mode === id}
              onClick={() => setMode(id)}
              className={`mono rounded-md px-2.5 py-1 text-[11px] transition-colors ${
                mode === id ? "bg-surface-2 text-ink" : "text-ink-muted hover:text-ink"
              }`}
            >
              {label}
            </button>
          ))}
        </div>
        {editable && (
          <GhostButton type="button" onClick={promoteToExperiment} className="!py-1 text-xs">
            Promote to Experiment
          </GhostButton>
        )}
      </div>

      {mode === "single" ? (
        <div className="flex flex-wrap items-end gap-2">
          <label className="flex flex-col gap-1 text-xs text-ink-muted">
            Provider
            <select
              value={provider}
              onChange={(event) => setProvider(event.target.value)}
              className="rounded-lg border border-hairline bg-surface-2 px-2 py-1.5 text-sm text-ink"
            >
              <option value="">Auto</option>
              <option value="simulation">Simulation (offline)</option>
              <option value="anthropic">Anthropic</option>
              <option value="openai">OpenAI-compatible</option>
              <option value="gemini">Google Gemini</option>
            </select>
          </label>
          <GhostButton onClick={() => setEditing(!editing)}>
            {editing ? "Use recorded input" : "Edit input"}
          </GhostButton>
          <PrimaryButton
            onClick={() => runReplay.mutate()}
            disabled={!editable || runReplay.isPending}
          >
            {runReplay.isPending ? "Replaying…" : "▶ Replay step"}
          </PrimaryButton>
        </div>
      ) : (
        <div className="flex flex-col gap-2">
          {compareTargets.map((slot, idx) => (
            <div key={slot.id} className="flex flex-wrap items-center gap-2">
              <select
                aria-label={`Compare model ${idx + 1} provider`}
                value={slot.provider}
                onChange={(e) =>
                  setCompareTargets((prev) =>
                    prev.map((s) =>
                      s.id === slot.id
                        ? { ...s, provider: e.target.value as "" | ProviderName }
                        : s,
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
                aria-label={`Compare model ${idx + 1} name`}
                value={slot.model}
                onChange={(e) =>
                  setCompareTargets((prev) =>
                    prev.map((s) => (s.id === slot.id ? { ...s, model: e.target.value } : s)),
                  )
                }
                className="mono min-w-0 flex-1 text-xs"
              />
              {compareTargets.length > 2 && (
                <button
                  type="button"
                  aria-label={`Remove compare model ${idx + 1}`}
                  onClick={() =>
                    setCompareTargets((prev) => prev.filter((s) => s.id !== slot.id))
                  }
                  className="text-xs text-ink-muted hover:text-critical"
                >
                  ✕
                </button>
              )}
            </div>
          ))}
          <div className="flex flex-wrap items-center gap-2">
            {compareTargets.length < 3 && (
              <GhostButton
                type="button"
                className="!py-1 text-xs"
                onClick={() =>
                  setCompareTargets((prev) => [
                    ...prev,
                    { id: `c-${Date.now()}`, provider: "", model: "gpt-4.1-mini" },
                  ])
                }
              >
                + Add 3rd model
              </GhostButton>
            )}
            <GhostButton type="button" className="!py-1 text-xs" onClick={() => setEditing(!editing)}>
              {editing ? "Hide input editor" : "Edit input"}
            </GhostButton>
            <PrimaryButton
              type="button"
              className="!py-1 text-xs"
              disabled={!editable || runCompare.isPending}
              onClick={() => runCompare.mutate()}
            >
              {runCompare.isPending
                ? "Comparing…"
                : `▶ Compare ${compareTargets.length} models`}
            </PrimaryButton>
          </div>
        </div>
      )}

      {editing && (
        <div className="flex flex-col gap-2">
          <div className="flex gap-2">
            <label className="flex flex-1 flex-col gap-1 text-xs text-ink-muted">
              Model
              <TextInput value={model} onChange={(e) => setModel(e.target.value)} />
            </label>
            <label className="flex w-28 flex-col gap-1 text-xs text-ink-muted">
              Max tokens
              <TextInput value={maxTokens} onChange={(e) => setMaxTokens(e.target.value)} />
            </label>
          </div>
          <label className="flex flex-col gap-1 text-xs text-ink-muted">
            System prompt
            <textarea
              value={system}
              onChange={(e) => setSystem(e.target.value)}
              rows={2}
              className="mono rounded-lg border border-hairline bg-surface-2 px-3 py-2 text-xs text-ink"
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-ink-muted">
            Messages (JSON)
            <textarea
              value={messagesText}
              onChange={(e) => setMessagesText(e.target.value)}
              rows={8}
              spellCheck={false}
              className="mono rounded-lg border border-hairline bg-surface-2 px-3 py-2 text-xs text-ink"
            />
          </label>
        </div>
      )}

      {activeError && (
        <p className="rounded-lg border border-critical/40 bg-critical/10 px-3 py-2 text-xs text-critical">
          {activeError}
        </p>
      )}

      {mode === "compare" && compareResults.length > 0 && (
        <div className="grid grid-cols-[minmax(0,1fr)] gap-3 md:grid-cols-2">
          {compareResults.map((res, idx) => (
            <div key={`${res.model}-${idx}`} className="rounded-lg border border-hairline p-3">
              <div className="mb-2 flex flex-wrap items-center gap-2 text-xs text-ink-muted">
                <span
                  className={`font-medium ${res.status === "ok" ? "text-good" : "text-critical"}`}
                >
                  {res.status === "ok" ? "✓ ok" : "✕ failed"}
                </span>
                <span className="mono text-ink">{res.model}</span>
                <span>via {res.provider}</span>
              </div>
              <div className="mono mb-2 flex flex-wrap gap-x-3 text-[11px] text-ink-muted tabular-nums">
                <span>{formatDuration(res.latency_ms)}</span>
                {res.input_tokens !== null && (
                  <span>
                    {formatTokens(res.input_tokens)} → {formatTokens(res.output_tokens)} tok
                  </span>
                )}
                {res.cost_usd !== null && <span>{formatCost(res.cost_usd)}</span>}
              </div>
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
          ))}
        </div>
      )}

      {mode === "single" &&
        (replays.isLoading ? (
          <Spinner label="Loading replays…" />
        ) : (
          <div className="flex flex-col gap-3">
            {(replays.data ?? []).map((replay) => (
              <ReplayResult key={replay.id} replay={replay} />
            ))}
            {(replays.data ?? []).length === 0 && (
              <p className="text-xs text-ink-muted">
                No replays yet — run one to compare fresh output against the recorded step.
              </p>
            )}
          </div>
        ))}
    </div>
  );
}

function ReplayResult({ replay }: { replay: Replay }) {
  return (
    <div className="rounded-lg border border-hairline p-3">
      <div className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-ink-muted">
        <span
          className={`font-medium ${replay.status === "ok" ? "text-good" : "text-critical"}`}
        >
          {replay.status === "ok" ? "✓ completed" : "✕ failed"}
        </span>
        <span className="mono">{replay.model}</span>
        <span>
          via {replay.provider}
          {replay.output?.simulated ? " (simulated)" : ""}
        </span>
        <span className="tabular-nums">{formatDuration(replay.latency_ms)}</span>
        {replay.input_tokens !== null && (
          <span className="tabular-nums">
            {formatTokens(replay.input_tokens)} → {formatTokens(replay.output_tokens)} tok
          </span>
        )}
        {replay.cost_usd !== null && (
          <span className="tabular-nums">{formatCost(replay.cost_usd)}</span>
        )}
        <span className="ml-auto">{formatTimeAgo(replay.created_at)}</span>
      </div>
      {replay.status === "ok" && replay.output ? (
        <MessageBubble role={replay.output.role ?? "assistant"} content={replay.output.content} />
      ) : (
        <p className="mono whitespace-pre-wrap text-xs text-critical">{replay.error_message}</p>
      )}
    </div>
  );
}
