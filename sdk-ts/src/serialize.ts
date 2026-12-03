/**
 * JSON-safe serialization with fast path for plain values and truncation for oversized payloads.
 */

export const MAX_VALUE_BYTES = 64 * 1024;
const SAFE_STR_LEN = Math.floor((MAX_VALUE_BYTES - 2) / 6);

class NeedsFallback extends Error {}

function copyIfPlainJson(value: unknown, budget: { left: number }, seen: Set<object>): unknown {
  if (value === null || value === undefined) {
    budget.left -= 4;
    if (budget.left < 0) throw new NeedsFallback();
    return null;
  }
  const t = typeof value;
  if (t === "boolean") {
    budget.left -= 5;
    if (budget.left < 0) throw new NeedsFallback();
    return value;
  }
  if (t === "number") {
    if (!Number.isFinite(value)) throw new NeedsFallback();
    budget.left -= 26;
    if (budget.left < 0) throw new NeedsFallback();
    return value;
  }
  if (t === "string") {
    const s = value as string;
    if (s.length > SAFE_STR_LEN) throw new NeedsFallback();
    budget.left -= s.length * 6 + 2;
    if (budget.left < 0) throw new NeedsFallback();
    return s;
  }
  if (t === "object") {
    const obj = value as object;
    if (seen.has(obj)) throw new NeedsFallback();
    if (Array.isArray(obj)) {
      budget.left -= 2 + obj.length;
      if (budget.left < 0) throw new NeedsFallback();
      seen.add(obj);
      try {
        return obj.map((item) => copyIfPlainJson(item, budget, seen));
      } finally {
        seen.delete(obj);
      }
    }
    const proto = Object.getPrototypeOf(obj);
    if (proto !== Object.prototype && proto !== null) {
      throw new NeedsFallback();
    }
    const entries = Object.entries(obj as Record<string, unknown>);
    budget.left -= 2 + entries.length * 2;
    if (budget.left < 0) throw new NeedsFallback();
    seen.add(obj);
    try {
      const out: Record<string, unknown> = {};
      for (const [k, v] of entries) {
        if (v === undefined) continue;
        budget.left -= k.length * 6 + 2;
        if (budget.left < 0) throw new NeedsFallback();
        out[k] = copyIfPlainJson(v, budget, seen);
      }
      return out;
    } finally {
      seen.delete(obj);
    }
  }
  throw new NeedsFallback();
}

export function safeJson(value: unknown): unknown {
  if (value === null || value === undefined) return null;
  const t = typeof value;
  if (t === "boolean") return value;
  if (t === "number" && Number.isFinite(value)) return value;
  if (t === "string" && (value as string).length <= SAFE_STR_LEN) return value;

  if (t === "object") {
    try {
      return copyIfPlainJson(value, { left: MAX_VALUE_BYTES }, new Set());
    } catch (err) {
      if (!(err instanceof NeedsFallback)) throw err;
    }
  }

  let encoded: string;
  try {
    const seen = new WeakSet<object>();
    encoded = JSON.stringify(value, (_key, val: unknown) => {
      if (typeof val === "bigint") return val.toString();
      if (typeof val === "object" && val !== null) {
        if (seen.has(val)) return "[Circular]";
        seen.add(val);
      }
      return val;
    });
  } catch {
    return { _repr: String(value).slice(0, 2000) };
  }
  if (encoded === undefined) return null;
  if (encoded.length > MAX_VALUE_BYTES) {
    return { _truncated: true, preview: encoded.slice(0, MAX_VALUE_BYTES) };
  }
  return JSON.parse(encoded) as unknown;
}
