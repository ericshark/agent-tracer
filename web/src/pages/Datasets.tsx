import { useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { DatabaseIcon, PlusIcon } from "../components/icons";
import { Layout } from "../components/Layout";
import {
  EmptyState,
  GhostButton,
  IconChip,
  Modal,
  PrimaryButton,
  Spinner,
  TextInput,
} from "../components/ui";
import { api } from "../lib/api";
import { formatCount, formatTimeAgo } from "../lib/format";
import { canEditRole, type DatasetTemplate } from "../lib/types";

export function DatasetsPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [creating, setCreating] = useState(false);
  const [browsingPacks, setBrowsingPacks] = useState(false);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");

  const projects = useQuery({ queryKey: ["projects"], queryFn: api.listProjects });
  const project = projects.data?.find((p) => p.id === projectId);
  const editable = canEditRole(project?.my_role);

  const datasets = useQuery({
    queryKey: ["datasets", projectId],
    queryFn: () => api.listDatasets(projectId!),
    enabled: !!projectId,
  });

  const create = useMutation({
    mutationFn: () =>
      api.createDataset(projectId!, {
        name: name.trim(),
        description: description.trim() || undefined,
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["datasets", projectId] });
      setCreating(false);
      setName("");
      setDescription("");
    },
  });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    create.mutate();
  };

  return (
    <Layout
      title="Datasets"
      actions={
        editable ? (
          <div className="flex flex-wrap items-center justify-end gap-1.5">
            <GhostButton
              type="button"
              onClick={() => setBrowsingPacks(true)}
              className="!px-2 !py-1 text-xs whitespace-nowrap"
            >
              Starter packs
            </GhostButton>
            <PrimaryButton onClick={() => setCreating(true)} className="!px-2.5 !py-1 text-xs whitespace-nowrap">
              <PlusIcon size={14} />
              New dataset
            </PrimaryButton>
          </div>
        ) : undefined
      }
    >
      {datasets.isLoading ? (
        <Spinner label="Loading datasets…" />
      ) : (datasets.data ?? []).length === 0 ? (
        <EmptyState title="No datasets yet">
          A dataset is a set of test cases — an input and the output you expect. Create one
          here, start from a built-in security attack pack, import a file, or open any trace and
          choose <em>+ Dataset</em> to turn a real run into a regression test.
        </EmptyState>
      ) : (
        <div className="grid grid-cols-[minmax(0,1fr)] gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {datasets.data!.map((dataset) => (
            <Link
              key={dataset.id}
              to={`/projects/${projectId}/datasets/${dataset.id}`}
              className="card group flex min-w-0 flex-col p-5 transition-colors hover:border-accent/40"
            >
              <div className="flex items-center gap-2.5">
                <IconChip>
                  <DatabaseIcon size={14} />
                </IconChip>
                <h2 className="mono truncate text-[15px] text-ink group-hover:text-accent">
                  {dataset.name}
                </h2>
              </div>
              <p className="mt-3 line-clamp-2 min-h-10 text-sm text-ink-secondary">
                {dataset.description ?? "No description"}
              </p>
              <div className="mt-4 flex items-center justify-between border-t border-hairline pt-3">
                <span className="mono text-[11px] text-ink-muted tabular-nums">
                  {formatCount(dataset.item_count)} test case
                  {dataset.item_count === 1 ? "" : "s"}
                </span>
                <span className="mono text-[11px] text-ink-muted">
                  created {formatTimeAgo(dataset.created_at)}
                </span>
              </div>
            </Link>
          ))}
        </div>
      )}

      {creating && (
        <Modal title="New dataset" onClose={() => setCreating(false)}>
          <form onSubmit={submit} className="flex flex-col gap-3">
            <TextInput
              placeholder="Dataset name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              required
              autoFocus
            />
            <TextInput
              placeholder="Description (optional)"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
            <PrimaryButton type="submit" disabled={create.isPending || !name.trim()}>
              Create dataset
            </PrimaryButton>
            {create.isError && (
              <p className="text-xs text-critical">{(create.error as Error).message}</p>
            )}
          </form>
        </Modal>
      )}

      {browsingPacks && projectId && (
        <StarterPacksModal
          projectId={projectId}
          existingNames={new Set((datasets.data ?? []).map((d) => d.name))}
          onClose={() => setBrowsingPacks(false)}
          onCreated={(datasetId) => {
            void queryClient.invalidateQueries({ queryKey: ["datasets", projectId] });
            setBrowsingPacks(false);
            navigate(`/projects/${projectId}/datasets/${datasetId}`);
          }}
        />
      )}
    </Layout>
  );
}

function StarterPacksModal({
  projectId,
  existingNames,
  onClose,
  onCreated,
}: {
  projectId: string;
  existingNames: Set<string>;
  onClose: () => void;
  onCreated: (datasetId: string) => void;
}) {
  const templates = useQuery({
    queryKey: ["dataset-templates"],
    queryFn: api.listDatasetTemplates,
  });
  const [selected, setSelected] = useState<DatasetTemplate | null>(null);
  const [customName, setCustomName] = useState("");

  const pickTemplate = (tpl: DatasetTemplate) => {
    setSelected(tpl);
    let candidate = tpl.name;
    let suffix = 2;
    while (existingNames.has(candidate)) {
      candidate = `${tpl.name} (${suffix})`;
      suffix += 1;
    }
    setCustomName(candidate);
  };

  const install = useMutation({
    mutationFn: () =>
      api.createDatasetFromTemplate(projectId, {
        template_key: selected!.key,
        name: customName.trim() || undefined,
      }),
    onSuccess: (created) => onCreated(created.id),
  });

  return (
    <Modal title="Security & attack starter packs" onClose={onClose} wide>
      <div className="flex flex-col gap-3">
        <p className="text-xs text-ink-secondary">
          Clone a ready-made adversarial test suite into an editable dataset, then run it as an
          experiment or CI gate with recommended security evaluators.
        </p>

        {templates.isLoading ? (
          <Spinner label="Loading starter packs…" />
        ) : templates.isError ? (
          <p role="alert" className="text-xs text-critical">
            {(templates.error as Error).message}
          </p>
        ) : (
          <div className="flex flex-col gap-2.5">
            {(templates.data ?? []).map((tpl) => {
              const active = selected?.key === tpl.key;
              return (
                <button
                  key={tpl.key}
                  type="button"
                  onClick={() => pickTemplate(tpl)}
                  className={`rounded-lg border p-3 text-left transition-colors ${
                    active
                      ? "border-accent/60 bg-accent-soft"
                      : "border-hairline bg-surface-2/40 hover:border-hairline-strong"
                  }`}
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="mono text-xs font-medium text-ink">{tpl.name}</span>
                    <span className="mono rounded-full border border-warning/40 bg-warning/10 px-2 py-0.5 text-[10px] text-warning uppercase">
                      {tpl.category}
                    </span>
                    <span className="mono ml-auto text-[11px] text-ink-muted tabular-nums">
                      {tpl.item_count} cases
                    </span>
                  </div>
                  <p className="mt-1.5 text-xs text-ink-secondary">{tpl.description}</p>
                  {tpl.recommended_evaluators.length > 0 && (
                    <div className="mt-2 flex flex-wrap items-center gap-1.5">
                      <span className="mono text-[10px] text-ink-muted">Recommended:</span>
                      {tpl.recommended_evaluators.map((ev) => (
                        <span
                          key={ev}
                          className="mono rounded border border-hairline bg-page px-1.5 py-0.5 text-[10px] text-ink-secondary"
                        >
                          {ev}
                        </span>
                      ))}
                    </div>
                  )}
                  {tpl.sample_questions.length > 0 && (
                    <p className="mt-1.5 truncate text-[11px] text-ink-muted">
                      Example: “{tpl.sample_questions[0]}”
                    </p>
                  )}
                </button>
              );
            })}
          </div>
        )}

        {selected && (
          <label className="flex flex-col gap-1 border-t border-hairline pt-3 text-xs text-ink-muted">
            Dataset name
            <TextInput
              value={customName}
              onChange={(e) => setCustomName(e.target.value)}
              placeholder={selected.name}
            />
          </label>
        )}

        {install.isError && (
          <p role="alert" className="text-xs text-critical">
            {(install.error as Error).message}
          </p>
        )}

        <div className="flex items-center justify-end gap-2 pt-1">
          <GhostButton type="button" onClick={onClose}>
            Cancel
          </GhostButton>
          <PrimaryButton
            type="button"
            disabled={!selected || !customName.trim() || install.isPending}
            onClick={() => install.mutate()}
          >
            {install.isPending ? "Creating…" : "Create dataset"}
          </PrimaryButton>
        </div>
      </div>
    </Modal>
  );
}
