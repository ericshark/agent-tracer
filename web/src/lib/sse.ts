import type { LiveEvent } from "./types";

/**
 * Parse a single SSE event block according to the EventSource spec:
 * collect every `data:` line, strip one optional leading space, and join with `\n`.
 */
export function parseSseBlock(block: string): string | null {
  const dataLines: string[] = [];
  for (const rawLine of block.split(/\r?\n/)) {
    if (rawLine.startsWith("data:")) {
      const rest = rawLine.slice(5);
      dataLines.push(rest.startsWith(" ") ? rest.slice(1) : rest);
    }
  }
  return dataLines.length > 0 ? dataLines.join("\n") : null;
}

/**
 * Fetch-based SSE client using the same-origin session cookie.
 * Reconnects with exponential backoff on network errors / 5xx until aborted,
 * and stops immediately on terminal auth/not-found errors (401/403/404).
 */
export function subscribeLive(
  projectId: string,
  onEvent: (event: LiveEvent) => void,
  options: { traceId?: string; onStatus?: (connected: boolean) => void } = {},
): () => void {
  const controller = new AbortController();
  let stopped = false;
  let backoff = 1000;

  const url = new URL(`/api/projects/${projectId}/events`, window.location.origin);
  if (options.traceId) url.searchParams.set("trace_id", options.traceId);

  async function connect(): Promise<void> {
    while (!stopped) {
      try {
        const response = await fetch(url, {
          credentials: "same-origin",
          signal: controller.signal,
        });
        if (response.status === 401) {
          options.onStatus?.(false);
          window.dispatchEvent(new Event("at-unauthorized"));
          return;
        }
        if (response.status === 403 || response.status === 404) {
          options.onStatus?.(false);
          return;
        }
        if (!response.ok || !response.body) throw new Error(`SSE ${response.status}`);
        options.onStatus?.(true);
        backoff = 1000;

        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        for (;;) {
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const parts = buffer.split(/\r?\n\r?\n/);
          buffer = parts.pop() ?? "";
          for (const part of parts) {
            const payload = parseSseBlock(part);
            if (!payload) continue;
            try {
              onEvent(JSON.parse(payload) as LiveEvent);
            } catch {
              /* skip malformed frame */
            }
          }
        }
      } catch {
        if (stopped) return;
      }
      options.onStatus?.(false);
      if (stopped) return;
      await new Promise((resolve) => setTimeout(resolve, backoff));
      backoff = Math.min(backoff * 2, 15_000);
    }
  }

  void connect();
  return () => {
    stopped = true;
    controller.abort();
    options.onStatus?.(false);
  };
}
