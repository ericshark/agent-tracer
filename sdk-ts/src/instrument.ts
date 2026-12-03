/**
 * Lightweight, zero-dependency auto-instrumentors for OpenAI and Anthropic JS/TS clients.
 */

import type { AgentTracer, InstrumentationHandle, SpanHandle } from "./client.js";

const WRAPPED = Symbol.for("agent_tracer.wrapped");
const HANDLE = Symbol.for("agent_tracer.handle");

type AnyRecord = Record<string, unknown>;

function isAsyncIterable(value: unknown): value is AsyncIterable<unknown> {
  return (
    value !== null &&
    typeof value === "object" &&
    typeof (value as AsyncIterable<unknown>)[Symbol.asyncIterator] === "function"
  );
}

// -------------------------------------------------------------------- OpenAI

function applyOpenAIUsage(span: SpanHandle, usage: AnyRecord | undefined): void {
  if (!usage) return;
  const prompt = (usage.prompt_tokens ?? usage.input_tokens) as number | undefined;
  const completion = (usage.completion_tokens ?? usage.output_tokens) as number | undefined;
  const promptDetails = (usage.prompt_tokens_details ?? usage.input_tokens_details) as
    | AnyRecord
    | undefined;
  const cached = promptDetails?.cached_tokens as number | undefined;
  const completionDetails = (usage.completion_tokens_details ?? usage.output_tokens_details) as
    | AnyRecord
    | undefined;
  const reasoning = completionDetails?.reasoning_tokens as number | undefined;

  const uncachedInput =
    prompt !== undefined && cached !== undefined ? Math.max(0, prompt - cached) : prompt;

  span.setUsage({
    inputTokens: uncachedInput,
    outputTokens: completion,
    cacheReadTokens: cached,
    reasoningTokens: reasoning,
  });
}

function extractOpenAIChatResponse(span: SpanHandle, response: AnyRecord): void {
  if (typeof response.model === "string") span.setModel(response.model);
  applyOpenAIUsage(span, response.usage as AnyRecord | undefined);
  const choices = response.choices as Array<{ message?: AnyRecord }> | undefined;
  const msg = choices?.[0]?.message;
  if (msg) {
    const out: AnyRecord = {
      role: (msg.role as string | undefined) ?? "assistant",
      content: msg.content ?? null,
    };
    if (Array.isArray(msg.tool_calls) && msg.tool_calls.length > 0) {
      out.tool_calls = msg.tool_calls;
    }
    span.setOutput(out);
  } else {
    span.setOutput(response);
  }
}

function wrapOpenAIStream(
  stream: AsyncIterable<unknown>,
  span: SpanHandle,
): AsyncIterable<unknown> {
  const texts: string[] = [];
  const toolCalls = new Map<
    number,
    { id?: string; type: string; function: { name: string; arguments: string } }
  >();
  let closed = false;

  const finalize = (err?: unknown) => {
    if (closed) return;
    closed = true;
    if (err !== undefined) {
      span.recordException(err);
      span.end("error");
      return;
    }
    if (span.output === null && (texts.length > 0 || toolCalls.size > 0)) {
      const out: AnyRecord = { role: "assistant", content: texts.join("") };
      if (toolCalls.size > 0) {
        out.tool_calls = Array.from(toolCalls.entries())
          .sort(([a], [b]) => a - b)
          .map(([, tc]) => tc);
      }
      span.setOutput(out);
    }
    span.end();
  };

  const proxy: Record<PropertyKey, unknown> = {
    [Symbol.asyncIterator]() {
      const it = stream[Symbol.asyncIterator]();
      return {
        async next() {
          try {
            const step = await it.next();
            if (step.done) {
              finalize();
              return step;
            }
            const chunk = step.value as AnyRecord;
            if (typeof chunk?.model === "string") span.setModel(chunk.model);
            if (chunk?.usage) applyOpenAIUsage(span, chunk.usage as AnyRecord);
            const choices = chunk?.choices as Array<{ delta?: AnyRecord }> | undefined;
            const delta = choices?.[0]?.delta;
            if (delta) {
              if (typeof delta.content === "string" && delta.content.length > 0) {
                span.markFirstToken();
                texts.push(delta.content);
              }
              if (Array.isArray(delta.tool_calls) && delta.tool_calls.length > 0) {
                span.markFirstToken();
                for (let i = 0; i < delta.tool_calls.length; i++) {
                  const tc = delta.tool_calls[i] as AnyRecord;
                  const idx = typeof tc.index === "number" ? tc.index : i;
                  let entry = toolCalls.get(idx);
                  if (!entry) {
                    entry = {
                      type: typeof tc.type === "string" ? tc.type : "function",
                      function: { name: "", arguments: "" },
                    };
                    toolCalls.set(idx, entry);
                  }
                  if (typeof tc.id === "string") entry.id = tc.id;
                  const fn = tc.function as AnyRecord | undefined;
                  if (typeof fn?.name === "string") entry.function.name += fn.name;
                  if (typeof fn?.arguments === "string") entry.function.arguments += fn.arguments;
                }
              }
            }
            return step;
          } catch (err) {
            finalize(err);
            throw err;
          }
        },
        async return(value?: unknown) {
          finalize();
          if (typeof it.return === "function") return it.return(value);
          return { done: true as const, value };
        },
      };
    },
  };

  return new Proxy(stream as object, {
    get(target, prop, receiver) {
      if (prop in proxy) return proxy[prop];
      const val = Reflect.get(target, prop, receiver);
      return typeof val === "function" ? (val as (...a: unknown[]) => unknown).bind(target) : val;
    },
  }) as AsyncIterable<unknown>;
}

/**
 * Wrap an OpenAI client instance (`chat.completions.create` and optional `responses.create`).
 * Idempotent: calling twice returns the existing handle without double-wrapping.
 */
export function instrumentOpenAI(tracer: AgentTracer, client: unknown): InstrumentationHandle {
  const c = client as {
    chat?: { completions?: AnyRecord };
    responses?: AnyRecord;
  };
  const completions = c?.chat?.completions;
  if (completions && typeof completions.create === "function") {
    const existing = (completions.create as unknown as Record<symbol, unknown>)[HANDLE] as
      | InstrumentationHandle
      | undefined;
    if (existing) return existing;
  }

  const restores: Array<() => void> = [];
  const handle: InstrumentationHandle = {
    uninstrument() {
      while (restores.length > 0) {
        const fn = restores.pop()!;
        fn();
      }
    },
  };

  if (completions && typeof completions.create === "function") {
    const origCreate = completions.create as (
      body: AnyRecord,
      ...rest: unknown[]
    ) => Promise<unknown>;
    const wrapped = async function (
      this: unknown,
      body: AnyRecord = {},
      ...rest: unknown[]
    ): Promise<unknown> {
      const model = typeof body?.model === "string" ? body.model : "openai.chat";
      const input: AnyRecord = {};
      if (body?.messages !== undefined) input.messages = body.messages;
      if (body?.tools !== undefined) input.tools = body.tools;
      const span = tracer._startSpan(model, {
        kind: "LLM",
        model,
        input: Object.keys(input).length > 0 ? input : body,
        attributes: { "gen_ai.system": "openai" },
      });
      try {
        const res = await origCreate.call(this, body, ...rest);
        if (body?.stream && isAsyncIterable(res)) {
          return wrapOpenAIStream(res, span);
        }
        extractOpenAIChatResponse(span, (res ?? {}) as AnyRecord);
        span.end();
        return res;
      } catch (err) {
        span.recordException(err);
        span.end("error");
        throw err;
      }
    };
    (wrapped as unknown as Record<symbol, unknown>)[WRAPPED] = true;
    (wrapped as unknown as Record<symbol, unknown>)[HANDLE] = handle;
    completions.create = wrapped;
    restores.push(() => {
      completions.create = origCreate;
    });
  }

  const responses = c?.responses;
  if (responses && typeof responses.create === "function") {
    const origResp = responses.create as (
      body: AnyRecord,
      ...rest: unknown[]
    ) => Promise<unknown>;
    const wrappedResp = async function (
      this: unknown,
      body: AnyRecord = {},
      ...rest: unknown[]
    ): Promise<unknown> {
      const model = typeof body?.model === "string" ? body.model : "openai.responses";
      const input =
        body?.instructions !== undefined
          ? { system: body.instructions, input: body.input }
          : body?.input;
      const span = tracer._startSpan(model, {
        kind: "LLM",
        model,
        input,
        attributes: { "gen_ai.system": "openai" },
      });
      try {
        const res = (await origResp.call(this, body, ...rest)) as AnyRecord;
        if (typeof res?.model === "string") span.setModel(res.model);
        applyOpenAIUsage(span, res?.usage as AnyRecord | undefined);
        span.setOutput({
          role: "assistant",
          content: typeof res?.output_text === "string" ? res.output_text : res?.output ?? null,
        });
        span.end();
        return res;
      } catch (err) {
        span.recordException(err);
        span.end("error");
        throw err;
      }
    };
    (wrappedResp as unknown as Record<symbol, unknown>)[WRAPPED] = true;
    (wrappedResp as unknown as Record<symbol, unknown>)[HANDLE] = handle;
    responses.create = wrappedResp;
    restores.push(() => {
      responses.create = origResp;
    });
  }

  return handle;
}

// ----------------------------------------------------------------- Anthropic

function applyAnthropicUsage(span: SpanHandle, usage: AnyRecord | undefined): void {
  if (!usage) return;
  span.setUsage({
    inputTokens: usage.input_tokens as number | undefined,
    outputTokens: usage.output_tokens as number | undefined,
    cacheReadTokens: usage.cache_read_input_tokens as number | undefined,
    cacheCreationTokens: usage.cache_creation_input_tokens as number | undefined,
  });
}

function extractAnthropicMessage(span: SpanHandle, msg: AnyRecord): void {
  if (typeof msg.model === "string") span.setModel(msg.model);
  applyAnthropicUsage(span, msg.usage as AnyRecord | undefined);
  const blocks = (msg.content as AnyRecord[] | undefined) ?? [];
  const texts: string[] = [];
  const toolCalls: AnyRecord[] = [];
  for (const block of blocks) {
    if (block?.type === "text" && typeof block.text === "string") {
      texts.push(block.text);
    } else if (block?.type === "tool_use") {
      toolCalls.push({
        id: block.id,
        type: "tool_use",
        name: block.name,
        input: block.input,
      });
    }
  }
  const out: AnyRecord = {
    role: (msg.role as string | undefined) ?? "assistant",
    content: texts.join(""),
  };
  if (toolCalls.length > 0) out.tool_calls = toolCalls;
  span.setOutput(out);
}

function wrapAnthropicStream(
  stream: AsyncIterable<unknown>,
  span: SpanHandle,
): AsyncIterable<unknown> {
  const texts: string[] = [];
  const toolBlocks = new Map<number, { id?: unknown; type: string; name?: unknown; input: unknown }>();
  const toolJsonParts = new Map<number, string[]>();
  let closed = false;

  const finalize = (err?: unknown) => {
    if (closed) return;
    closed = true;
    if (err !== undefined) {
      span.recordException(err);
      span.end("error");
      return;
    }
    if (span.output === null && (texts.length > 0 || toolBlocks.size > 0)) {
      const out: AnyRecord = { role: "assistant", content: texts.join("") };
      if (toolBlocks.size > 0) {
        out.tool_calls = Array.from(toolBlocks.entries())
          .sort(([a], [b]) => a - b)
          .map(([idx, block]) => {
            const rawJson = (toolJsonParts.get(idx) ?? []).join("");
            if (rawJson) {
              try {
                return { ...block, input: JSON.parse(rawJson) as unknown };
              } catch {
                return { ...block, input: rawJson };
              }
            }
            return block;
          });
      }
      span.setOutput(out);
    }
    span.end();
  };

  const proxy: Record<PropertyKey, unknown> = {
    async finalMessage() {
      const fn = (stream as unknown as AnyRecord).finalMessage as
        | (() => Promise<AnyRecord>)
        | undefined;
      if (!fn) return undefined;
      try {
        const msg = await fn.call(stream);
        extractAnthropicMessage(span, msg);
        finalize();
        return msg;
      } catch (err) {
        finalize(err);
        throw err;
      }
    },
    [Symbol.asyncIterator]() {
      const it = stream[Symbol.asyncIterator]();
      return {
        async next() {
          try {
            const step = await it.next();
            if (step.done) {
              finalize();
              return step;
            }
            const event = step.value as AnyRecord;
            if (event?.type === "message_start") {
              const msg = event.message as AnyRecord | undefined;
              if (typeof msg?.model === "string") span.setModel(msg.model);
              applyAnthropicUsage(span, msg?.usage as AnyRecord | undefined);
            } else if (event?.type === "content_block_start") {
              const idx = typeof event.index === "number" ? event.index : toolBlocks.size;
              const block = event.content_block as AnyRecord | undefined;
              if (block?.type === "tool_use") {
                span.markFirstToken();
                toolBlocks.set(idx, {
                  id: block.id,
                  type: "tool_use",
                  name: block.name,
                  input: block.input ?? {},
                });
                toolJsonParts.set(idx, []);
              }
            } else if (event?.type === "content_block_delta") {
              const delta = event.delta as AnyRecord | undefined;
              if (delta?.type === "text_delta" && typeof delta.text === "string" && delta.text) {
                span.markFirstToken();
                texts.push(delta.text);
              } else if (
                delta?.type === "input_json_delta" &&
                typeof delta.partial_json === "string" &&
                delta.partial_json
              ) {
                span.markFirstToken();
                const idx = typeof event.index === "number" ? event.index : 0;
                const list = toolJsonParts.get(idx) ?? [];
                list.push(delta.partial_json);
                toolJsonParts.set(idx, list);
              }
            } else if (event?.type === "message_delta") {
              applyAnthropicUsage(span, event.usage as AnyRecord | undefined);
            }
            return step;
          } catch (err) {
            finalize(err);
            throw err;
          }
        },
        async return(value?: unknown) {
          finalize();
          if (typeof it.return === "function") return it.return(value);
          return { done: true as const, value };
        },
      };
    },
  };

  return new Proxy(stream as object, {
    get(target, prop, receiver) {
      if (prop in proxy) return proxy[prop];
      const val = Reflect.get(target, prop, receiver);
      return typeof val === "function" ? (val as (...a: unknown[]) => unknown).bind(target) : val;
    },
  }) as AsyncIterable<unknown>;
}

/**
 * Wrap an Anthropic client instance (`messages.create` and `messages.stream`).
 * Idempotent: calling twice returns the existing handle without double-wrapping.
 */
export function instrumentAnthropic(tracer: AgentTracer, client: unknown): InstrumentationHandle {
  const c = client as { messages?: AnyRecord };
  const messages = c?.messages;
  if (messages) {
    const existing =
      ((messages.create as unknown as Record<symbol, unknown> | undefined)?.[HANDLE] as
        | InstrumentationHandle
        | undefined) ??
      ((messages.stream as unknown as Record<symbol, unknown> | undefined)?.[HANDLE] as
        | InstrumentationHandle
        | undefined);
    if (existing) return existing;
  }

  const restores: Array<() => void> = [];
  const handle: InstrumentationHandle = {
    uninstrument() {
      while (restores.length > 0) {
        const fn = restores.pop()!;
        fn();
      }
    },
  };

  const openSpan = (body: AnyRecord): SpanHandle => {
    const model = typeof body?.model === "string" ? body.model : "anthropic";
    const input: AnyRecord = { messages: body?.messages ?? [] };
    if (body?.system !== undefined) input.system = body.system;
    return tracer._startSpan(model, {
      kind: "LLM",
      model,
      input,
      attributes: { "gen_ai.system": "anthropic" },
    });
  };

  if (messages && typeof messages.create === "function") {
    const origCreate = messages.create as (
      body: AnyRecord,
      ...rest: unknown[]
    ) => Promise<unknown>;
    const wrappedCreate = async function (
      this: unknown,
      body: AnyRecord = {},
      ...rest: unknown[]
    ): Promise<unknown> {
      const span = openSpan(body);
      try {
        const res = await origCreate.call(this, body, ...rest);
        if (body?.stream && isAsyncIterable(res)) {
          return wrapAnthropicStream(res, span);
        }
        extractAnthropicMessage(span, (res ?? {}) as AnyRecord);
        span.end();
        return res;
      } catch (err) {
        span.recordException(err);
        span.end("error");
        throw err;
      }
    };
    (wrappedCreate as unknown as Record<symbol, unknown>)[WRAPPED] = true;
    (wrappedCreate as unknown as Record<symbol, unknown>)[HANDLE] = handle;
    messages.create = wrappedCreate;
    restores.push(() => {
      messages.create = origCreate;
    });
  }

  if (messages && typeof messages.stream === "function") {
    const origStream = messages.stream as (body: AnyRecord, ...rest: unknown[]) => unknown;
    const wrappedStream = function (this: unknown, body: AnyRecord = {}, ...rest: unknown[]): unknown {
      const span = openSpan(body);
      try {
        const res = origStream.call(this, body, ...rest);
        if (isAsyncIterable(res)) {
          return wrapAnthropicStream(res, span);
        }
        span.end();
        return res;
      } catch (err) {
        span.recordException(err);
        span.end("error");
        throw err;
      }
    };
    (wrappedStream as unknown as Record<symbol, unknown>)[WRAPPED] = true;
    (wrappedStream as unknown as Record<symbol, unknown>)[HANDLE] = handle;
    messages.stream = wrappedStream;
    restores.push(() => {
      messages.stream = origStream;
    });
  }

  return handle;
}
