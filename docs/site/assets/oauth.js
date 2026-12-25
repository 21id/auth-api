// Authorization code + PKCE in a second tab. Verifier, state, nonce and tokens live only in memory.
"use strict";
{
  const base64url = (bytes) => btoa(String.fromCharCode(...bytes))
    .replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  const random = () => base64url(crypto.getRandomValues(new Uint8Array(32)));
  const decode = (part) => JSON.parse(new TextDecoder().decode(Uint8Array.from(
    atob(part.replace(/-/g, "+").replace(/_/g, "/")), (char) => char.charCodeAt(0),
  )));
  let cancel = () => {};

  // Must be called straight from a click, so the popup is not blocked.
  window.authorize = async ({ issuer, clientId, redirectUri, scope, extra = {} }) => {
    cancel();
    const popup = window.open("", "_blank");
    if (!popup) throw new Error("popup_blocked");
    popup.opener = null;
    const state = random();
    const nonce = random();
    const verifier = random();
    const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));

    const channel = new BroadcastChannel("21id-docs-oauth");
    let timer;
    const answer = new Promise((resolve, reject) => {
      cancel = () => reject(new Error("cancelled"));
      timer = setTimeout(() => reject(new Error("timeout")), 10 * 60 * 1000);
      channel.onmessage = ({ data }) => {
        const query = new URLSearchParams(data);
        // Another tab's sign-in, or a forged response: keep waiting for ours.
        if (query.get("state") === state) resolve(query);
      };
    });
    const url = new URL(`${issuer}/oauth2/auth`);
    url.search = new URLSearchParams({
      ...extra,
      client_id: clientId,
      redirect_uri: redirectUri,
      response_type: "code",
      scope,
      state,
      nonce,
      code_challenge: base64url(new Uint8Array(digest)),
      code_challenge_method: "S256",
    });
    popup.location.replace(url.href);

    let query;
    try {
      query = await answer;
    } finally {
      clearTimeout(timer);
      channel.close();
    }
    if (query.has("error")) throw new Error(query.get("error"));
    const returnedIssuer = query.get("iss")?.replace(/\/$/, "");
    if (returnedIssuer && returnedIssuer !== issuer) throw new Error("issuer_mismatch");
    const response = await fetch(`${issuer}/oauth2/token`, {
      method: "POST",
      credentials: "omit",
      redirect: "error",
      body: new URLSearchParams({
        grant_type: "authorization_code",
        client_id: clientId,
        redirect_uri: redirectUri,
        code: query.get("code") ?? "",
        code_verifier: verifier,
      }),
    });
    const token = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(token.error || "token_exchange_failed");
    // The ID token comes straight from the token endpoint over TLS; check who it is for.
    const claims = decode(token.id_token.split(".")[1]);
    if (
      claims.nonce !== nonce ||
      claims.iss.replace(/\/$/, "") !== issuer ||
      ![claims.aud].flat().includes(clientId) ||
      claims.exp * 1000 <= Date.now()
    ) {
      throw new Error("invalid_id_token");
    }
    return { accessToken: token.access_token, scope: token.scope ?? "", claims };
  };
}
