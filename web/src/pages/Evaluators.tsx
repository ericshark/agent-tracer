import { useEffect, useMemo, useState } from "react";
import { useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { PlusIcon } from "../components/icons";
import { Layout } from "../components/Layout";
import { ClaimBreakdown, scoreTone } from "../components/Scores";
import {
  EmptyState,
  GhostButton,
  Modal,
  PrimaryButton,
  Spinner,
  TextInput,
} from "../components/ui";
import { api } from "../lib/api";
import { formatScore } from "../lib/format";
import {
  canAdminRole,
  canEditRole,
  type EvalResult,
  type Evaluator,
  type EvaluatorTemplate,
  type OnlineEvalRule,
  type TemplateParam,
} from "../lib/types";

const KIND_LABEL: Record<EvaluatorTemplate["kind"], string> = {
  code: "Deterministic",
  trajectory: "Trajectory",
  llm_judge: "LLM judge",
};

/** Text-field value → the typed value the API expects. Blank means "not set". */
function parseParam(param: TemplateParam, raw: string): unknown {
  const text = raw.trim();
  if (text === "") return undefined;
  if (param.type === "number") return Number(text);
  if (param.type === "string_list") {
    return text
      .split(",")
      .map((part) => part.trim())
      .filter(Boolean);
  }
  if (param.type === "json") return JSON.parse(text);
  return raw;
}

/** Existing saved config → initial text/flag state for edit mode. */
function configToFormState(
  template: EvaluatorTemplate | undefined,
  config: Record<string, unknown> | undefined,
): { values: Record<string, string>; flags: Record<string, boolean> } {
  const values: Record<string, string> = {};
  const flags: Record<string, boolean> = {};
  if (!template || !config) return { values, flags };

  for (const param of template.params) {
    if (!(param.name in config)) continue;
    const val = config[param.name];
    if (val === undefined || val === null) continue;
    if (param.type === "boolean") {
      flags[param.name] = Boolean(val);
    } else if (param.type === "string_list" && Array.isArray(val)) {
      values[param.name] = val.join(", ");
    } else if (param.type === "json") {
      values[param.name] = typeof val === "string" ? val : JSON.stringify(val, null, 2);
    } else {
      values[param.name] = String(val);
    }
  }
  return { values, flags };
}

function EvaluatorModal({
  projectId,
  templates,
  editing,
  onClose,
}: {
  projectId: string;
  templates: EvaluatorTemplate[];
  editing?: Evaluator | null;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const initialTemplateKey = editing?.template ?? templates[0]?.key ?? "";
  const initialTemplate = templates.find((t) => t.key === initialTemplateKey);
  const initialForm = useMemo(
    () => configToFormState(initialTemplate, editing?.config),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );

  const [templateKey, setTemplateKey] = useState(initialTemplateKey);
  const [name, setName] = useState(editing?.name ?? "");
  const [values, setValues] = useState<Record<string, string>>(initialForm.values);
  const [flags, setFlags] = useState<Record<string, boolean>>(initialForm.flags);
  const [formError, setFormError] = useState<string | null>(null);

  // Dry-run state
  const [tracePk, setTracePk] = useState("");
  const [expected, setExpected] = useState("");
  const [dryRunResult, setDryRunResult] = useState<EvalResult | null>(null);

  const template = templates.find((t) => t.key === templateKey);

  const recentTraces = useQuery({
    queryKey: ["traces", projectId, "dry-run-picker"],
    queryFn: () => api.listTraces(projectId, { limit: 25 }),
  });

  useEffect(() => {
    if (!tracePk && recentTraces.data?.items.length) {
      setTracePk(recentTraces.data.items[0].id);
    }
  }, [tracePk, recentTraces.data]);

  const buildConfig = (): Record<string, unknown> | null => {
    if (!template) return null;
    const config: Record<string, unknown> = {};
    try {
      for (const param of template.params) {
        if (param.type === "boolean") {
          if (param.name in flags) config[param.name] = flags[param.name];
          continue;
        }
        const parsed = parseParam(param, values[param.name] ?? "");
        if (parsed !== undefined) config[param.name] = parsed;
      }
    } catch {
      setFormError("One of the JSON fields is not valid JSON.");
      return null;
    }
    setFormError(null);
    return config;
  };

  const save = useMutation({
    mutationFn: (config: Record<string, unknown>) =>
      editing
        ? api.updateEvaluator(editing.id, {
            name: name.trim() || editing.name,
            config,
          })
        : api.createEvaluator(projectId, {
            name: name.trim() || templateKey,
            template: templateKey,
            config,
          }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["evaluators", projectId] });
      onClose();
    },
  });

  const dryRun = useMutation({
    mutationFn: (config: Record<string, unknown>) => {
      let parsedExpected: unknown = undefined;
      if (expected.trim() !== "") {
        try {
          parsedExpected = JSON.parse(expected);
        } catch {
          parsedExpected = expected;
        }
      }
      return api.dryRunEvaluator(projectId, {
        template: templateKey,
        config,
        trace_pk: tracePk,
        expected: parsedExpected,
      });
    },
    onSuccess: (res) => setDryRunResult(res),
  });

  const submit = () => {
    const config = buildConfig();
    if (!config) return;
    save.mutate(config);
  };

  const runDryTest = () => {
    if (!tracePk) return;
    const config = buildConfig();
    if (!config) return;
    setDryRunResult(null);
    dryRun.mutate(config);
  };

  return (
    <Modal title={editing ? `Edit evaluator · ${editing.name}` : "New evaluator"} onClose={onClose} wide>
      <div className="flex flex-col gap-3">
        <label className="flex flex-col gap-1 text-xs text-ink-muted">
          Type
          <select
            value={templateKey}
            disabled={!!editing}
            onChange={(event) => {
              setTemplateKey(event.target.value);
              setValues({});
              setFlags({});
              setDryRunResult(null);
            }}
            className="mono rounded-lg border border-hairline bg-surface-2 px-2 py-1.5 text-sm text-ink disabled:opacity-60"
          >
            {(["code", "trajectory", "llm_judge"] as const).map((kind) => (
              <optgroup key={kind} label={KIND_LABEL[kind]}>
                {templates
                  .filter((t) => t.kind === kind)
                  .map((t) => (
                    <option key={t.key} value={t.key}>
                      {t.title}
                    </option>
                  ))}
              </optgroup>
            ))}
          </select>
        </label>
        {template && (
          <p className="text-xs text-ink-secondary">
            {template.description}
            {template.needs_expected && " Needs an expected output."}
            {template.needs_trace && " Needs a recorded trace."}
          </p>
        )}
        <label className="flex flex-col gap-1 text-xs text-ink-muted">
          Score name
          <TextInput
            placeholder={templateKey}
            value={name}
            onChange={(event) => setName(event.target.value)}
            className="mono"
          />
        </label>
        {template?.params.map((param) =>
          param.type === "boolean" ? (
            <label key={param.name} className="flex items-center gap-2 text-xs text-ink-secondary">
              <input
                type="checkbox"
                checked={flags[param.name] ?? Boolean(param.default)}
                onChange={(event) =>
                  setFlags((prev) => ({ ...prev, [param.name]: event.target.checked }))
                }
              />
              {param.description}
            </label>
          ) : (
            <label key={param.name} className="flex flex-col gap-1 text-xs text-ink-muted">
              <span>
                <span className="mono text-ink-secondary">{param.name}</span>
                {param.required && <span className="text-critical"> *</span>} — {param.description}
              </span>
              {param.type === "select" ? (
                <select
                  value={values[param.name] ?? String(param.default ?? "")}
                  onChange={(event) =>
                    setValues((prev) => ({ ...prev, [param.name]: event.target.value }))
                  }
                  className="mono rounded-lg border border-hairline bg-surface-2 px-2 py-1.5 text-sm text-ink"
                >
                  {param.options.map((option) => (
                    <option key={option}>{option}</option>
                  ))}
                </select>
              ) : param.type === "json" || param.name === "rubric" ? (
                <textarea
                  rows={4}
                  spellCheck={false}
                  value={values[param.name] ?? ""}
                  onChange={(event) =>
                    setValues((prev) => ({ ...prev, [param.name]: event.target.value }))
                  }
                  className="mono rounded-lg border border-hairline bg-page p-2 text-xs text-ink-secondary focus:border-accent/60"
                />
              ) : (
                <TextInput
                  value={values[param.name] ?? ""}
                  placeholder={
                    param.type === "string_list"
                      ? "comma, separated"
                      : param.default != null
                        ? String(param.default)
                        : ""
                  }
                  onChange={(event) =>
                    setValues((prev) => ({ ...prev, [param.name]: event.target.value }))
                  }
                  className="mono"
                />
              )}
            </label>
          ),
        )}

        {/* --------------------------------------------------------- Dry Run */}
        <div className="mt-1 rounded-lg border border-hairline bg-surface-2/40 p-3">
          <p className="mono text-[11px] font-medium text-ink-secondary">Dry run on a recent trace</p>
          <p className="mt-0.5 text-[11px] text-ink-muted">
            Test this configuration against a recorded trace without saving any score.
          </p>
          <div className="mt-2.5 flex flex-col gap-2">
            <div className="flex flex-wrap items-end gap-2">
              <label className="flex min-w-0 flex-1 flex-col gap-1 text-xs text-ink-muted">
                Trace
                <select
                  aria-label="Dry run trace"
                  value={tracePk}
                  onChange={(e) => setTracePk(e.target.value)}
                  disabled={recentTraces.isLoading || (recentTraces.data?.items.length ?? 0) === 0}
                  className="mono rounded-lg border border-hairline bg-surface-2 px-2 py-1.5 text-xs text-ink"
                >
                  {(recentTraces.data?.items ?? []).length === 0 ? (
                    <option value="">No traces available</option>
                  ) : (
                    recentTraces.data!.items.map((t) => (
                      <option key={t.id} value={t.id}>
                        {t.name} · {t.trace_id.slice(0, 8)} ({t.status})
                      </option>
                    ))
                  )}
                </select>
              </label>
              <GhostButton
                type="button"
                className="!py-1.5 text-xs"
                disabled={!tracePk || dryRun.isPending || !template}
                onClick={runDryTest}
              >
                {dryRun.isPending ? "Running…" : "Dry run"}
              </GhostButton>
            </div>
            <label className="flex flex-col gap-1 text-xs text-ink-muted">
              Expected output (optional{template?.needs_expected ? ", required by this template" : ""})
              <TextInput
                aria-label="Expected output"
                value={expected}
                onChange={(e) => setExpected(e.target.value)}
                placeholder="Plain text or JSON expected output"
                className="mono !text-xs"
              />
            </label>
            {dryRun.isError && (
              <p role="alert" className="text-xs text-critical">
                {(dryRun.error as Error).message}
              </p>
            )}
            {dryRunResult && (
              <div className="rounded-md border border-hairline bg-page px-3 py-2 text-xs">
                {dryRunResult.error ? (
                  <p role="alert" className="mono text-critical">
                    Error: {dryRunResult.error}
                  </p>
                ) : (
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="mono text-ink-muted">Result ({dryRunResult.data_type}):</span>
                    <span
                      className={`mono font-medium tabular-nums ${scoreTone(
                        typeof dryRunResult.value === "boolean"
                          ? dryRunResult.value
                            ? 1
                            : 0
                          : dryRunResult.value,
                      )}`}
                    >
                      {formatScore(dryRunResult.value)}
                    </span>
                  </div>
                )}
                {dryRunResult.comment && (
                  <p className="mt-1 whitespace-pre-wrap text-ink-secondary">
                    {dryRunResult.comment}
                  </p>
                )}
                <ClaimBreakdown meta={dryRunResult.metadata} />
              </div>
            )}
          </div>
        </div>

        <div className="flex items-center gap-2 pt-1">
          <PrimaryButton onClick={submit} disabled={save.isPending || !template}>
            {save.isPending ? "Saving…" : editing ? "Save changes" : "Create evaluator"}
          </PrimaryButton>
          {(formError || save.isError) && (
            <span role="alert" className="text-xs text-critical">
              {formError ?? (save.error as Error).message}
            </span>
          )}
        </div>
      </div>
    </Modal>
  );
}

function OnlineEvalConfigModal({
  projectId,
  evaluator,
  existingRule,
  onClose,
}: {
  projectId: string;
  evaluator: Evaluator;
  existingRule: OnlineEvalRule | null;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const [enabled, setEnabled] = useState(existingRule?.enabled ?? true);
  const [samplePct, setSamplePct] = useState(
    String(Math.round((existingRule?.sample_rate ?? 1.0) * 100)),
  );
  const [filterName, setFilterName] = useState(existingRule?.filter_name ?? "");
  const [filterEnvironment, setFilterEnvironment] = useState(
    existingRule?.filter_environment ?? "",
  );
  const [filterStatus, setFilterStatus] = useState<"" | "ok" | "error">(
    existingRule?.filter_status ?? "",
  );

  const save = useMutation({
    mutationFn: () => {
      const rate = Math.max(0, Math.min(1, (Number(samplePct) || 0) / 100));
      const payload = {
        enabled,
        sample_rate: rate,
        filter_name: filterName.trim() || null,
        filter_environment: filterEnvironment.trim() || null,
        filter_status: (filterStatus || null) as "ok" | "error" | null,
      };
      return existingRule
        ? api.updateOnlineEvalRule(existingRule.id, payload)
        : api.createOnlineEvalRule(projectId, { evaluator_id: evaluator.id, ...payload });
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["online-eval-rules", projectId] });
      onClose();
    },
  });

  const remove = useMutation({
    mutationFn: () => api.deleteOnlineEvalRule(existingRule!.id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["online-eval-rules", projectId] });
      onClose();
    },
  });

  return (
    <Modal title={`Auto-run · ${evaluator.name}`} onClose={onClose}>
      <div className="flex flex-col gap-3">
        <p className="text-xs text-ink-muted">
          Automatically score completed non-experiment traces in the background using deterministic
          hash sampling on each trace ID.
        </p>
        <label className="flex items-center gap-2 text-xs text-ink">
          <input
            type="checkbox"
            checked={enabled}
            onChange={(e) => setEnabled(e.target.checked)}
          />
          Auto-run on live traces
        </label>
        <label className="flex flex-col gap-1 text-xs text-ink-muted">
          Sample rate (%)
          <TextInput
            type="number"
            min={0}
            max={100}
            step={1}
            value={samplePct}
            onChange={(e) => setSamplePct(e.target.value)}
            className="mono"
          />
        </label>
        <div className="grid gap-2 sm:grid-cols-2">
          <label className="flex flex-col gap-1 text-xs text-ink-muted">
            Trace name contains (optional)
            <TextInput
              value={filterName}
              onChange={(e) => setFilterName(e.target.value)}
              placeholder="e.g. concierge"
              className="mono"
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-ink-muted">
            Environment (optional)
            <TextInput
              value={filterEnvironment}
              onChange={(e) => setFilterEnvironment(e.target.value)}
              placeholder="e.g. production"
              className="mono"
            />
          </label>
        </div>
        <label className="flex flex-col gap-1 text-xs text-ink-muted">
          Trace status filter (optional)
          <select
            value={filterStatus}
            onChange={(e) => setFilterStatus(e.target.value as "" | "ok" | "error")}
            className="mono rounded-lg border border-hairline bg-surface-2 px-2 py-1.5 text-sm text-ink"
          >
            <option value="">Any completed (ok or error)</option>
            <option value="ok">OK only</option>
            <option value="error">Errors only</option>
          </select>
        </label>
        {(save.isError || remove.isError) && (
          <p role="alert" className="text-xs text-critical">
            {((save.error || remove.error) as Error).message}
          </p>
        )}
        <div className="flex flex-wrap items-center gap-2 pt-1">
          <PrimaryButton type="button" disabled={save.isPending} onClick={() => save.mutate()}>
            {save.isPending ? "Saving…" : "Save auto-run rule"}
          </PrimaryButton>
          {existingRule && (
            <GhostButton
              type="button"
              disabled={remove.isPending}
              onClick={() => remove.mutate()}
              className="ml-auto text-xs hover:!text-critical"
            >
              Remove rule
            </GhostButton>
          )}
        </div>
      </div>
    </Modal>
  );
}

export function EvaluatorsPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const queryClient = useQueryClient();
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<Evaluator | null>(null);
  const [configuringOnline, setConfiguringOnline] = useState<Evaluator | null>(null);

  const projects = useQuery({ queryKey: ["projects"], queryFn: api.listProjects });
  const project = projects.data?.find((p) => p.id === projectId);
  const editable = canEditRole(project?.my_role);
  const isAdmin = canAdminRole(project?.my_role);

  const templates = useQuery({ queryKey: ["evaluator-templates"], queryFn: api.listTemplates });
  const evaluators = useQuery({
    queryKey: ["evaluators", projectId],
    queryFn: () => api.listEvaluators(projectId!),
    enabled: !!projectId,
  });
  const onlineRules = useQuery({
    queryKey: ["online-eval-rules", projectId],
    queryFn: () => api.listOnlineEvalRules(projectId!),
    enabled: !!projectId,
  });

  const ruleByEvaluator = useMemo(() => {
    const map = new Map<string, OnlineEvalRule>();
    for (const rule of onlineRules.data ?? []) {
      if (!map.has(rule.evaluator_id)) map.set(rule.evaluator_id, rule);
    }
    return map;
  }, [onlineRules.data]);

  const remove = useMutation({
    mutationFn: (id: string) => api.deleteEvaluator(id),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["evaluators", projectId] }),
  });
  const byKey = useMemo(
    () => new Map((templates.data ?? []).map((t) => [t.key, t])),
    [templates.data],
  );

  return (
    <Layout
      title="Evaluators"
      actions={
        editable ? (
          <PrimaryButton
            onClick={() => setCreating(true)}
            className="!py-1 text-xs"
            disabled={!templates.data}
          >
            <PlusIcon size={14} />
            New evaluator
          </PrimaryButton>
        ) : undefined
      }
    >
      {remove.isError && (
        <p
          role="alert"
          className="mb-4 rounded-lg border border-critical/40 bg-critical/10 px-3 py-2 text-xs text-critical"
        >
          {(remove.error as Error).message}
        </p>
      )}
      {evaluators.isLoading ? (
        <Spinner label="Loading evaluators…" />
      ) : (evaluators.data ?? []).length === 0 ? (
        <EmptyState title="No evaluators yet">
          An evaluator turns a run into a score. Pick a deterministic check (exact match, JSON
          schema, budgets), a trajectory check (did the agent call the right tools?), or an LLM
          judge with a rubric — then use it in experiments or run it on any trace.
        </EmptyState>
      ) : (
        <div className="card">
          <ul>
            {evaluators.data!.map((evaluator) => {
              const template = byKey.get(evaluator.template);
              const rule = ruleByEvaluator.get(evaluator.id) ?? null;
              const liveActive = Boolean(rule?.enabled);
              return (
                <li
                  key={evaluator.id}
                  className="flex flex-wrap items-center gap-3 border-b border-hairline px-5 py-3 last:border-0"
                >
                  <div className="min-w-0 flex-1">
                    <p className="mono truncate text-[13px] text-ink">{evaluator.name}</p>
                    <p className="mt-0.5 truncate text-xs text-ink-muted">
                      {template?.title ?? evaluator.template}
                      {Object.keys(evaluator.config).length > 0 && (
                        <span className="mono"> · {JSON.stringify(evaluator.config)}</span>
                      )}
                    </p>
                  </div>
                  {template && (
                    <span className="mono rounded-md border border-hairline bg-surface-2 px-1.5 py-0.5 text-[10.5px] text-ink-secondary">
                      {KIND_LABEL[template.kind]}
                    </span>
                  )}
                  {isAdmin ? (
                    <button
                      type="button"
                      onClick={() => setConfiguringOnline(evaluator)}
                      className={`mono rounded-md border px-2 py-1 text-[11px] transition-colors ${
                        liveActive
                          ? "border-good/40 bg-good/10 text-good hover:bg-good/15"
                          : "border-hairline bg-surface-1 text-ink-muted hover:bg-surface-2 hover:text-ink"
                      }`}
                    >
                      {liveActive
                        ? `Auto-run: ${Math.round((rule?.sample_rate ?? 1) * 100)}%`
                        : "Auto-run: Off"}
                    </button>
                  ) : (
                    liveActive && (
                      <span className="mono rounded-md border border-good/40 bg-good/10 px-2 py-0.5 text-[11px] text-good">
                        Auto-run: {Math.round((rule?.sample_rate ?? 1) * 100)}%
                      </span>
                    )
                  )}
                  {editable && (
                    <>
                      <GhostButton
                        type="button"
                        className="!px-2 !py-1 text-xs"
                        disabled={!templates.data}
                        onClick={() => setEditing(evaluator)}
                      >
                        Edit
                      </GhostButton>
                      <button
                        type="button"
                        aria-label={`Delete evaluator ${evaluator.name}`}
                        className="text-ink-muted hover:text-critical"
                        onClick={() => remove.mutate(evaluator.id)}
                      >
                        ✕
                      </button>
                    </>
                  )}
                </li>
              );
            })}
          </ul>
        </div>
      )}
      {creating && projectId && templates.data && (
        <EvaluatorModal
          projectId={projectId}
          templates={templates.data}
          onClose={() => setCreating(false)}
        />
      )}
      {editing && projectId && templates.data && (
        <EvaluatorModal
          key={editing.id}
          projectId={projectId}
          templates={templates.data}
          editing={editing}
          onClose={() => setEditing(null)}
        />
      )}
      {configuringOnline && projectId && (
        <OnlineEvalConfigModal
          key={configuringOnline.id}
          projectId={projectId}
          evaluator={configuringOnline}
          existingRule={ruleByEvaluator.get(configuringOnline.id) ?? null}
          onClose={() => setConfiguringOnline(null)}
        />
      )}
    </Layout>
  );
}
