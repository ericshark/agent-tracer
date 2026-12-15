import { useState } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ErrorBoundary } from "../components/ErrorBoundary";
import { asChatInput, asChatOutput, MessageBubble, MessageList } from "../components/JsonView";
import { DuelSummaryBar, RunOutcomeSection } from "../components/RunOutcome";
import { ClaimBreakdown } from "../components/Scores";
import { niceMax, TracesChart } from "../components/TracesChart";
import { CopyButton, Menu, MenuItem, Modal, StatusBadge } from "../components/ui";
import { Waterfall } from "../components/Waterfall";
import { extractSpanPrompt } from "../lib/spanTree";
import { parseSseBlock, subscribeLive } from "../lib/sse";
import type { Span, StatsBucket, TraceSummary } from "../lib/types";

describe("chat payload heuristics", () => {
  it("detects the native SDK llm input shape", () => {
    const chat = asChatInput({
      messages: [{ role: "user", content: "hi" }],
      system: "be nice",
    });
    expect(chat).not.toBeNull();
    expect(chat!.system).toBe("be nice");
    expect(chat!.messages).toHaveLength(1);
  });

  it("detects a bare message array", () => {
    const chat = asChatInput([{ role: "user", content: "hi" }]);
    expect(chat).not.toBeNull();
    expect(chat!.system).toBeNull();
  });

  it("rejects non-chat payloads and detects tool-only assistant replies", () => {
    expect(asChatInput({ query: "SELECT 1" })).toBeNull();
    expect(asChatInput("plain text")).toBeNull();
    expect(asChatOutput({ result: 42 })).toBeNull();
    expect(asChatOutput({ role: "assistant", content: "yo" })).not.toBeNull();
    expect(
      asChatOutput({
        role: "assistant",
        tool_calls: [{ id: "call_1", name: "search_flights", input: { to: "LIS" } }],
      }),
    ).not.toBeNull();
  });
});

describe("MessageList & MessageBubble tool_calls", () => {
  it("renders roles and content including the system prompt", () => {
    render(
      <MessageList
        system="You are terse."
        messages={[
          { role: "user", content: "What is 2+2?" },
          { role: "assistant", content: "4" },
        ]}
      />,
    );
    expect(screen.getByText("system")).toBeInTheDocument();
    expect(screen.getByText("You are terse.")).toBeInTheDocument();
    expect(screen.getByText("What is 2+2?")).toBeInTheDocument();
    expect(screen.getByText("4")).toBeInTheDocument();
  });

  it("renders Anthropic-shaped tool_calls without blank output", () => {
    render(
      <MessageBubble
        role="assistant"
        content={null}
        toolCalls={[{ id: "toolu_01", name: "search_flights", input: { origin: "BER", to: "NRT" } }]}
      />,
    );
    expect(screen.getByText("search_flights")).toBeInTheDocument();
    expect(screen.getByText("toolu_01")).toBeInTheDocument();
    expect(screen.getByText(/"origin": "BER"/)).toBeInTheDocument();
    expect(screen.queryByText("(empty message)")).not.toBeInTheDocument();
  });

  it("renders OpenAI-shaped tool_calls and pretty-prints JSON string arguments", () => {
    render(
      <MessageBubble
        role="assistant"
        content=""
        toolCalls={[
          {
            id: "call_abc",
            type: "function",
            function: { name: "lookup_hotel", arguments: '{"city":"Lisbon","nights":3}' },
          },
        ]}
      />,
    );
    expect(screen.getByText("lookup_hotel")).toBeInTheDocument();
    expect(screen.getByText("call_abc")).toBeInTheDocument();
    expect(screen.getByText(/"city": "Lisbon"/)).toBeInTheDocument();
    expect(screen.getByText(/"nights": 3/)).toBeInTheDocument();
  });
});

describe("StatusBadge", () => {
  it("always pairs an icon with a label (never color alone)", () => {
    render(<StatusBadge status="error" />);
    expect(screen.getByText("Error")).toBeInTheDocument();
    expect(screen.getByText("✕")).toBeInTheDocument();
  });
});

describe("TracesChart integer Y-axis ticks", () => {
  it("rounds small maxima to even integers so midpoint ticks are integers", () => {
    expect(niceMax(0)).toBe(2);
    expect(niceMax(1)).toBe(2);
    expect(niceMax(2)).toBe(2);
    expect(niceMax(3)).toBe(4);
    expect(niceMax(4)).toBe(4);
    expect(niceMax(5)).toBe(6);
    expect(niceMax(6)).toBe(6);
    expect(niceMax(7)).toBe(10);
    for (let n = 1; n <= 100; n++) {
      const m = niceMax(n);
      expect(m).toBeGreaterThanOrEqual(n);
      expect(Number.isInteger(m / 2)).toBe(true);
    }
  });

  it("renders only integer tick labels when max trace count is 3", () => {
    const buckets: StatsBucket[] = [
      {
        bucket_start: "2026-01-15T09:00:00Z",
        trace_count: 3,
        error_count: 1,
        avg_duration_ms: 1000,
        total_tokens: 500,
        cost_usd: 0.01,
      },
      {
        bucket_start: "2026-01-15T10:00:00Z",
        trace_count: 1,
        error_count: 0,
        avg_duration_ms: 900,
        total_tokens: 300,
        cost_usd: 0.005,
      },
    ];
    const { container } = render(<TracesChart buckets={buckets} />);
    const tickTexts = Array.from(container.querySelectorAll("svg text")).map((el) => el.textContent);
    expect(tickTexts).toContain("0");
    expect(tickTexts).toContain("2");
    expect(tickTexts).toContain("4");
    expect(tickTexts).not.toContain("1.5");
  });
});

describe("ErrorBoundary", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders a recovery card when a child throws", () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    function Boom(): JSX.Element {
      throw new Error("Simulated crash");
    }
    render(
      <ErrorBoundary>
        <Boom />
      </ErrorBoundary>,
    );
    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(screen.getByText("Something went wrong")).toBeInTheDocument();
    expect(screen.getByText("Simulated crash")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reload page" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Return home" })).toBeInTheDocument();
  });

  it("shows a reload notice for stale lazy-chunk errors", () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    function StaleChunk(): JSX.Element {
      throw new Error("Failed to fetch dynamically imported module: /assets/TraceDetail.js");
    }
    render(
      <ErrorBoundary>
        <StaleChunk />
      </ErrorBoundary>,
    );
    expect(screen.getByText(/reload required/i)).toBeInTheDocument();
  });
});

function makeSpan(id: string, parent: string | null, name: string, startOffsetMs: number): Span {
  return {
    id,
    span_id: id,
    parent_span_id: parent,
    name,
    kind: parent ? "TOOL" : "AGENT",
    status: "ok",
    started_at: new Date(Date.UTC(2026, 0, 15, 9, 0, 0) + startOffsetMs).toISOString(),
    ended_at: new Date(Date.UTC(2026, 0, 15, 9, 0, 0) + startOffsetMs + 500).toISOString(),
    duration_ms: 500,
    input: null,
    output: null,
    attributes: null,
    events: null,
    model: null,
    input_tokens: null,
    output_tokens: null,
    cost_usd: null,
    error_type: null,
    error_message: null,
    error_stacktrace: null,
  };
}

describe("Waterfall keyboard tree navigation", () => {
  const sampleSpans = [
    makeSpan("root", null, "travel-agent", 0),
    makeSpan("child-1", "root", "plan", 50),
    makeSpan("child-2", "root", "search_flights", 200),
  ];

  function Harness() {
    const [selectedId, setSelectedId] = useState<string | null>("root");
    return (
      <Waterfall
        spans={sampleSpans}
        selectedId={selectedId}
        onSelect={(s) => setSelectedId(s.id)}
      />
    );
  }

  it("uses valid role=tree/treeitem without nested buttons and supports arrow keys", () => {
    const { container } = render(<Harness />);
    expect(screen.getByRole("tree")).toBeInTheDocument();
    expect(container.querySelector("button button")).toBeNull();

    const items = screen.getAllByRole("treeitem");
    expect(items).toHaveLength(3);
    expect(items[0]).toHaveAttribute("aria-expanded", "true");
    expect(items[0]).toHaveAttribute("aria-selected", "true");

    // ArrowDown moves to first child
    items[0].focus();
    fireEvent.keyDown(items[0], { key: "ArrowDown" });
    expect(screen.getAllByRole("treeitem")[1]).toHaveAttribute("aria-selected", "true");

    // ArrowLeft on leaf jumps back to parent
    fireEvent.keyDown(screen.getAllByRole("treeitem")[1], { key: "ArrowLeft" });
    expect(screen.getAllByRole("treeitem")[0]).toHaveAttribute("aria-selected", "true");

    // ArrowLeft on expanded parent collapses its children
    fireEvent.keyDown(screen.getAllByRole("treeitem")[0], { key: "ArrowLeft" });
    expect(screen.getAllByRole("treeitem")).toHaveLength(1);
    expect(screen.getAllByRole("treeitem")[0]).toHaveAttribute("aria-expanded", "false");

    // ArrowRight expands it again
    fireEvent.keyDown(screen.getAllByRole("treeitem")[0], { key: "ArrowRight" });
    expect(screen.getAllByRole("treeitem")).toHaveLength(3);
    expect(screen.getAllByRole("treeitem")[0]).toHaveAttribute("aria-expanded", "true");

    // ArrowRight on expanded parent moves to first child
    fireEvent.keyDown(screen.getAllByRole("treeitem")[0], { key: "ArrowRight" });
    expect(screen.getAllByRole("treeitem")[1]).toHaveAttribute("aria-selected", "true");

    // ArrowUp moves back to root
    fireEvent.keyDown(screen.getAllByRole("treeitem")[1], { key: "ArrowUp" });
    expect(screen.getAllByRole("treeitem")[0]).toHaveAttribute("aria-selected", "true");
  });
});

describe("Accessible UI primitives (Modal, Menu, CopyButton)", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("Modal moves focus in on open and restores focus to trigger on close", () => {
    function Demo() {
      const [open, setOpen] = useState(false);
      return (
        <div>
          <button type="button" onClick={() => setOpen(true)}>
            Open dialog
          </button>
          {open && (
            <Modal title="Confirm" onClose={() => setOpen(false)}>
              <button type="button">Action</button>
            </Modal>
          )}
        </div>
      );
    }
    render(<Demo />);
    const trigger = screen.getByRole("button", { name: "Open dialog" });
    trigger.focus();
    fireEvent.click(trigger);

    const dialog = screen.getByRole("dialog", { name: "Confirm" });
    expect(dialog.contains(document.activeElement)).toBe(true);

    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(document.activeElement).toBe(trigger);
  });

  it("Menu supports ArrowDown, ArrowUp, Home, End keyboard navigation", () => {
    render(
      <Menu label="Options" trigger="Options">
        {(close) => (
          <>
            <MenuItem onSelect={close}>First</MenuItem>
            <MenuItem onSelect={close}>Second</MenuItem>
            <MenuItem onSelect={close}>Third</MenuItem>
          </>
        )}
      </Menu>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Options" }));
    const [first, second, third] = screen.getAllByRole("menuitem");
    expect(document.activeElement).toBe(first);

    fireEvent.keyDown(document, { key: "ArrowDown" });
    expect(document.activeElement).toBe(second);

    fireEvent.keyDown(document, { key: "End" });
    expect(document.activeElement).toBe(third);

    fireEvent.keyDown(document, { key: "Home" });
    expect(document.activeElement).toBe(first);

    fireEvent.keyDown(document, { key: "ArrowUp" });
    expect(document.activeElement).toBe(third);
  });

  it("opens on the current project, supports typing a prefix, and restores focus on Escape", () => {
    render(
      <Menu label="Switch project" trigger="Support">
        {(close) => (
          <>
            <MenuItem onSelect={close}>Backend</MenuItem>
            <MenuItem onSelect={close}>Billing</MenuItem>
            <MenuItem active onSelect={close}>Support</MenuItem>
          </>
        )}
      </Menu>,
    );
    const trigger = screen.getByRole("button", { name: "Switch project" });
    fireEvent.click(trigger);
    expect(screen.getByRole("menuitem", { current: true })).toHaveFocus();
    fireEvent.keyDown(document, { key: "b" });
    fireEvent.keyDown(document, { key: "i" });
    expect(screen.getByRole("menuitem", { name: "Billing" })).toHaveFocus();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
    expect(trigger).toHaveFocus();
  });

  it("CopyButton handles rejected clipboard writes without throwing", async () => {
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: vi.fn().mockRejectedValue(new Error("Denied")) },
    });
    render(<CopyButton text="secret" />);
    fireEvent.click(screen.getByRole("button", { name: "Copy" }));
    await waitFor(() => {
      expect(navigator.clipboard.writeText).toHaveBeenCalledWith("secret");
    });
    expect(screen.getByRole("button", { name: "Copy" })).toBeInTheDocument();
  });
});

describe("SSE client hardening", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("concatenates multi-line data: frames per EventSource spec", () => {
    const block = 'event: message\ndata: {"type":\ndata: "connected"}';
    expect(parseSseBlock(block)).toBe('{"type":\n"connected"}');
    expect(JSON.parse(parseSseBlock(block)!)).toEqual({ type: "connected" });
  });

  it("stops reconnecting on terminal 403/404 responses", async () => {
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(new Response(null, { status: 403 }));
    const onStatus = vi.fn();
    const unsubscribe = subscribeLive("proj-1", vi.fn(), { onStatus });

    await waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(1));
    await new Promise((r) => setTimeout(r, 20));
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    expect(onStatus).toHaveBeenCalledWith(false);
    unsubscribe();
  });
});

describe("RunOutcome, ClaimBreakdown, and extractSpanPrompt", () => {
  it("renders test results, branch badge, and opens inline patch modal", () => {
    render(
      <RunOutcomeSection
        traceName="coder-run"
        git={{
          branch: "worktree/agent-1",
          commit_sha: "abc1234567",
          patch: "diff --git a/app.py b/app.py\n-old\n+new\n",
          files_changed: 1,
          additions: 1,
          deletions: 1,
        }}
        testResults={{
          status: "failed",
          passed: 4,
          failed: 1,
          skipped: 0,
          coverage_pct: 82.4,
          failed_tests: ["tests/test_app.py::test_edge"],
        }}
      />,
    );
    expect(screen.getByText(/Tests: 1 failed/)).toBeInTheDocument();
    expect(screen.getByText("worktree/agent-1")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "View patch" }));
    expect(screen.getByRole("dialog", { name: "Patch — coder-run" })).toBeInTheDocument();
    expect(screen.getByText("+new")).toBeInTheDocument();
  });

  it("renders DuelSummaryBar verdict when comparing test results", () => {
    const mk = (name: string, status: "passed" | "failed"): TraceSummary => ({
      id: name,
      trace_id: "a".repeat(32),
      name,
      status: "ok",
      session_id: null,
      started_at: new Date().toISOString(),
      ended_at: new Date().toISOString(),
      duration_ms: 1000,
      span_count: 2,
      error_count: 0,
      llm_call_count: 1,
      input_tokens: 100,
      output_tokens: 50,
      cost_usd: 0.01,
      meta: null,
      test_results: { status, passed: status === "passed" ? 5 : 4, failed: status === "passed" ? 0 : 1, skipped: 0 },
    });
    render(<DuelSummaryBar base={mk("agent-a", "failed")} other={mk("agent-b", "passed")} />);
    expect(screen.getByText("agent-b fixed failing tests")).toBeInTheDocument();
  });

  it("renders ClaimBreakdown verdicts and extracts span prompt metadata", () => {
    render(
      <ClaimBreakdown
        meta={{
          claims: [
            { claim: "Returns allowed in 30 days.", verdict: "supported", evidence: "Policy p.1" },
            { claim: "Free lifetime warranty.", verdict: "unsupported", evidence: "Not in source" },
          ],
        }}
      />,
    );
    expect(screen.getByText("2 claims · 1 flagged")).toBeInTheDocument();
    expect(screen.getByText("Free lifetime warranty.")).toBeInTheDocument();
    expect(extractSpanPrompt({ "prompt.name": "router", "prompt.revision": "v4" })).toEqual({
      name: "router",
      revision: "v4",
    });
  });
});
