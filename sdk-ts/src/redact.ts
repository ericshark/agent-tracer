/**
 * Client-side PII & secret redaction matching the Python SDK's `default_redactor`.
 */

export const REDACTED = "[REDACTED]";

export type RedactorFn = (value: unknown) => unknown;

const BEARER_RE = /\b(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}/gi;
const API_KEY_RE =
  /(?:sk-ant-[A-Za-z0-9_-]{8,}|sk-(?:proj-|svcacct-|live-|test-)?[A-Za-z0-9_-]{16,}|\bat_[A-Za-z0-9_-]{8,}|\bAKIA[0-9A-Z]{16}\b)/g;
const EMAIL_RE = /\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b/g;
const SSN_RE = /\b\d{3}-\d{2}-\d{4}\b/g;
const CC_CANDIDATE_RE = /(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)/g;

function luhnValid(digits: string): boolean {
  if (digits.length < 13 || digits.length > 19) return false;
  let total = 0;
  let dbl = false;
  for (let i = digits.length - 1; i >= 0; i--) {
    let n = digits.charCodeAt(i) - 48;
    if (n < 0 || n > 9) return false;
    if (dbl) {
      n *= 2;
      if (n > 9) n -= 9;
    }
    total += n;
    dbl = !dbl;
  }
  return total % 10 === 0;
}

export function redactString(text: string): string {
  if (!text) return text;
  let out = text.replace(BEARER_RE, `$1${REDACTED}`);
  out = out.replace(API_KEY_RE, REDACTED);
  out = out.replace(EMAIL_RE, REDACTED);
  out = out.replace(SSN_RE, REDACTED);
  out = out.replace(CC_CANDIDATE_RE, (match) => {
    const digits = match.replace(/[ -]/g, "");
    return luhnValid(digits) ? REDACTED : match;
  });
  return out;
}

export function defaultRedactor(value: unknown, depth = 0): unknown {
  if (value === null || value === undefined) return value;
  const t = typeof value;
  if (t === "boolean" || t === "number") return value;
  if (t === "string") return redactString(value as string);
  if (depth >= 64) return REDACTED;
  if (Array.isArray(value)) {
    return value.map((item) => defaultRedactor(item, depth + 1));
  }
  if (t === "object") {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(value as Record<string, unknown>)) {
      out[k] = defaultRedactor(v, depth + 1);
    }
    return out;
  }
  return value;
}
