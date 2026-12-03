import { useMemo } from "react";

import { CopyButton } from "./ui";

export function JsonView({ value, maxHeight = 320 }: { value: unknown; maxHeight?: number }) {
  const text = useMemo(() => {
    if (value === null || value === undefined) return "null";
    if (typeof value === "string") return value;
    try {
      return JSON.stringify(value, null, 2);
    } catch {
      return String(value);
    }
  }, [value]);

  return (
    <div className="relative">
      <div className="absolute right-2 top-2 z-10">
        <CopyButton text={text} />
      </div>
      <pre
        className="mono panel-scroll overflow-auto whitespace-pre-wrap break-words rounded-lg border border-hairline bg-page p-3 text-xs leading-relaxed text-ink-secondary"
        style={{ maxHeight }}
      >
        {text}
      </pre>
    </div>
  );
}

export interface ToolCallLike {
  id?: string;
  type?: string;
  name?: string;
  input?: unknown;
  function?: {
    name?: string;
    arguments?: unknown;
  };
}

export interface MessageLike {
  role?: string;
  content?: unknown;
  tool_calls?: ToolCallLike[] | null;
}

interface NormalizedToolCall {
  id?: string;
  name: string;
  args: string;
}

function formatToolArgs(raw: unknown): string {
  if (raw === undefined || raw === null || raw === "") return "{}";
  if (typeof raw === "string") {
    try {
      return JSON.stringify(JSON.parse(raw), null, 2);
    } catch {
      return raw;
    }
  }
  try {
    return JSON.stringify(raw, null, 2);
  } catch {
    return String(raw);
  }
}

function normalizeToolCalls(toolCalls?: ToolCallLike[] | null): NormalizedToolCall[] {
  if (!Array.isArray(toolCalls) || toolCalls.length === 0) return [];
  return toolCalls.map((tc) => {
    if (tc.function && typeof tc.function === "object") {
      return {
        id: tc.id,
        name: tc.function.name ?? tc.name ?? "tool_call",
        args: formatToolArgs(tc.function.arguments),
      };
    }
    return {
      id: tc.id,
      name: tc.name ?? "tool_call",
      args: formatToolArgs(tc.input),
    };
  });
}

export function MessageList({
  messages,
  system,
}: {
  messages: MessageLike[];
  system?: string | null;
}) {
  return (
    <div className="flex flex-col gap-2">
      {system && <MessageBubble role="system" content={system} />}
      {messages.map((message, i) => (
        <MessageBubble
          key={i}
          role={message.role ?? "user"}
          content={message.content}
          toolCalls={message.tool_calls}
        />
      ))}
    </div>
  );
}

export function MessageBubble({
  role,
  content,
  toolCalls,
}: {
  role: string;
  content: unknown;
  toolCalls?: ToolCallLike[] | null;
}) {
  const text =
    typeof content === "string" ? content : content == null ? "" : JSON.stringify(content, null, 2);
  const calls = normalizeToolCalls(toolCalls);
  const roleStyles: Record<string, string> = {
    system: "border-l-2 border-baseline",
    user: "border-l-2",
    assistant: "border-l-2",
  };
  const roleBorder: Record<string, string> = {
    user: "var(--series-3)",
    assistant: "var(--series-1)",
    system: "var(--baseline)",
    tool: "var(--series-2)",
  };
  return (
    <div
      className={`rounded-lg border border-hairline bg-surface-2/60 px-3 py-2 ${roleStyles[role] ?? "border-l-2"}`}
      style={{ borderLeftColor: roleBorder[role] ?? "var(--series-8)" }}
    >
      <p className="mono mb-1 text-[10px] font-medium tracking-wider text-ink-muted uppercase">
        {role}
      </p>
      {text !== "" && (
        <p className="mono whitespace-pre-wrap break-words text-xs leading-relaxed text-ink-secondary">
          {text}
        </p>
      )}
      {calls.length > 0 && (
        <div className={`flex flex-col gap-2 ${text !== "" ? "mt-2" : ""}`}>
          {calls.map((call, idx) => (
            <div
              key={call.id ?? `${call.name}-${idx}`}
              className="rounded-md border border-hairline bg-page/80 px-2.5 py-2"
            >
              <div className="mono flex flex-wrap items-center gap-2 text-[11px]">
                <span className="rounded bg-surface-2 px-1.5 py-0.5 text-[10px] font-medium tracking-wide text-warning uppercase">
                  tool call
                </span>
                <span className="font-medium text-ink">{call.name}</span>
                {call.id && <span className="ml-auto text-[10px] text-ink-muted">{call.id}</span>}
              </div>
              <pre className="mono panel-scroll mt-1.5 max-h-48 overflow-auto whitespace-pre-wrap break-words text-[11px] leading-relaxed text-ink-secondary">
                {call.args}
              </pre>
            </div>
          ))}
        </div>
      )}
      {text === "" && calls.length === 0 && (
        <p className="mono text-xs text-ink-muted italic">(empty message)</p>
      )}
    </div>
  );
}

/** Heuristic: does this span input look like an LLM chat payload? */
export function asChatInput(
  value: unknown,
): { messages: MessageLike[]; system: string | null } | null {
  if (value && typeof value === "object" && !Array.isArray(value)) {
    const obj = value as { messages?: unknown; system?: unknown };
    if (Array.isArray(obj.messages)) {
      return {
        messages: obj.messages as MessageLike[],
        system: typeof obj.system === "string" ? obj.system : null,
      };
    }
  }
  if (Array.isArray(value) && value.every((m) => m && typeof m === "object" && "role" in m)) {
    return { messages: value as MessageLike[], system: null };
  }
  return null;
}

/** Heuristic: does this output look like a single assistant message? */
export function asChatOutput(value: unknown): MessageLike | null {
  if (value && typeof value === "object" && !Array.isArray(value)) {
    const obj = value as MessageLike;
    if (typeof obj.role === "string" && ("content" in obj || Array.isArray(obj.tool_calls))) {
      return obj;
    }
  }
  return null;
}
