/**
 * W3C Trace Context ID generators using Web Crypto (`crypto.getRandomValues`).
 * Works identically in Node.js 18+, Edge runtimes, and browsers.
 */

function randomHex(byteLength: number): string {
  const bytes = new Uint8Array(byteLength);
  for (let attempt = 0; attempt < 5; attempt++) {
    globalThis.crypto.getRandomValues(bytes);
    let nonZero = false;
    for (let i = 0; i < bytes.length; i++) {
      if (bytes[i] !== 0) {
        nonZero = true;
        break;
      }
    }
    if (nonZero) break;
  }
  let hex = "";
  for (let i = 0; i < bytes.length; i++) {
    hex += bytes[i]!.toString(16).padStart(2, "0");
  }
  return hex;
}

/** 32 lowercase hex characters (16 bytes) matching W3C trace-id. */
export function newTraceId(): string {
  return randomHex(16);
}

/** 16 lowercase hex characters (8 bytes) matching W3C span-id. */
export function newSpanId(): string {
  return randomHex(8);
}
