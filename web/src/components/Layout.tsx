import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";

import { api, ApiError } from "../lib/api";
import { formatCost, formatDuration, formatTokens } from "../lib/format";
import type { StatsBucket } from "../lib/types";
import { useAuth } from "../state/auth";
import {
  CheckCircleIcon,
  ChevronDownIcon,
  ChevronsLeftIcon,
  CompareIcon,
  DatabaseIcon,
  FlaskIcon,
  GaugeIcon,
  FolderIcon,
  GearIcon,
  GridIcon,
  LogoMark,
  LogoutIcon,
  MenuIcon,
  MessagesIcon,
  MoonIcon,
  MoreIcon,
  SearchIcon,
  SparklesIcon,
  SunIcon,
  UsersIcon,
} from "./icons";
import { useTheme } from "../lib/theme";
import { Menu, MenuItem, Modal, PrimaryButton, TextInput } from "./ui";

function readPref(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writePref(key: string, value: string) {
  try {
    localStorage.setItem(key, value);
  } catch {
    /* private mode */
  }
}

type TraceSearch = {
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
};

export function Layout({
  title,
  traceSearch,
  actions,
  children,
}: {
  title: string;
  traceSearch?: TraceSearch;
  actions?: ReactNode;
  children: ReactNode;
}) {
  const [collapsed, setCollapsed] = useState(() => readPref("at-sidebar") === "collapsed");
  const [drawerOpen, setDrawerOpen] = useState(false);
  const location = useLocation();

  useEffect(() => {
    writePref("at-sidebar", collapsed ? "collapsed" : "expanded");
  }, [collapsed]);

  // Close the mobile drawer whenever the route changes.
  useEffect(() => setDrawerOpen(false), [location.pathname]);

  return (
    <div className="flex min-h-full">
      {drawerOpen && (
        <div
          className="fixed inset-0 z-40 bg-black/60 md:hidden"
          onClick={() => setDrawerOpen(false)}
          aria-hidden
        />
      )}
      <Sidebar
        collapsed={collapsed}
        drawerOpen={drawerOpen}
        onToggleCollapsed={() => setCollapsed((c) => !c)}
      />

      <div className="flex min-w-0 flex-1 flex-col">
        <TopBar
          title={title}
          traceSearch={traceSearch}
          actions={actions}
          onOpenDrawer={() => setDrawerOpen(true)}
        />
        <main className="flex-1 px-4 py-5 md:px-6">{children}</main>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ top bar */

function TopBar({
  title,
  traceSearch,
  actions,
  onOpenDrawer,
}: {
  title: string;
  traceSearch?: TraceSearch;
  actions?: ReactNode;
  onOpenDrawer: () => void;
}) {
  const { projectId } = useParams();
  const navigate = useNavigate();
  const [traceQuery, setTraceQuery] = useState("");
  const [spanQuery, setSpanQuery] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [searchMode, setSearchMode] = useState<"traces" | "spans">("traces");
  const query = searchMode === "spans" ? spanQuery : traceSearch?.value ?? traceQuery;
  const setQuery = searchMode === "spans" ? setSpanQuery : traceSearch?.onChange ?? setTraceQuery;
  const [popoverOpen, setPopoverOpen] = useState(false);
  const searchBoxRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const timer = setTimeout(() => setDebouncedQuery(spanQuery.trim()), 250);
    return () => clearTimeout(timer);
  }, [spanQuery]);

  useEffect(() => {
    const onPointerDown = (e: MouseEvent) => {
      if (searchBoxRef.current && !searchBoxRef.current.contains(e.target as Node)) {
        setPopoverOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setPopoverOpen(false);
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, []);

  const spanResults = useQuery({
    queryKey: ["span-search", projectId, debouncedQuery],
    queryFn: () => api.searchSpans(projectId!, { q: debouncedQuery, limit: 12 }),
    enabled: !!projectId && searchMode === "spans" && debouncedQuery.length >= 2,
  });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!projectId) return;
    const q = query.trim();
    if (searchMode === "spans") {
      setDebouncedQuery(q);
      setPopoverOpen(q.length >= 2);
      return;
    }
    if (traceSearch) {
      traceSearch.onChange(q);
      traceSearch.onSubmit();
      return;
    }
    navigate(q ? `/projects/${projectId}?q=${encodeURIComponent(q)}` : `/projects/${projectId}`);
  };

  return (
    <header className="sticky top-0 z-30 border-b border-hairline bg-page/85 backdrop-blur">
      <div className="flex min-h-14 flex-wrap items-center gap-x-3 gap-y-2 px-4 py-2.5 md:px-6">
        <button
          type="button"
          onClick={onOpenDrawer}
          aria-label="Open navigation"
          className="-ml-1 rounded-md p-1.5 text-ink-secondary hover:bg-surface-2 md:hidden"
        >
          <MenuIcon size={18} />
        </button>
        <h1 className="title-bracket truncate text-[15px] text-ink">{title}</h1>

        <div className="ml-auto flex min-w-0 items-center gap-2">
          {actions}
        </div>
        {projectId && (
          <div ref={searchBoxRef} className="relative w-full min-w-0 lg:w-auto">
            <form onSubmit={submit} role="search" className="flex items-center gap-1.5">
              <div className="inline-flex rounded-lg border border-hairline bg-surface-1 p-0.5 text-[10.5px]">
                {(
                  [
                    ["traces", "Traces"],
                    ["spans", "Spans"],
                  ] as const
                ).map(([mode, label]) => (
                  <button
                    key={mode}
                    type="button"
                    aria-pressed={searchMode === mode}
                    onClick={() => {
                      setSearchMode(mode);
                      if (mode === "spans" && spanQuery.trim().length >= 2) setPopoverOpen(true);
                      else setPopoverOpen(false);
                    }}
                    className={`mono rounded-md px-2 py-0.5 transition-colors ${
                      searchMode === mode
                        ? "bg-surface-2 text-ink"
                        : "text-ink-muted hover:text-ink"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
              <label className="flex min-w-0 flex-1 items-center gap-2 rounded-lg lg:w-56 border border-hairline bg-surface-1 px-2.5 py-1.5 text-ink-muted focus-within:border-accent/60">
                <SearchIcon size={14} className="shrink-0" />
                <input
                  type="search"
                  value={query}
                  onFocus={() => {
                    if (searchMode === "spans" && debouncedQuery.length >= 2) {
                      setPopoverOpen(true);
                    }
                  }}
                  onChange={(e) => {
                    setQuery(e.target.value);
                    if (searchMode === "spans") setPopoverOpen(e.target.value.trim().length >= 2);
                  }}
                  placeholder={
                    searchMode === "spans" ? "Search span content…" : "Search traces…"
                  }
                  aria-label={searchMode === "spans" ? "Search spans" : "Search traces"}
                  className="w-full min-w-0 bg-transparent text-xs text-ink placeholder:text-ink-muted focus:outline-none"
                />
              </label>
            </form>

            {searchMode === "spans" && popoverOpen && debouncedQuery.length >= 2 && (
              <div
                role="region"
                aria-label="Span search results"
                className="card panel-scroll absolute right-0 z-50 mt-2 max-h-[min(24rem,60dvh)] w-[min(420px,100%)] lg:w-[420px] overflow-y-auto p-2 shadow-2xl"
              >
                {spanResults.isLoading ? (
                  <p className="px-2 py-3 text-xs text-ink-muted">Searching spans…</p>
                ) : spanResults.isError ? (
                  <p role="alert" className="px-2 py-3 text-xs text-critical">Could not load spans. Try again.</p>
                ) : (spanResults.data?.items.length ?? 0) === 0 ? (
                  <p className="px-2 py-3 text-xs text-ink-muted">
                    No matching spans for &ldquo;{debouncedQuery}&rdquo;.
                  </p>
                ) : (
                  <>
                    <p className="mono px-2 py-1 text-[10.5px] text-ink-muted">
                      {spanResults.data!.total} span hit
                      {spanResults.data!.total === 1 ? "" : "s"}
                    </p>
                    <ul className="flex flex-col gap-1">
                      {spanResults.data!.items.map((hit) => (
                        <li key={hit.span_pk}>
                          <Link
                            to={`/projects/${projectId}/traces/${hit.trace_pk}?span=${hit.span_id}`}
                            onClick={() => setPopoverOpen(false)}
                            className="block rounded-lg border border-transparent px-2.5 py-2 hover:border-hairline hover:bg-surface-2"
                          >
                            <div className="mono flex items-center gap-2 text-xs">
                              <span className="truncate font-medium text-ink">{hit.name}</span>
                              <span className="rounded bg-surface-1 px-1 py-0.5 text-[10px] text-ink-muted">
                                {hit.kind}
                              </span>
                              {hit.duration_ms !== null && (
                                <span className="ml-auto text-[10.5px] text-ink-muted tabular-nums">
                                  {formatDuration(hit.duration_ms)}
                                </span>
                              )}
                            </div>
                            <p className="mono mt-0.5 truncate text-[10.5px] text-ink-muted">
                              {hit.trace_name} · {hit.trace_id.slice(0, 8)}
                            </p>
                            {hit.snippet && (
                              <p className="mt-1 line-clamp-2 text-[11px] text-ink-secondary">
                                {hit.snippet}
                              </p>
                            )}
                          </Link>
                        </li>
                      ))}
                    </ul>
                  </>
                )}
              </div>
            )}
          </div>
        )}
      </div>
    </header>
  );
}

/* ------------------------------------------------------------------ sidebar */

function Sidebar({
  collapsed,
  drawerOpen,
  onToggleCollapsed,
}: {
  collapsed: boolean;
  drawerOpen: boolean;
  onToggleCollapsed: () => void;
}) {
  const { projectId } = useParams();
  const location = useLocation();
  const navigate = useNavigate();
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.listProjects });

  const projectList = projects.data ?? [];
  const currentProject = projectList.find((project) => project.id === projectId);
  const path = location.pathname;
  const onCompare = path.endsWith(`/${projectId}/compare`);
  // First path segment after the project id decides which nav item is lit.
  const segment = path.split("/")[3] ?? "";
  const section = onCompare
    ? "compare"
    : [
          "sessions",
          "playground",
          "datasets",
          "experiments",
          "evaluators",
          "team",
          "settings",
        ].includes(segment)
      ? segment
      : "overview";

  // The mobile drawer always shows the full sidebar.
  const narrow = collapsed && !drawerOpen;

  return (
    <aside
      className={`fixed inset-y-0 left-0 z-50 flex w-60 shrink-0 flex-col border-r border-hairline bg-page transition-[transform,width] duration-200 md:sticky md:top-0 md:h-screen md:translate-x-0 ${
        drawerOpen ? "translate-x-0" : "-translate-x-full"
      } ${collapsed ? "md:w-[68px]" : "md:w-60"}`}
      aria-label="Primary"
    >
      <div className="flex h-14 shrink-0 items-center justify-between border-b border-hairline px-4">
        <Link
          to="/projects"
          className="flex items-center gap-2.5 text-ink"
          aria-label="Agent Tracer home"
        >
          <LogoMark size={22} className="text-ink-secondary" />
          <span className={`mono text-sm font-medium tracking-tight ${narrow ? "md:hidden" : ""}`}>
            agent-tracer
          </span>
        </Link>
        <button
          type="button"
          onClick={onToggleCollapsed}
          aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          className={`hidden rounded-md p-1 text-ink-muted hover:bg-surface-2 hover:text-ink md:block ${
            narrow
              ? "md:absolute md:-right-3 md:top-4 md:border md:border-hairline md:bg-surface-1"
              : ""
          }`}
        >
          <ChevronsLeftIcon size={14} className={collapsed ? "rotate-180" : ""} />
        </button>
      </div>

      <nav className="panel-scroll flex-1 overflow-y-auto px-2 py-3">
        <NavItem
          to="/projects"
          icon={<FolderIcon />}
          label="Projects"
          active={path === "/projects"}
          narrow={narrow}
        />
        {!projectId && (
          <NavItem
            to="/team"
            icon={<UsersIcon />}
            label="Team"
            active={path === "/team"}
            narrow={narrow}
          />
        )}

        {projectId && (
          <>
            <div className="my-3 border-t border-hairline" />
            <SectionLabel narrow={narrow}>Project</SectionLabel>
            {!narrow && projectList.length > 0 && (
              <div className="mb-2">
                <Menu
                  label={currentProject ? `Switch project, current project ${currentProject.name}` : "Switch project"}
                  align="left"
                  triggerClassName="group mono flex w-full items-center gap-2 rounded-lg border border-hairline bg-surface-1 px-2.5 py-2 text-left text-xs text-ink hover:bg-surface-2 aria-expanded:border-accent/60"
                  menuClassName="panel-scroll mono max-h-[min(18rem,45dvh)] w-full overflow-y-auto overscroll-contain"
                  trigger={
                    <>
                      <span className="flex-1 truncate" title={currentProject?.name}>
                        {currentProject?.name ?? "Switch project"}
                      </span>
                      <ChevronDownIcon size={13} className="shrink-0 text-ink-muted group-aria-expanded:rotate-180" />
                    </>
                  }
                >
                  {(close) =>
                    projectList.map((project) => (
                      <MenuItem
                        key={project.id}
                        active={project.id === projectId}
                        onSelect={() => {
                          close();
                          if (project.id !== projectId) navigate(`/projects/${project.id}`);
                        }}
                      >
                        <span className="flex-1 py-1 wrap-anywhere">{project.name}</span>
                        {project.id === projectId && <CheckCircleIcon size={15} className="shrink-0" />}
                      </MenuItem>
                    ))
                  }
                </Menu>
              </div>
            )}
            <NavItem
              to={`/projects/${projectId}`}
              icon={<GridIcon />}
              label="Overview"
              active={section === "overview"}
              narrow={narrow}
            />
            <NavItem
              to={`/projects/${projectId}/sessions`}
              icon={<MessagesIcon />}
              label="Sessions"
              active={section === "sessions"}
              narrow={narrow}
            />
            <NavItem
              to={`/projects/${projectId}/playground`}
              icon={<SparklesIcon />}
              label="Playground"
              active={section === "playground"}
              narrow={narrow}
            />
            {onCompare && (
              <NavItem
                to={`${path}${location.search}`}
                icon={<CompareIcon />}
                label="Compare"
                active
                narrow={narrow}
              />
            )}
            <div className="my-3 border-t border-hairline" />
            <SectionLabel narrow={narrow}>Evaluate</SectionLabel>
            <NavItem
              to={`/projects/${projectId}/datasets`}
              icon={<DatabaseIcon />}
              label="Datasets"
              active={section === "datasets"}
              narrow={narrow}
            />
            <NavItem
              to={`/projects/${projectId}/experiments`}
              icon={<FlaskIcon />}
              label="Experiments"
              active={section === "experiments"}
              narrow={narrow}
            />
            <NavItem
              to={`/projects/${projectId}/evaluators`}
              icon={<GaugeIcon />}
              label="Evaluators"
              active={section === "evaluators"}
              narrow={narrow}
            />
            <div className="my-3 border-t border-hairline" />
            <NavItem
              to={`/projects/${projectId}/team`}
              icon={<UsersIcon />}
              label="Team"
              active={section === "team"}
              narrow={narrow}
            />
            <NavItem
              to={`/projects/${projectId}/settings`}
              icon={<GearIcon />}
              label="Settings"
              active={section === "settings"}
              narrow={narrow}
            />
          </>
        )}
      </nav>

      <div className="flex shrink-0 flex-col gap-2 p-2">
        {projectId && !narrow && <SpendCard projectId={projectId} />}
        <UserCard narrow={narrow} />
      </div>
    </aside>
  );
}

function SectionLabel({ children, narrow }: { children: ReactNode; narrow: boolean }) {
  if (narrow) return null;
  return (
    <p className="mb-1.5 px-2.5 text-[10px] font-medium tracking-[0.08em] text-ink-muted uppercase">
      {children}
    </p>
  );
}

function NavItem({
  to,
  icon,
  label,
  active,
  narrow,
}: {
  to: string;
  icon: ReactNode;
  label: string;
  active: boolean;
  narrow: boolean;
}) {
  return (
    <Link
      to={to}
      title={narrow ? label : undefined}
      aria-current={active ? "page" : undefined}
      className={`mb-0.5 flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm transition-colors ${
        active ? "nav-active text-ink" : "text-ink-secondary hover:bg-surface-1 hover:text-ink"
      } ${narrow ? "md:justify-center md:px-0" : ""}`}
    >
      <span className={`shrink-0 ${active ? "text-ink" : "text-ink-muted"}`}>{icon}</span>
      <span className={narrow ? "md:hidden" : ""}>{label}</span>
    </Link>
  );
}

/* --------------------------------------------------------------- spend card
   24h spend with a dot-matrix sparkline of cost per bucket. Shares the cache
   entry with the overview page's 24h stats query. */

function SpendCard({ projectId }: { projectId: string }) {
  const stats = useQuery({
    queryKey: ["stats", projectId, 24],
    queryFn: () => api.projectStats(projectId, 24),
    refetchInterval: 60_000,
  });
  if (!stats.data) return null;
  const tokens = stats.data.total_input_tokens + stats.data.total_output_tokens;

  return (
    <div className="card hatch overflow-hidden px-3 py-2.5">
      <p className="text-[10px] font-medium tracking-[0.08em] text-ink-secondary uppercase">
        Spend · 24h
      </p>
      <p className="mono mt-1 text-base text-ink">{formatCost(stats.data.total_cost_usd)}</p>
      <CostSparkline buckets={stats.data.buckets} />
      <div className="mono mt-1.5 flex justify-between text-[10px] text-ink-muted">
        <span>{formatTokens(tokens)} tokens</span>
        <span>{stats.data.trace_count} traces</span>
      </div>
    </div>
  );
}

function CostSparkline({ buckets }: { buckets: StatsBucket[] }) {
  const rows = 4;
  const pitch = 4;
  const max = Math.max(0, ...buckets.map((b) => b.cost_usd));
  return (
    <svg
      viewBox={`0 0 ${buckets.length * pitch} ${rows * pitch}`}
      className="mt-2 h-4 w-full"
      preserveAspectRatio="none"
      role="img"
      aria-label="Spend per hour over the last 24 hours"
    >
      {buckets.map((b, c) => {
        const level = max > 0 ? Math.ceil((b.cost_usd / max) * rows) : 0;
        return Array.from({ length: rows }, (_, r) => (
          <rect
            key={`${c}-${r}`}
            x={c * pitch}
            y={(rows - 1 - r) * pitch}
            width={pitch - 1}
            height={pitch - 1}
            rx={0.5}
            fill={r < level ? "var(--accent)" : "var(--dot-dim)"}
          />
        ));
      })}
    </svg>
  );
}

/* ---------------------------------------------------------------- user card */

function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return "?";
  return (parts[0][0] + (parts[1]?.[0] ?? parts[0][1] ?? "")).toUpperCase();
}

function UserCard({ narrow }: { narrow: boolean }) {
  const { user, signOut, deleteAccount } = useAuth();
  const [accountError, setAccountError] = useState("");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [password, setPassword] = useState("");
  const [confirmEmail, setConfirmEmail] = useState("");
  const [deleting, setDeleting] = useState(false);
  const navigate = useNavigate();
  const [theme, toggleTheme] = useTheme();
  if (!user) return null;

  const avatar = (
    <span className="mono grid h-8 w-8 shrink-0 place-items-center rounded-md border border-hairline bg-surface-2 text-xs font-medium text-ink">
      {initials(user.name)}
    </span>
  );

  return (
    <div className={`card flex items-center gap-2.5 ${narrow ? "justify-center p-1.5" : "p-2"}`}>
      {!narrow && (
        <>
          {avatar}
          <span className="min-w-0 flex-1">
            <span className="block truncate text-xs font-medium text-ink">{user.name}</span>
            <span className="block truncate text-[10px] text-ink-muted">{user.email}</span>
          </span>
        </>
      )}
      <Menu
        label="Account menu"
        align={narrow ? "left" : "right"}
        placement="top"
        triggerClassName="grid place-items-center rounded-md p-1 text-ink-muted hover:bg-surface-2 hover:text-ink"
        trigger={narrow ? avatar : <MoreIcon size={16} />}
      >
        {(close) => (
          <>
            <MenuItem
              onSelect={() => {
                toggleTheme();
                close();
              }}
            >
              {theme === "dark" ? <SunIcon size={14} /> : <MoonIcon size={14} />}
              {theme === "dark" ? "Light theme" : "Dark theme"}
            </MenuItem>
            <MenuItem
              onSelect={() => {
                close();
                void signOut().then(() => navigate("/login")).catch(() =>
                  setAccountError("Sign out failed. Please try again."),
                );
              }}
            >
              <LogoutIcon size={14} />
              Sign out
            </MenuItem>
            <MenuItem onSelect={() => {
              close();
              setAccountError("");
              setConfirmDelete(true);
            }}>
              Delete account
            </MenuItem>
          </>
        )}
      </Menu>
      {!confirmDelete && accountError && <span role="alert" className="text-xs">{accountError}</span>}
      {confirmDelete && (
        <Modal title="Delete account" onClose={() => {
          if (!deleting) {
            setConfirmDelete(false);
            setPassword("");
            setConfirmEmail("");
            setAccountError("");
          }
        }}>
          <p className="text-sm">This permanently deletes your account and projects in workspaces where you are the only member.</p>
          <form className="mt-4 flex flex-col gap-3" onSubmit={(event) => {
            event.preventDefault();
            const canSubmit = user.has_password
              ? Boolean(password)
              : confirmEmail.trim().toLowerCase() === user.email.toLowerCase();
            if (deleting || !canSubmit) return;
            setDeleting(true);
            setAccountError("");
            const payload = user.has_password
              ? { password }
              : { confirm_email: confirmEmail.trim() };
            void deleteAccount(payload).then(() => navigate("/login")).catch((error) =>
              setAccountError(error instanceof ApiError ? error.message : "Could not delete your account. Please try again."),
            ).finally(() => setDeleting(false));
          }}>
            {user.has_password ? (
              <TextInput aria-label="Confirm password" type="password" autoComplete="current-password"
                value={password} onChange={(event) => setPassword(event.target.value)} required />
            ) : (
              <label className="flex flex-col gap-1.5 text-xs text-ink-secondary">
                Type <span className="mono text-ink">{user.email}</span> to confirm
                <TextInput
                  aria-label="Confirm email"
                  type="email"
                  spellCheck={false}
                  placeholder={user.email}
                  value={confirmEmail}
                  onChange={(event) => setConfirmEmail(event.target.value)}
                  required
                />
              </label>
            )}
            {accountError && <p role="alert" className="text-xs text-critical">{accountError}</p>}
            <PrimaryButton
              type="submit"
              disabled={
                deleting ||
                (user.has_password
                  ? !password
                  : confirmEmail.trim().toLowerCase() !== user.email.toLowerCase())
              }
            >
              {deleting ? "Deleting…" : "Permanently delete account"}
            </PrimaryButton>
          </form>
        </Modal>
      )}
    </div>
  );
}
