/**
 * BUZON-REENVIO-RECEPTOR-1 -- the Cloudflare Email Routing Worker that
 * catches every message addressed to `*@entrada.duna.solutions` and lands
 * its raw bytes in R2, for `reenvio.py` (on the buzon side) to pick up
 * later. See `../runbooks/reenvio-cloudflare.md` for how this gets wired up
 * (Email Routing catch-all rule, R2 bucket, `wrangler deploy`) and
 * `../contracts/reenvio-entrada-v1.md` for the wire this worker's half of
 * the contract has to hold.
 *
 * This worker NEVER replies, NEVER forwards, and NEVER tells the sender
 * anything beyond a single generic `setReject()` for an oversized message
 * (the one case Email Routing can bounce without Carlos having to see it).
 * Every other outcome -- a malformed token, any failure writing to R2 -- is
 * a silent accept-and-drop: a bank's automated mailer gets no bounce to
 * misinterpret, and Carlos never sees a stray delivery-failure notice for a
 * mistyped forwarding address that was never his.
 *
 * UNVERIFIED (named in the slice's own ledger entry, `BUZON-REENVIO-
 * RECEPTOR-1`): this was written against this assistant's own prior
 * knowledge of the Email Routing `email()` handler contract (stable since
 * its 2023 launch), because reading Cloudflare's live docs was not
 * available in this dispatched session. In particular: that omitting both
 * `message.forward()` and `message.setReject()` really does accept-and-drop
 * the message with no bounce to the sender, and that `message.rawSize` is
 * cheap to read before the raw stream itself is consumed. The runbook's own
 * manual test (send one real message, see the R2 object appear) is what
 * first proves or disproves this against the real service.
 */

import { extraerToken, marcaUtcCompacta, sufijoAleatorio, tokenValido } from "./token";

export interface Env {
  ENTRADA: R2Bucket;
}

// Mirrors `contracts/reenvio-entrada-v1.md`'s own 10 MB cap -- buzon enforces
// the same number again on its own side of the pipe (`limites.py`'s cousins
// in `reenvio.py`), so a worker-side change to this constant alone would
// silently diverge from what buzon actually accepts; keep the two in sync by
// hand until a shared source exists.
const LIMITE_BYTES = 10 * 1024 * 1024;

export default {
  async email(message: ForwardableEmailMessage, env: Env, _ctx: ExecutionContext): Promise<void> {
    const token = extraerToken(message.to);
    if (token === null || !tokenValido(token)) {
      // Not Carlos's address, or a guessed/mistyped one -- drop it
      // silently. No reject, no forward, no trace.
      return;
    }

    if (message.rawSize > LIMITE_BYTES) {
      message.setReject("message too large");
      return;
    }

    const crudo = await new Response(message.raw).arrayBuffer();
    const clave = `pendientes/${token}/${marcaUtcCompacta(new Date())}-${sufijoAleatorio()}.eml`;
    await env.ENTRADA.put(clave, crudo, {
      httpMetadata: { contentType: "message/rfc822" },
    });

    // No `message.forward()`, no `message.setReject()` -- success is
    // silent, exactly like every other inbound source this mailbox has.
  },
};
