/**
 * Unit tests for `token.ts`'s pure helpers. This sandbox has no `npm`/
 * `vitest` grant, so these have never actually been run in this slice --
 * see `worker/README.md` for how to run them by hand, and the slice's
 * ledger entry for this being named as a follow-up to verify.
 */
import { describe, expect, it } from "vitest";

import { extraerToken, marcaUtcCompacta, sufijoAleatorio, tokenValido } from "./token";

describe("tokenValido", () => {
  it("accepts a 26-character lowercase Crockford base32 token", () => {
    expect(tokenValido("0123456789abcdefghjkmnpq")).toBe(false); // 24 chars -- too short
    expect(tokenValido("0123456789abcdefghjkmnpqst")).toBe(true); // 26 chars
  });

  it("rejects uppercase", () => {
    expect(tokenValido("0123456789ABCDEFGHJKMNPQST")).toBe(false);
  });

  it("rejects the excluded letters i, l, o, u", () => {
    expect(tokenValido("0123456789abcdefghjkmnpqsi")).toBe(false);
    expect(tokenValido("0123456789abcdefghjkmnpqsl")).toBe(false);
    expect(tokenValido("0123456789abcdefghjkmnpqso")).toBe(false);
    expect(tokenValido("0123456789abcdefghjkmnpqsu")).toBe(false);
  });

  it("rejects a token with a stray character, e.g. an '@' smuggled in", () => {
    expect(tokenValido("0123456789abcdefghjkmnpq@t")).toBe(false);
  });
});

describe("extraerToken", () => {
  it("lowercases the local part of the address", () => {
    expect(extraerToken("ABCdef@entrada.duna.solutions")).toBe("abcdef");
  });

  it("returns null when there is no '@' at all", () => {
    expect(extraerToken("sin-arroba")).toBeNull();
  });

  it("returns null for an address starting with '@'", () => {
    expect(extraerToken("@entrada.duna.solutions")).toBeNull();
  });
});

describe("marcaUtcCompacta", () => {
  it("formats as YYYYMMDDTHHMMSSmmmZ, zero-padded", () => {
    const fecha = new Date(Date.UTC(2026, 11, 3, 9, 5, 7, 42));
    expect(marcaUtcCompacta(fecha)).toBe("20261203T090507042Z");
  });
});

describe("sufijoAleatorio", () => {
  it("returns a hex string of the requested byte length", () => {
    expect(sufijoAleatorio(4)).toMatch(/^[0-9a-f]{8}$/);
  });

  it("is not the same twice in a row (extremely unlikely to collide)", () => {
    expect(sufijoAleatorio()).not.toBe(sufijoAleatorio());
  });
});
