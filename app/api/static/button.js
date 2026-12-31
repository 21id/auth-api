(() => {
  "use strict";

  const script = document.currentScript;
  const local = ["http://localhost:8765", "http://127.0.0.1:8765"].includes(new URL(script.src).origin) &&
    location.origin === "http://127.0.0.1:9999";
  const issuer = local ? "http://127.0.0.1:4444" : "https://auth.21id.uz";
  const { clientId, redirectUri, scope = "openid profile", variant = "1" } = script.dataset;
  const callbackParameters = ["code", "scope", "state", "iss", "session_state", "error", "error_description", "error_uri"];
  const maxAge = 15 * 60 * 1000;

  function emitError(code) {
    window.dispatchEvent(new CustomEvent("21id:error", { detail: { clientId, code } }));
  }

  let callback;
  try {
    callback = new URL(redirectUri);
  } catch {
    emitError("invalid_configuration");
    return;
  }
  if (
    !/^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i.test(clientId) ||
    (!local && callback.protocol !== "https:") || callback.origin !== location.origin ||
    callback.username || callback.password || redirectUri.includes("#") ||
    callbackParameters.some((key) => callback.searchParams.has(key)) ||
    !scope.trim().split(/\s+/).includes("openid")
  ) {
    emitError("invalid_configuration");
    return;
  }

  const storageKey = `21id:pkce:${clientId}:${redirectUri}`;
  const stylesheet = document.createElement("link");
  stylesheet.rel = "stylesheet";
  stylesheet.href = new URL("button.css", script.src).href;
  document.head.append(stylesheet);

  const button = document.createElement("button");
  button.type = "button";
  button.className = "id21-sign-in" + (variant === "2" ? " id21-sign-in-2" : "");
  button.setAttribute("aria-label", "Sign in with 21ID");
  button.textContent = "Sign in with 21ID";

  const status = document.createElement("span");
  status.className = "id21-sign-in-status";
  status.setAttribute("role", "status");
  if (document.body.contains(script)) {
    script.after(button, status);
  } else {
    document.body.append(button, status);
  }

  function reportError(code, message) {
    status.textContent = message;
    emitError(code);
  }

  function base64url(bytes) {
    return btoa(String.fromCharCode(...bytes))
      .replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }

  function random() {
    return base64url(crypto.getRandomValues(new Uint8Array(32)));
  }

  button.addEventListener("click", async () => {
    button.disabled = true;
    status.textContent = "";
    try {
      const verifier = random();
      const state = random();
      const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
      sessionStorage.setItem(storageKey, JSON.stringify({ verifier, state, createdAt: Date.now() }));

      const authorize = new URL("/oauth2/auth", issuer);
      authorize.search = new URLSearchParams({
        client_id: clientId,
        redirect_uri: redirectUri,
        response_type: "code",
        scope,
        state,
        code_challenge: base64url(new Uint8Array(digest)),
        code_challenge_method: "S256",
      });
      location.assign(authorize.href);
    } catch {
      button.disabled = false;
      reportError("authorization_start_failed", "Could not start 21ID sign-in. Please try again.");
    }
  });

  async function finish() {
    const page = new URL(location.href);
    if (page.pathname !== callback.pathname) {
      return;
    }
    const response = new URLSearchParams(page.searchParams);
    if (!response.has("code") && !response.has("error")) {
      return;
    }
    for (const key of callbackParameters) {
      page.searchParams.delete(key);
    }
    const expected = new URLSearchParams(callback.searchParams);
    page.searchParams.sort();
    expected.sort();
    if (page.searchParams.toString() !== expected.toString()) {
      return;
    }
    try {
      const transaction = JSON.parse(sessionStorage.getItem(storageKey) || "null");
      if (!transaction || response.getAll("state").length !== 1 ||
          response.get("state") !== transaction.state) {
        reportError("state_mismatch", "This 21ID sign-in did not start in this tab.");
        return;
      }
      sessionStorage.removeItem(storageKey);
      history.replaceState(history.state, "", callback.href);

      const returnedIssuer = response.get("iss");
      if (Date.now() - transaction.createdAt > maxAge ||
          (returnedIssuer && returnedIssuer !== issuer && returnedIssuer !== issuer + "/")) {
        reportError("invalid_callback", "This 21ID sign-in has expired or is invalid.");
        return;
      }
      if (response.has("error")) {
        reportError("authorization_declined", "21ID sign-in was cancelled or declined.");
        return;
      }
      const code = response.get("code");
      if (!code || response.getAll("code").length !== 1) {
        reportError("invalid_callback", "This 21ID sign-in is invalid.");
        return;
      }

      button.disabled = true;
      const tokenResponse = await fetch(issuer + "/oauth2/token", {
        method: "POST",
        credentials: "omit",
        redirect: "error",
        body: new URLSearchParams({
          grant_type: "authorization_code",
          client_id: clientId,
          redirect_uri: redirectUri,
          code,
          code_verifier: transaction.verifier,
        }),
      });
      if (!tokenResponse.ok) {
        throw new Error("Token exchange failed");
      }
      const token = await tokenResponse.json();
      if (typeof token.access_token !== "string" || !token.access_token) {
        throw new Error("Invalid access token");
      }
      const userinfoResponse = await fetch(issuer + "/userinfo", {
        credentials: "omit",
        redirect: "error",
        headers: { Authorization: `Bearer ${token.access_token}` },
      });
      if (!userinfoResponse.ok) {
        throw new Error("UserInfo request failed");
      }
      const userinfo = await userinfoResponse.json();
      if (typeof userinfo.sub !== "string" || !userinfo.sub) {
        throw new Error("Invalid subject");
      }
      window.dispatchEvent(new CustomEvent("21id:success", { detail: { clientId, token, userinfo } }));
    } catch {
      reportError("authorization_finish_failed", "Could not complete 21ID sign-in. Please try again.");
    } finally {
      button.disabled = false;
    }
  }

  void finish();
})();
