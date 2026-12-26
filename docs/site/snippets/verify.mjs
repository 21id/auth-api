// Node.js 22+, no packages. Checks launch data on your own server.
import { createPublicKey, verify } from "node:crypto";

const ISSUER = "https://app.21id.uz";
const KEYS_URL = `${ISSUER}/.well-known/21id-launch-keys.json`;
let cache = { keys: [], at: 0 };

async function keyFor(kid) {
  const find = () => cache.keys.find((key) => key.kid === kid);
  const age = Date.now() - cache.at;
  // Refresh every 5 minutes, or at most every 30 s for an unknown (rotated) key.
  if (age > 300_000 || (!find() && age > 30_000)) {
    const response = await fetch(KEYS_URL);
    if (response.ok) cache = { keys: (await response.json()).keys, at: Date.now() };
  }
  return find();
}

export async function verifyLaunch(data, { appId, keys, now = Date.now() / 1000 }) {
  const [head, body, signature] = data.split(".");
  const json = (part) => JSON.parse(Buffer.from(part, "base64url"));
  const header = json(head);
  if (header.alg !== "EdDSA" || header.typ !== "21id-launch+jwt") throw new Error("bad_header");

  const jwk = keys ? keys.find((key) => key.kid === header.kid) : await keyFor(header.kid);
  if (!jwk) throw new Error("unknown_key");
  const publicKey = createPublicKey({ key: jwk, format: "jwk" });
  const signed = Buffer.from(`${head}.${body}`);
  if (!verify(null, signed, publicKey, Buffer.from(signature, "base64url")))
    throw new Error("bad_signature");

  const claims = json(body);
  if (claims.iss !== ISSUER) throw new Error("wrong_issuer");
  if (claims.aud !== appId) throw new Error("wrong_audience");
  if (!(now < claims.exp + 30)) throw new Error("expired");
  if (!(claims.iat <= now + 30)) throw new Error("not_yet_valid");
  return claims;
}
