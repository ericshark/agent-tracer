import { useEffect, useState, type FormEvent } from "react";
import { useParams, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { PlusIcon, UsersIcon } from "../components/icons";
import { Layout } from "../components/Layout";
import {
  CopyButton,
  EmptyState,
  GhostButton,
  IconChip,
  Modal,
  PrimaryButton,
  Spinner,
  TextInput,
} from "../components/ui";
import { api } from "../lib/api";
import { formatTimeAgo } from "../lib/format";
import { canAdminRole, type OrgInviteCreated, type OrgRole } from "../lib/types";
import { useAuth } from "../state/auth";

const ROLES: OrgRole[] = ["viewer", "member", "admin", "owner"];
const AUDIT_PAGE_SIZE = 30;

export function TeamPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const [searchParams, setSearchParams] = useSearchParams();
  const queryClient = useQueryClient();
  const { user } = useAuth();

  const orgs = useQuery({ queryKey: ["orgs"], queryFn: api.listOrgs });
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.listProjects });
  const currentProject = projects.data?.find((p) => p.id === projectId);

  const [selectedOrgId, setSelectedOrgId] = useState<string>("");
  const [creatingOrg, setCreatingOrg] = useState(false);
  const [newOrgName, setNewOrgName] = useState("");
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState<OrgRole>("member");
  const [createdInvite, setCreatedInvite] = useState<OrgInviteCreated | null>(null);
  const [acceptToken, setAcceptToken] = useState(() => searchParams.get("accept") ?? "");
  const [acceptNotice, setAcceptNotice] = useState<string | null>(null);
  const [auditAction, setAuditAction] = useState("");
  const [auditResource, setAuditResource] = useState("");
  const [auditOffset, setAuditOffset] = useState(0);

  useEffect(() => {
    if (selectedOrgId) return;
    if (currentProject?.organization_id) {
      setSelectedOrgId(currentProject.organization_id);
    } else if (orgs.data?.[0]) {
      setSelectedOrgId(orgs.data[0].id);
    }
  }, [currentProject?.organization_id, orgs.data, selectedOrgId]);

  const activeOrg = orgs.data?.find((o) => o.id === selectedOrgId);
  const isAdmin = canAdminRole(activeOrg?.my_role);
  const isOwner = activeOrg?.my_role === "owner";

  const members = useQuery({
    queryKey: ["org-members", selectedOrgId],
    queryFn: () => api.listOrgMembers(selectedOrgId),
    enabled: !!selectedOrgId,
  });

  const invites = useQuery({
    queryKey: ["org-invites", selectedOrgId],
    queryFn: () => api.listOrgInvites(selectedOrgId),
    enabled: !!selectedOrgId && isAdmin,
  });

  const auditLogs = useQuery({
    queryKey: ["org-audit-logs", selectedOrgId, auditAction, auditResource, auditOffset],
    queryFn: () =>
      api.listAuditLogs(selectedOrgId, {
        action: auditAction || undefined,
        resource_type: auditResource || undefined,
        limit: AUDIT_PAGE_SIZE,
        offset: auditOffset,
      }),
    enabled: !!selectedOrgId && isAdmin,
  });

  const createOrg = useMutation({
    mutationFn: () => api.createOrg({ name: newOrgName.trim() }),
    onSuccess: (org) => {
      void queryClient.invalidateQueries({ queryKey: ["orgs"] });
      setSelectedOrgId(org.id);
      setNewOrgName("");
      setCreatingOrg(false);
    },
  });

  const updateRole = useMutation({
    mutationFn: ({ userId, role }: { userId: string; role: OrgRole }) =>
      api.updateOrgMemberRole(selectedOrgId, userId, role),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["org-members", selectedOrgId] });
      void queryClient.invalidateQueries({ queryKey: ["org-audit-logs", selectedOrgId] });
    },
  });

  const removeMember = useMutation({
    mutationFn: (userId: string) => api.removeOrgMember(selectedOrgId, userId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["org-members", selectedOrgId] });
      void queryClient.invalidateQueries({ queryKey: ["orgs"] });
      void queryClient.invalidateQueries({ queryKey: ["org-audit-logs", selectedOrgId] });
    },
  });

  const createInvite = useMutation({
    mutationFn: () =>
      api.createOrgInvite(selectedOrgId, { email: inviteEmail.trim(), role: inviteRole }),
    onSuccess: (inv) => {
      setCreatedInvite(inv);
      setInviteEmail("");
      void queryClient.invalidateQueries({ queryKey: ["org-invites", selectedOrgId] });
      void queryClient.invalidateQueries({ queryKey: ["org-audit-logs", selectedOrgId] });
    },
  });

  const revokeInvite = useMutation({
    mutationFn: (inviteId: string) => api.revokeOrgInvite(selectedOrgId, inviteId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["org-invites", selectedOrgId] });
    },
  });

  const acceptInvite = useMutation({
    mutationFn: (token: string) => api.acceptOrgInvite(token.trim()),
    onSuccess: (org) => {
      setAcceptNotice(`Joined ${org.name} as ${org.my_role ?? "member"}.`);
      setAcceptToken("");
      const next = new URLSearchParams(searchParams);
      next.delete("accept");
      setSearchParams(next, { replace: true });
      setSelectedOrgId(org.id);
      void queryClient.invalidateQueries({ queryKey: ["orgs"] });
      void queryClient.invalidateQueries({ queryKey: ["projects"] });
    },
  });

  const origin = typeof window !== "undefined" ? window.location.origin : "";
  const inviteUrl = createdInvite
    ? `${origin}/team?accept=${encodeURIComponent(createdInvite.token)}`
    : "";

  const auditTotal = auditLogs.data?.total ?? 0;

  return (
    <Layout
      title="Team & Audit Log"
      actions={
        <PrimaryButton onClick={() => setCreatingOrg(true)} className="!py-1 text-xs">
          <PlusIcon size={14} />
          New workspace
        </PrimaryButton>
      }
    >
      <div className="mx-auto flex max-w-5xl flex-col gap-5">
        {/* Workspace selector + Invite acceptance */}
        <section className="card p-5">
          <div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
            <div className="flex min-w-0 flex-wrap items-end gap-3">
              <IconChip>
                <UsersIcon size={14} />
              </IconChip>
              <label className="flex min-w-0 flex-col gap-1 text-xs text-ink-muted">
                Workspace
                <select
                  aria-label="Select workspace"
                  value={selectedOrgId}
                  onChange={(e) => {
                    setSelectedOrgId(e.target.value);
                    setAuditOffset(0);
                  }}
                  className="mono max-w-full rounded-lg border border-hairline bg-surface-2 px-2.5 py-1.5 text-sm text-ink"
                >
                  {(orgs.data ?? []).map((o) => (
                    <option key={o.id} value={o.id}>
                      {o.name} ({o.my_role})
                    </option>
                  ))}
                </select>
              </label>
              {activeOrg && (
                <div className="mono w-full text-xs text-ink-muted sm:w-auto">
                  slug: <span className="text-ink-secondary">{activeOrg.slug}</span> ·{" "}
                  {activeOrg.member_count} member{activeOrg.member_count === 1 ? "" : "s"}
                </div>
              )}
            </div>

            <form
              className="flex flex-wrap items-end gap-2"
              onSubmit={(e: FormEvent) => {
                e.preventDefault();
                if (acceptToken.trim()) acceptInvite.mutate(acceptToken);
              }}
            >
              <label className="flex min-w-0 flex-1 flex-col gap-1 text-xs text-ink-muted sm:flex-none">
                Have an invite token?
                <TextInput
                  value={acceptToken}
                  onChange={(e) => setAcceptToken(e.target.value)}
                  placeholder="Paste invite token…"
                  className="mono w-full text-xs sm:w-48"
                />
              </label>
              <GhostButton
                type="submit"
                disabled={acceptInvite.isPending || !acceptToken.trim()}
                className="!py-1.5 text-xs"
              >
                {acceptInvite.isPending ? "Joining…" : "Accept invite"}
              </GhostButton>
            </form>
          </div>
          {acceptNotice && (
            <p className="mt-3 rounded-lg border border-good/30 bg-good/10 px-3 py-2 text-xs text-good">
              {acceptNotice}
            </p>
          )}
          {acceptInvite.isError && (
            <p
              role="alert"
              className="mt-3 rounded-lg border border-critical/40 bg-critical/10 px-3 py-2 text-xs text-critical"
            >
              {(acceptInvite.error as Error).message}
            </p>
          )}
        </section>

        {/* Members */}
        <section className="card p-5">
          <h2 className="mono text-sm text-ink">Members</h2>
          <p className="mt-1 text-xs text-ink-muted">
            Roles: <strong className="text-ink-secondary">viewer</strong> (read-only),{" "}
            <strong className="text-ink-secondary">member</strong> (scores, datasets, replay,
            experiments), <strong className="text-ink-secondary">admin / owner</strong> (keys,
            credentials, alerts, billing settings, team management).
          </p>

          {(updateRole.isError || removeMember.isError) && (
            <p
              role="alert"
              className="mt-3 rounded-lg border border-critical/40 bg-critical/10 px-3 py-2 text-xs text-critical"
            >
              {((updateRole.error || removeMember.error) as Error).message}
            </p>
          )}

          {members.isLoading ? (
            <div className="mt-4">
              <Spinner />
            </div>
          ) : (
            <ul className="mt-4 flex flex-col gap-2">
              {(members.data ?? []).map((member) => {
                const isSelf = member.user_id === user?.id;
                const canChangeThis = isAdmin && (member.role !== "owner" || isOwner);
                return (
                  <li
                    key={member.user_id}
                    className="flex flex-wrap items-center gap-3 rounded-lg border border-hairline bg-surface-2/40 px-3 py-2 text-sm"
                  >
                    <div className="min-w-0 flex-1">
                      <span className="font-medium text-ink">
                        {member.name}
                        {isSelf && <span className="ml-1.5 text-xs text-ink-muted">(you)</span>}
                      </span>
                      <span className="mono block truncate text-xs text-ink-muted">
                        {member.email}
                      </span>
                    </div>
                    {canChangeThis ? (
                      <select
                        aria-label={`Role for ${member.email}`}
                        value={member.role}
                        disabled={updateRole.isPending}
                        onChange={(e) =>
                          updateRole.mutate({
                            userId: member.user_id,
                            role: e.target.value as OrgRole,
                          })
                        }
                        className="mono rounded-md border border-hairline bg-surface-2 px-2 py-1 text-xs text-ink"
                      >
                        {ROLES.filter((r) => r !== "owner" || isOwner).map((role) => (
                          <option key={role} value={role}>
                            {role}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <span className="mono rounded border border-hairline bg-surface-1 px-2 py-0.5 text-xs text-ink-secondary">
                        {member.role}
                      </span>
                    )}
                    {canChangeThis && !isSelf && (
                      <GhostButton
                        type="button"
                        disabled={removeMember.isPending}
                        onClick={() => removeMember.mutate(member.user_id)}
                        className="!px-2 !py-1 text-xs hover:!text-critical"
                      >
                        Remove
                      </GhostButton>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </section>

        {/* Invites (admin / owner only) */}
        {isAdmin && (
          <section className="card p-5">
            <h2 className="mono text-sm text-ink">Invite teammates</h2>
            <p className="mt-1 text-xs text-ink-muted">
              Generate a one-time invite link valid for 7 days. The recipient signs in with the
              matching email to join.
            </p>
            <form
              className="mt-4 flex flex-wrap items-end gap-2"
              onSubmit={(e: FormEvent) => {
                e.preventDefault();
                if (inviteEmail.trim()) createInvite.mutate();
              }}
            >
              <label className="flex flex-1 flex-col gap-1 text-xs text-ink-muted sm:max-w-xs">
                Email address
                <TextInput
                  type="email"
                  required
                  value={inviteEmail}
                  onChange={(e) => setInviteEmail(e.target.value)}
                  placeholder="teammate@company.com"
                />
              </label>
              <label className="flex flex-col gap-1 text-xs text-ink-muted">
                Role
                <select
                  aria-label="Invite role"
                  value={inviteRole}
                  onChange={(e) => setInviteRole(e.target.value as OrgRole)}
                  className="mono rounded-lg border border-hairline bg-surface-2 px-2 py-1.5 text-sm text-ink"
                >
                  {ROLES.filter((r) => r !== "owner" || isOwner).map((r) => (
                    <option key={r} value={r}>
                      {r}
                    </option>
                  ))}
                </select>
              </label>
              <PrimaryButton type="submit" disabled={createInvite.isPending || !inviteEmail.trim()}>
                {createInvite.isPending ? "Creating…" : "Create invite link"}
              </PrimaryButton>
            </form>

            {createInvite.isError && (
              <p
                role="alert"
                className="mt-3 rounded-lg border border-critical/40 bg-critical/10 px-3 py-2 text-xs text-critical"
              >
                {(createInvite.error as Error).message}
              </p>
            )}

            {createdInvite && (
              <div className="mt-4 rounded-lg border border-accent/40 bg-accent-soft p-3">
                <p className="text-xs text-ink">
                  Invite link for <strong className="mono">{createdInvite.email}</strong> (shown
                  once):
                </p>
                <div className="mt-2 flex items-center gap-2 rounded-md border border-hairline bg-page px-2.5 py-1.5">
                  <code className="mono min-w-0 flex-1 break-all text-xs text-ink-secondary">
                    {inviteUrl}
                  </code>
                  <CopyButton text={inviteUrl} label="Copy link" />
                </div>
              </div>
            )}

            {(invites.data?.length ?? 0) > 0 && (
              <ul className="mt-4 flex flex-col gap-2">
                {invites.data!.map((inv) => (
                  <li
                    key={inv.id}
                    className="flex flex-wrap items-center gap-2 rounded-lg border border-hairline bg-surface-2/40 px-3 py-2 text-xs"
                  >
                    <span className="mono text-ink">{inv.email}</span>
                    <span className="mono rounded border border-hairline bg-surface-1 px-1.5 py-0.5 text-[10.5px] text-ink-secondary">
                      {inv.role}
                    </span>
                    <span className="text-ink-muted">
                      expires {new Date(inv.expires_at).toLocaleDateString()}
                    </span>
                    <GhostButton
                      type="button"
                      onClick={() => revokeInvite.mutate(inv.id)}
                      className="ml-auto !px-2 !py-0.5 text-xs"
                    >
                      Revoke
                    </GhostButton>
                  </li>
                ))}
              </ul>
            )}
          </section>
        )}

        {/* Audit Log (admin / owner only) */}
        {isAdmin && (
          <section className="card p-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="mono text-sm text-ink">Audit log</h2>
                <p className="mt-0.5 text-xs text-ink-muted">
                  Immutable security trail for keys, credentials, shares, alerts, projects, and team
                  changes.
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <select
                  aria-label="Filter audit logs by action"
                  value={auditAction}
                  onChange={(e) => {
                    setAuditAction(e.target.value);
                    setAuditOffset(0);
                  }}
                  className="mono rounded-lg border border-hairline bg-surface-2 px-2 py-1 text-xs text-ink"
                >
                  <option value="">All actions</option>
                  <option value="api_key.created">api_key.created</option>
                  <option value="api_key.revoked">api_key.revoked</option>
                  <option value="credential.upserted">credential.upserted</option>
                  <option value="credential.deleted">credential.deleted</option>
                  <option value="share.created">share.created</option>
                  <option value="share.revoked">share.revoked</option>
                  <option value="alert_rule.created">alert_rule.created</option>
                  <option value="alert_rule.deleted">alert_rule.deleted</option>
                  <option value="project.deleted">project.deleted</option>
                  <option value="org.invite_created">org.invite_created</option>
                  <option value="org.invite_accepted">org.invite_accepted</option>
                  <option value="org.member_role_changed">org.member_role_changed</option>
                  <option value="org.member_removed">org.member_removed</option>
                </select>
                <select
                  aria-label="Filter audit logs by resource"
                  value={auditResource}
                  onChange={(e) => {
                    setAuditResource(e.target.value);
                    setAuditOffset(0);
                  }}
                  className="mono rounded-lg border border-hairline bg-surface-2 px-2 py-1 text-xs text-ink"
                >
                  <option value="">All resources</option>
                  <option value="api_key">api_key</option>
                  <option value="provider_credential">provider_credential</option>
                  <option value="share_link">share_link</option>
                  <option value="alert_rule">alert_rule</option>
                  <option value="project">project</option>
                  <option value="organization_invite">organization_invite</option>
                  <option value="organization_member">organization_member</option>
                </select>
              </div>
            </div>

            {auditLogs.isLoading ? (
              <div className="mt-4">
                <Spinner />
              </div>
            ) : (auditLogs.data?.items.length ?? 0) === 0 ? (
              <div className="mt-4">
                <EmptyState title="No audit events yet">
                  Security-sensitive actions in this workspace will appear here automatically.
                </EmptyState>
              </div>
            ) : (
              <>
                <div className="mt-4 overflow-x-auto rounded-lg border border-hairline">
                  <table className="mono w-full min-w-[700px] text-xs">
                    <thead>
                      <tr className="border-b border-hairline bg-surface-2/40 text-left text-ink-secondary">
                        <th className="px-3 py-2 font-medium">When</th>
                        <th className="px-3 py-2 font-medium">Actor</th>
                        <th className="px-3 py-2 font-medium">Action</th>
                        <th className="px-3 py-2 font-medium">Resource</th>
                        <th className="px-3 py-2 font-medium">Details</th>
                      </tr>
                    </thead>
                    <tbody>
                      {auditLogs.data!.items.map((log) => (
                        <tr
                          key={log.id}
                          className="border-b border-hairline last:border-0 hover:bg-surface-2/40"
                        >
                          <td
                            className="px-3 py-2 whitespace-nowrap text-ink-muted"
                            title={new Date(log.created_at).toLocaleString()}
                          >
                            {formatTimeAgo(log.created_at)}
                          </td>
                          <td className="px-3 py-2 text-ink">
                            {log.actor_email ?? log.actor_name ?? "system"}
                          </td>
                          <td className="px-3 py-2">
                            <span className="rounded border border-hairline bg-surface-1 px-1.5 py-0.5 text-[11px] text-accent">
                              {log.action}
                            </span>
                          </td>
                          <td className="px-3 py-2 text-ink-secondary">
                            {log.resource_type}
                            {log.resource_id && (
                              <span className="text-ink-muted">
                                {" "}
                                · {log.resource_id.slice(0, 8)}
                              </span>
                            )}
                          </td>
                          <td className="max-w-[260px] truncate px-3 py-2 text-ink-muted">
                            {log.metadata ? JSON.stringify(log.metadata) : "—"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                {auditTotal > AUDIT_PAGE_SIZE && (
                  <div className="mt-3 flex items-center justify-between text-xs text-ink-muted">
                    <span className="mono">
                      Showing {auditOffset + 1}–
                      {Math.min(auditOffset + AUDIT_PAGE_SIZE, auditTotal)} of {auditTotal}
                    </span>
                    <div className="flex gap-2">
                      <GhostButton
                        type="button"
                        disabled={auditOffset === 0}
                        onClick={() => setAuditOffset((o) => Math.max(0, o - AUDIT_PAGE_SIZE))}
                        className="!py-1 text-xs"
                      >
                        ← Prev
                      </GhostButton>
                      <GhostButton
                        type="button"
                        disabled={auditOffset + AUDIT_PAGE_SIZE >= auditTotal}
                        onClick={() => setAuditOffset((o) => o + AUDIT_PAGE_SIZE)}
                        className="!py-1 text-xs"
                      >
                        Next →
                      </GhostButton>
                    </div>
                  </div>
                )}
              </>
            )}
          </section>
        )}
      </div>

      {creatingOrg && (
        <Modal title="New workspace" onClose={() => setCreatingOrg(false)}>
          <form
            className="flex flex-col gap-3"
            onSubmit={(e: FormEvent) => {
              e.preventDefault();
              if (newOrgName.trim()) createOrg.mutate();
            }}
          >
            <label className="flex flex-col gap-1 text-xs text-ink-muted">
              Workspace name
              <TextInput
                value={newOrgName}
                onChange={(e) => setNewOrgName(e.target.value)}
                placeholder="Acme AI Team"
                required
                autoFocus
              />
            </label>
            {createOrg.isError && (
              <p role="alert" className="text-xs text-critical">
                {(createOrg.error as Error).message}
              </p>
            )}
            <PrimaryButton type="submit" disabled={createOrg.isPending || !newOrgName.trim()}>
              {createOrg.isPending ? "Creating…" : "Create workspace"}
            </PrimaryButton>
          </form>
        </Modal>
      )}
    </Layout>
  );
}
