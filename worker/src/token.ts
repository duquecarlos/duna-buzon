/**
 * Pure helpers for the Email Worker's own forwarding-token handling.
 * No Cloudflare bindings here -- kept separate from `index.ts` precisely so
 * these can be unit-tested without a Workers runtime (see `token.test.ts`,
 * which this sandbox has no `npm`/`vitest` grant to run -- see
 * `worker/README.md` for how to run it by hand).
 */

// Lowercase Crockford base32 alphabet (no "i", "l", "o", "u" -- the same
// exclusions Crockford's own spec uses to avoid visual confusion), 26
// characters, matching the shape Cuenta Duna issues per
// `contracts/reenvio-entrada-v1.md`.
const PATRON_TOKEN = /^[0-9abcdefghjkmnpqrstvwxyz]{26}$/;

/** Whether `token` has the exact shape the contract defines -- lowercase,
 * fixed-length, Crockford base32. This worker never checks a token against
 * Cuenta Duna or any other service: the contract's privacy property is that
 * a guessed-but-wrong token costs an attacker nothing to have the worker
 * reject, and costs Carlos nothing to have it silently dropped. */
export function tokenValido(token: string): boolean {
  return PATRON_TOKEN.test(token);
}

/** The local part of an email address, lowercased -- `null` when `direccion`
 * has no "@" at all (never happens for a real envelope recipient, but this
 * function does not assume that). */
export function extraerToken(direccion: string): string | null {
  const posicionArroba = direccion.indexOf("@");
  if (posicionArroba <= 0) {
    return null;
  }
  return direccion.slice(0, posicionArroba).toLowerCase();
}

/** `YYYYMMDDTHHMMSSmmmZ` in UTC -- compact enough to sort lexicographically
 * by arrival time within an R2 `list()` of one token's `pendientes/`
 * prefix, which is exactly how `reenvio.py` on the buzon side walks it. */
export function marcaUtcCompacta(fecha: Date): string {
  const parte = (valor: number, longitud: number): string => String(valor).padStart(longitud, "0");
  return (
    `${fecha.getUTCFullYear()}${parte(fecha.getUTCMonth() + 1, 2)}${parte(fecha.getUTCDate(), 2)}` +
    `T${parte(fecha.getUTCHours(), 2)}${parte(fecha.getUTCMinutes(), 2)}${parte(fecha.getUTCSeconds(), 2)}` +
    `${parte(fecha.getUTCMilliseconds(), 3)}Z`
  );
}

/** A short random suffix so two messages landing in the same millisecond
 * never collide on the same R2 key. Hex, not base32 -- nothing here is ever
 * read back as a token, so there is no reason to share that alphabet. */
export function sufijoAleatorio(longitudBytes = 4): string {
  const bytes = new Uint8Array(longitudBytes);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}
