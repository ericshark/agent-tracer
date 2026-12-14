import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";

import type { SpanKind, TraceStatus } from "../lib/types";
import { CloseIcon, SearchIcon } from "./icons";

/* ------------------------------------------------------------- status badge
   Status is never color-alone: icon + label always ride together. */

const STATUS_META: Record<TraceStatus, { label: string; icon: string; className: string }> = {
  ok: { label: "OK", icon: "✓", className: "text-good border-good/45 bg-good/10" },
  error: {
    label: "Error",
    icon: "✕",
    className: "text-critical border-critical/45 bg-critical/10",
  },
  running: { label: "Running", icon: "●", className: "text-info border-info/50 bg-info/10" },
};

export function StatusBadge({ status, compact }: { status: TraceStatus; compact?: boolean }) {
  const meta = STATUS_META[status];
  if (compact) {
    return (
      <span
        className={`inline-flex text-xs font-medium ${meta.className.split(" ")[0]}`}
        title={meta.label}
      >
        <span aria-hidden className={status === "running" ? "live-dot" : ""}>
          {meta.icon}
        </span>
      </span>
    );
  }
  return (
    <span
      className={`mono inline-flex min-w-[88px] items-center justify-center gap-1.5 rounded-full border px-2.5 py-[3px] text-[11px] font-medium ${meta.className}`}
      title={meta.label}
    >
      <span aria-hidden className={`text-[9px] ${status === "running" ? "live-dot" : ""}`}>
        {meta.icon}
      </span>
      {meta.label}
    </span>
  );
}

/* --------------------------------------------------------------- kind badge
   Fixed categorical slot per kind (color follows the entity, never rank). */

export const KIND_COLOR: Record<SpanKind, string> = {
  LLM: "var(--series-1)",
  TOOL: "var(--series-2)",
  AGENT: "var(--series-3)",
  CHAIN: "var(--series-4)",
  RETRIEVER: "var(--series-5)",
  EMBEDDING: "var(--series-6)",
  GUARDRAIL: "var(--series-7)",
  UNKNOWN: "var(--series-8)",
};

export function KindBadge({ kind }: { kind: SpanKind }) {
  return (
    <span className="mono inline-flex items-center gap-1.5 text-[10.5px] font-medium tracking-wide text-ink-secondary">
      <span
        aria-hidden
        className="inline-block h-2 w-2 rounded-[2px]"
        style={{ background: KIND_COLOR[kind] ?? KIND_COLOR.UNKNOWN }}
      />
      {kind}
    </span>
  );
}

/* ---------------------------------------------------------------- dot meter
   A dot-matrix progress bar. The boundary column is dithered so the fill
   edge reads as a soft fade rather than a hard stop. */

export function DotMeter({
  value,
  color = "var(--accent)",
  columns = 44,
  rows = 4,
  dot = 3,
  gap = 1,
  className,
  label,
}: {
  value: number;
  color?: string;
  columns?: number;
  rows?: number;
  dot?: number;
  gap?: number;
  className?: string;
  label?: string;
}) {
  const clamped = Math.max(0, Math.min(1, Number.isFinite(value) ? value : 0));
  const filled = clamped * columns;
  const full = Math.floor(filled);
  const pitch = dot + gap;
  const cells: ReactNode[] = [];
  for (let c = 0; c < columns; c++) {
    for (let r = 0; r < rows; r++) {
      const isFull = c < full;
      // Dither the 1–2 columns at the boundary into a checkerboard.
      const isEdge = !isFull && c < Math.ceil(filled) + 1 && (c + r) % 2 === 0;
      cells.push(
        <rect
          key={`${c}-${r}`}
          x={c * pitch}
          y={r * pitch}
          width={dot}
          height={dot}
          rx={0.6}
          fill={isFull || isEdge ? color : "var(--dot-dim)"}
          opacity={isEdge ? 0.7 : 1}
        />,
      );
    }
  }
  return (
    <svg
      width={columns * pitch - gap}
      height={rows * pitch - gap}
      viewBox={`0 0 ${columns * pitch - gap} ${rows * pitch - gap}`}
      className={className}
      role="img"
      aria-label={label ?? `${Math.round(clamped * 100)}%`}
    >
      {cells}
    </svg>
  );
}

/* ---------------------------------------------------------------- icon chip */

export function IconChip({ children }: { children: ReactNode }) {
  return (
    <span className="grid h-7 w-7 shrink-0 place-items-center rounded-md border border-accent/25 bg-accent-soft text-accent">
      {children}
    </span>
  );
}

/* -------------------------------------------------------------- copy button */

export function CopyButton({ text, label }: { text: string; label?: string }) {
  const [copied, setCopied] = useState(false);

  const markCopied = () => {
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };

  const handleCopy = () => {
    const clipboard = typeof navigator !== "undefined" ? navigator.clipboard : undefined;
    if (clipboard && typeof clipboard.writeText === "function") {
      void clipboard
        .writeText(text)
        .then(markCopied)
        .catch(() => {
          /* Clipboard permission denied or unavailable — fail silently without throwing */
        });
      return;
    }
    try {
      const area = document.createElement("textarea");
      area.value = text;
      area.setAttribute("readonly", "");
      area.style.position = "fixed";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.select();
      const ok = document.execCommand?.("copy");
      document.body.removeChild(area);
      if (ok) markCopied();
    } catch {
      /* Fallback unavailable */
    }
  };

  return (
    <button
      type="button"
      onClick={handleCopy}
      className="rounded-md border border-hairline bg-surface-1 px-2 py-1 text-xs text-ink-secondary transition-colors hover:bg-surface-2 hover:text-ink"
    >
      {copied ? "Copied ✓" : (label ?? "Copy")}
    </button>
  );
}

/* ------------------------------------------------------------------ spinner */

export function Spinner({ label }: { label?: string }) {
  return (
    <div className="mono flex items-center gap-2 text-xs text-ink-muted" role="status">
      <span className="inline-block h-3.5 w-3.5 animate-spin rounded-full border-2 border-baseline border-t-accent" />
      {label ?? "Loading…"}
    </div>
  );
}

/* -------------------------------------------------------------- empty state */

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="card flex flex-col items-center gap-2 px-6 py-14 text-center">
      <span aria-hidden className="dot-grid mb-2 h-10 w-24 rounded-md" />
      <p className="mono text-sm font-medium text-ink-secondary">{title}</p>
      {children && <div className="max-w-md text-sm text-ink-muted">{children}</div>}
    </div>
  );
}

/* -------------------------------------------------------------------- modal */

const FOCUSABLE_SELECTOR =
  'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

export function Modal({
  title,
  onClose,
  children,
  wide,
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
  wide?: boolean;
}) {
  const dialogRef = useRef<HTMLDivElement>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    const previouslyFocused =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const dialog = dialogRef.current;

    if (dialog) {
      const autoFocusTarget = dialog.querySelector<HTMLElement>("[autofocus]");
      const focusables = Array.from(dialog.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR));
      const initial = autoFocusTarget ?? focusables[0] ?? dialog;
      initial.focus();
    }

    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        onCloseRef.current();
        return;
      }
      if (event.key === "Tab" && dialogRef.current) {
        const focusables = Array.from(
          dialogRef.current.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR),
        ).filter((el) => el.offsetParent !== null || el.getClientRects().length > 0 || el === document.activeElement);
        if (focusables.length === 0) {
          event.preventDefault();
          dialogRef.current.focus();
          return;
        }
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        const active = document.activeElement;
        if (event.shiftKey) {
          if (active === first || !dialogRef.current.contains(active)) {
            event.preventDefault();
            last.focus();
          }
        } else if (active === last || !dialogRef.current.contains(active)) {
          event.preventDefault();
          first.focus();
        }
      }
    };

    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      if (previouslyFocused && previouslyFocused.isConnected) {
        previouslyFocused.focus();
      }
    };
  }, []);

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/60 p-4 pt-[10vh] backdrop-blur-[2px]"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        tabIndex={-1}
        className={`card max-h-[80vh] w-full ${wide ? "max-w-3xl" : "max-w-lg"} overflow-y-auto p-5 shadow-2xl`}
      >
        <div className="mb-4 flex items-center justify-between">
          <h2 className="mono text-sm font-medium">{title}</h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="rounded p-1 text-ink-muted hover:bg-surface-2 hover:text-ink"
          >
            <CloseIcon size={14} />
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}

/* --------------------------------------------------------------------- menu
   Small popover anchored to a trigger; closes on outside click or Escape. */

export function Menu({
  trigger,
  children,
  align = "right",
  placement = "bottom",
  label,
  triggerClassName,
  menuClassName,
}: {
  trigger: ReactNode;
  children: (close: () => void) => ReactNode;
  align?: "left" | "right";
  placement?: "bottom" | "top";
  label: string;
  triggerClassName?: string;
  menuClassName?: string;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;

    const items = () =>
      Array.from(menuRef.current?.querySelectorAll<HTMLElement>('[role="menuitem"]:not([disabled])') ?? []);

    const initialItems = items();
    (initialItems.find((item) => item.ariaCurrent === "true") ?? initialItems[0])?.focus();

    let prefix = "";
    let lastTyped = 0;

    const onDown = (event: MouseEvent) => {
      if (ref.current && !ref.current.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Tab") {
        setOpen(false);
        triggerRef.current?.focus();
        return;
      }
      if (event.key === "Escape") {
        event.preventDefault();
        setOpen(false);
        triggerRef.current?.focus();
        return;
      }
      const list = items();
      if (list.length === 0) return;
      const currentIdx = list.indexOf(document.activeElement as HTMLElement);
      if (event.key === "ArrowDown") {
        event.preventDefault();
        const next = currentIdx < 0 ? 0 : (currentIdx + 1) % list.length;
        list[next]?.focus();
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        const prev = currentIdx <= 0 ? list.length - 1 : currentIdx - 1;
        list[prev]?.focus();
      } else if (event.key === "Home") {
        event.preventDefault();
        list[0]?.focus();
      } else if (event.key === "End") {
        event.preventDefault();
        list[list.length - 1]?.focus();
      } else if (event.key.length === 1 && event.key !== " " && !event.ctrlKey && !event.metaKey && !event.altKey) {
        const key = event.key.toLowerCase();
        prefix = event.timeStamp - lastTyped < 600 && prefix !== key ? prefix + key : key;
        lastTyped = event.timeStamp;
        const start = prefix.length > 1 ? Math.max(currentIdx, 0) : currentIdx + 1;
        const ordered = [...list.slice(start), ...list.slice(0, start)];
        ordered.find((item) => item.textContent?.trim().toLowerCase().startsWith(prefix))?.focus();
      }
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const close = () => {
    setOpen(false);
    triggerRef.current?.focus();
  };

  return (
    <div ref={ref} className="relative">
      <button
        ref={triggerRef}
        type="button"
        aria-label={label}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        onKeyDown={(event) => {
          if (!open && (event.key === "ArrowDown" || event.key === "ArrowUp")) {
            event.preventDefault();
            setOpen(true);
          }
        }}
        className={triggerClassName}
      >
        {trigger}
      </button>
      {open && (
        <div
          ref={menuRef}
          role="menu"
          className={`absolute z-40 ${menuClassName ?? "min-w-40"} rounded-lg border border-hairline bg-surface-2 p-1 shadow-xl ${
            align === "right" ? "right-0" : "left-0"
          } ${placement === "bottom" ? "top-full mt-1.5" : "bottom-full mb-1.5"}`}
        >
          {children(close)}
        </div>
      )}
    </div>
  );
}

export function MenuItem({
  onSelect,
  active,
  children,
}: {
  onSelect: () => void;
  active?: boolean;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      role="menuitem"
      aria-current={active || undefined}
      tabIndex={-1}
      onClick={onSelect}
      className={`flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-xs transition-colors hover:bg-surface-3 ${
        active ? "text-accent" : "text-ink-secondary hover:text-ink"
      }`}
    >
      {children}
    </button>
  );
}

/* ------------------------------------------------------------------ buttons */

export function PrimaryButton(props: React.ButtonHTMLAttributes<HTMLButtonElement>) {
  const { className, ...rest } = props;
  return (
    <button
      {...rest}
      className={`inline-flex items-center justify-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-sm font-medium text-accent-ink transition-colors hover:bg-accent-strong disabled:cursor-not-allowed disabled:opacity-50 ${className ?? ""}`}
    />
  );
}

export function GhostButton(props: React.ButtonHTMLAttributes<HTMLButtonElement>) {
  const { className, ...rest } = props;
  return (
    <button
      {...rest}
      className={`inline-flex items-center justify-center gap-1.5 rounded-lg border border-hairline bg-surface-2 px-3 py-1.5 text-sm text-ink transition-colors hover:bg-surface-3 disabled:cursor-not-allowed disabled:opacity-50 ${className ?? ""}`}
    />
  );
}

const PRIMARY_CLS =
  "inline-flex items-center justify-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-sm font-medium text-accent-ink transition-colors hover:bg-accent-strong";
const GHOST_CLS =
  "inline-flex items-center justify-center gap-1.5 rounded-lg border border-hairline bg-surface-2 px-3 py-1.5 text-sm text-ink transition-colors hover:bg-surface-3";

/** Router link styled like PrimaryButton / GhostButton. */
export function LinkButton({
  to,
  variant = "primary",
  className,
  children,
}: {
  to: string;
  variant?: "primary" | "ghost";
  className?: string;
  children: ReactNode;
}) {
  return (
    <Link to={to} className={`${variant === "primary" ? PRIMARY_CLS : GHOST_CLS} ${className ?? ""}`}>
      {children}
    </Link>
  );
}

export function TextInput(props: React.InputHTMLAttributes<HTMLInputElement>) {
  const { className, ...rest } = props;
  return (
    <input
      {...rest}
      className={`rounded-lg border border-hairline bg-surface-2 px-3 py-1.5 text-sm text-ink placeholder:text-ink-muted focus:border-accent/60 ${className ?? ""}`}
    />
  );
}

export function SearchInput({ className, ...rest }: React.InputHTMLAttributes<HTMLInputElement>) {
  return (
    <label
      className={`flex items-center gap-2 rounded-lg border border-hairline bg-surface-2 px-2.5 py-1.5 text-ink-muted focus-within:border-accent/60 focus-within:ring-2 focus-within:ring-accent/40 ${className ?? ""}`}
    >
      <SearchIcon size={14} className="shrink-0" />
      <input
        type="search"
        {...rest}
        className="w-full min-w-0 bg-transparent text-xs text-ink placeholder:text-ink-muted focus:outline-none"
      />
    </label>
  );
}
