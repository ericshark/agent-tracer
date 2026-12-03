/**
 * Async context propagation for active trace and span handles.
 *
 * Uses Node's `AsyncLocalStorage` (loaded dynamically so browser and Edge
 * runtimes fall back cleanly with zero runtime dependencies).
 */

export interface TraceContextState<TTrace = unknown, TSpan = unknown> {
  trace: TTrace | null;
  span: TSpan | null;
}

interface ContextStore<T> {
  getStore(): T | undefined;
  run<R>(store: T, fn: () => R): R;
}

class FallbackContextStore<T> implements ContextStore<T> {
  private readonly stack: T[] = [];

  getStore(): T | undefined {
    return this.stack.length > 0 ? this.stack[this.stack.length - 1] : undefined;
  }

  run<R>(store: T, fn: () => R): R {
    this.stack.push(store);
    try {
      const result = fn();
      if (result && typeof (result as unknown as PromiseLike<unknown>).then === "function") {
        return (result as unknown as Promise<unknown>).finally(() => {
          const idx = this.stack.lastIndexOf(store);
          if (idx >= 0) this.stack.splice(idx, 1);
        }) as unknown as R;
      }
      this.stack.pop();
      return result;
    } catch (err) {
      const idx = this.stack.lastIndexOf(store);
      if (idx >= 0) this.stack.splice(idx, 1);
      throw err;
    }
  }
}

function loadAsyncLocalStorage(): ContextStore<TraceContextState> | null {
  try {
    const proc = (
      globalThis as unknown as {
        process?: {
          getBuiltinModule?: (id: string) => { AsyncLocalStorage?: new () => ContextStore<TraceContextState> } | undefined;
        };
      }
    ).process;
    const mod = proc?.getBuiltinModule?.("node:async_hooks");
    if (mod?.AsyncLocalStorage) {
      return new mod.AsyncLocalStorage();
    }
  } catch {
    // Non-Node runtime (browser/Edge)
  }
  return null;
}

let activeStore: ContextStore<TraceContextState> =
  loadAsyncLocalStorage() ?? new FallbackContextStore<TraceContextState>();

// Best-effort async fallback for Node 18-20 where `process.getBuiltinModule` does not exist.
if (activeStore instanceof FallbackContextStore) {
  const isNode =
    typeof (globalThis as unknown as { process?: { versions?: { node?: string } } }).process
      ?.versions?.node === "string";
  if (isNode) {
    const spec = "node:async_hooks";
    void import(/* @vite-ignore */ spec)
      .then((mod: { AsyncLocalStorage?: new () => ContextStore<TraceContextState> }) => {
        if (mod?.AsyncLocalStorage && activeStore instanceof FallbackContextStore) {
          activeStore = new mod.AsyncLocalStorage();
        }
      })
      .catch(() => {
        // Stay on FallbackContextStore
      });
  }
}

export function getContext<TTrace = unknown, TSpan = unknown>(): TraceContextState<TTrace, TSpan> {
  const current = activeStore.getStore();
  if (!current) {
    return { trace: null, span: null };
  }
  return current as TraceContextState<TTrace, TSpan>;
}

export function runWithContext<R, TTrace = unknown, TSpan = unknown>(
  next: TraceContextState<TTrace, TSpan>,
  fn: () => R,
): R {
  return activeStore.run(next as TraceContextState, fn);
}
