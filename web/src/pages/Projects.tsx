import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { FolderIcon, PlusIcon, UsersIcon } from "../components/icons";
import { Layout } from "../components/Layout";
import {
  EmptyState,
  IconChip,
  LinkButton,
  Modal,
  PrimaryButton,
  Spinner,
  TextInput,
} from "../components/ui";
import { api } from "../lib/api";
import { formatCount, formatPercent, formatTimeAgo } from "../lib/format";
import { canAdminRole, type ProjectActivity } from "../lib/types";

function Activity({ data, loading }: { data?: ProjectActivity; loading: boolean }) {
  if (!data?.trace_count) {
    return (
      <p className="mt-4 text-xs text-ink-muted">
        {data ? "No traces in the last 24h" : loading ? "Loading activity…" : "Activity unavailable"}
      </p>
    );
  }
  return (
    <div className="mt-4 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs tabular-nums">
      <span>{formatCount(data.trace_count)} {data.trace_count === 1 ? "trace" : "traces"} · 24h</span>
      <span className={data.error_count ? "text-critical" : "text-ink-secondary"}>
        {formatPercent(data.error_count / data.trace_count)} errors
      </span>
      {data.last_trace_at && (
        <span className="text-ink-muted" title={new Date(data.last_trace_at).toLocaleString()}>
          Last run {formatTimeAgo(data.last_trace_at)}
        </span>
      )}
    </div>
  );
}

export function ProjectsPage() {
  const queryClient = useQueryClient();
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.listProjects });
  const activity = useQuery({
    queryKey: ["projects", "activity"],
    queryFn: api.projectActivity,
    refetchInterval: 60_000,
  });
  const orgs = useQuery({ queryKey: ["orgs"], queryFn: api.listOrgs });
  const adminOrgs = (orgs.data ?? []).filter((o) => canAdminRole(o.my_role));

  const [creating, setCreating] = useState(false);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [orgId, setOrgId] = useState("");

  useEffect(() => {
    if (!orgId && adminOrgs[0]) setOrgId(adminOrgs[0].id);
  }, [adminOrgs, orgId]);

  const create = useMutation({
    mutationFn: () =>
      api.createProject({
        name,
        description: description || undefined,
        organization_id: orgId || undefined,
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["projects"] });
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
      title="Projects"
      actions={
        <div className="flex items-center gap-2">
          <LinkButton to="/team" variant="ghost" className="max-sm:hidden! !py-1 text-xs">
            <UsersIcon size={14} />
            Team
          </LinkButton>
          <PrimaryButton onClick={() => setCreating(true)} className="!py-1 text-xs whitespace-nowrap">
            <PlusIcon size={14} />
            New project
          </PrimaryButton>
        </div>
      }
    >
      {projects.isLoading ? (
        <Spinner label="Loading projects…" />
      ) : (projects.data ?? []).length === 0 ? (
        <EmptyState title="No projects yet">
          Create a project, grab an API key, and point the Python SDK at it to start
          collecting traces.
        </EmptyState>
      ) : (
        <div className="grid gap-4 grid-cols-[repeat(auto-fill,minmax(min(100%,20rem),1fr))]">
          {projects.data!.map((project) => (
            <Link
              key={project.id}
              to={`/projects/${project.id}`}
              className="card group flex min-w-0 flex-col p-4 sm:p-5 transition-colors hover:border-accent/40"
            >
              <div className="flex items-center gap-2.5">
                <IconChip>
                  <FolderIcon size={14} />
                </IconChip>
                <h2 title={project.name} className="mono min-w-0 flex-1 wrap-anywhere text-[15px] text-ink group-hover:text-accent">
                  {project.name}
                </h2>
                {project.my_role && (
                  <span className="mono rounded border border-hairline bg-surface-2 px-1.5 py-0.5 text-[10px] text-ink-muted">
                    {project.my_role}
                  </span>
                )}
              </div>
              <p className="mt-3 line-clamp-2 min-h-10 wrap-anywhere text-sm text-ink-secondary">
                {project.description ?? "No description"}
              </p>
              <div className="mt-auto">
                <Activity data={activity.data?.[project.id]} loading={activity.isLoading} />
              </div>
              <div className="mt-4 flex items-center justify-between border-t border-hairline pt-3">
                <span className="mono text-[11px] text-ink-muted">
                  created {formatTimeAgo(project.created_at)}
                </span>
                <span className="mono text-[11px] text-ink-muted group-hover:text-accent">
                  Open →
                </span>
              </div>
            </Link>
          ))}
        </div>
      )}

      {creating && (
        <Modal title="New project" onClose={() => setCreating(false)}>
          <form onSubmit={submit} className="flex flex-col gap-3">
            {adminOrgs.length > 1 && (
              <label className="flex flex-col gap-1 text-xs text-ink-muted">
                Workspace
                <select
                  aria-label="Workspace"
                  value={orgId}
                  onChange={(e) => setOrgId(e.target.value)}
                  className="mono rounded-lg border border-hairline bg-surface-2 px-2 py-1.5 text-sm text-ink"
                >
                  {adminOrgs.map((o) => (
                    <option key={o.id} value={o.id}>
                      {o.name}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <TextInput
              placeholder="Project name"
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
            {create.isError && (
              <p role="alert" className="text-xs text-critical">
                {(create.error as Error).message}
              </p>
            )}
            <PrimaryButton type="submit" disabled={create.isPending || !name.trim()}>
              Create project
            </PrimaryButton>
          </form>
        </Modal>
      )}
    </Layout>
  );
}
