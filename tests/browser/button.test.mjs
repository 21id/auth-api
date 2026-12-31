import assert from "node:assert/strict";
import { webcrypto } from "node:crypto";
import { readFileSync } from "node:fs";
import { setImmediate } from "node:timers/promises";
import test from "node:test";
import { runInNewContext } from "node:vm";

const source = readFileSync(new URL("../../app/api/static/button.js", import.meta.url), "utf8");
const clientId = "00000000-0000-4000-8000-000000000001";
const redirectUri = "https://example.org/callback?z=2&a=1";

function load(url, storage = new Map(), fetch = () => assert.fail("unexpected request"), variant) {
  const events = [];
  const script = {
    src: "https://app.21id.uz/auth/static/button.js",
    dataset: { clientId, redirectUri, variant },
    after(button) { browser.button = button; },
  };
  const location = new URL(url);
  const browser = {
    navigated: null,
    replaced: null,
    click: null,
    events,
  };
  location.assign = (target) => { browser.navigated = new URL(target); };
  runInNewContext(source, {
    URL, URLSearchParams, Date, Uint8Array, TextEncoder, btoa, CustomEvent,
    location,
    crypto: webcrypto,
    history: { replaceState: (_state, _title, target) => { browser.replaced = target; } },
    sessionStorage: {
      getItem: (key) => storage.get(key),
      setItem: (key, value) => storage.set(key, value),
      removeItem: (key) => storage.delete(key),
    },
    window: { dispatchEvent: (event) => events.push(event) },
    document: {
      currentScript: script,
      head: { append() {} },
      body: { contains: () => true },
      createElement: () => ({
        setAttribute() {},
        addEventListener: (_event, handler) => { browser.click = handler; },
      }),
    },
    fetch,
  });
  return browser;
}

test("rejects a callback on a different origin before enabling sign-in", () => {
  const browser = load("https://elsewhere.example/");
  assert.equal(browser.click, null);
  assert.equal(browser.events[0].type, "21id:error");
  assert.equal(browser.events[0].detail.code, "invalid_configuration");
});

test("redirects with PKCE, exchanges once, and emits UserInfo in the callback", async () => {
  const storage = new Map();
  const start = load("https://example.org/login", storage);
  await start.click();
  const auth = start.navigated;
  assert.equal(auth.origin + auth.pathname, "https://auth.21id.uz/oauth2/auth");
  assert.equal(auth.searchParams.get("redirect_uri"), redirectUri);
  assert.equal(auth.searchParams.get("code_challenge_method"), "S256");

  const requests = [];
  const state = auth.searchParams.get("state");
  const finish = load(`https://example.org/callback?a=1&code=example&scope=openid+profile&state=${state}&z=2`, storage,
    async (url, options) => {
      requests.push([url, options]);
      return {
        ok: true,
        json: async () => url.endsWith("/token") ? { access_token: "example" } : { sub: "student" },
      };
    });
  await setImmediate();

  const [exchange, profile] = requests;
  assert.equal(exchange[0], "https://auth.21id.uz/oauth2/token");
  const verifier = exchange[1].body.get("code_verifier");
  const digest = await webcrypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
  assert.equal(Buffer.from(digest).toString("base64url"), auth.searchParams.get("code_challenge"));
  assert.equal(profile[0], "https://auth.21id.uz/userinfo");
  assert.equal(profile[1].headers.Authorization, "Bearer example");
  assert.equal(storage.size, 0);
  assert.equal(finish.replaced, redirectUri);
  assert.equal(finish.events[0].type, "21id:success");
  assert.equal(finish.events[0].detail.userinfo.sub, "student");
  assert.equal(finish.events[0].detail.token.access_token, "example");
});

test("a callback without matching state makes no token request", () => {
  const browser = load("https://example.org/callback?a=1&code=example&scope=openid+profile&state=unexpected&z=2");
  assert.equal(browser.events[0].type, "21id:error");
  assert.equal(browser.events[0].detail.code, "state_mismatch");
});


test("renders both sign-in button variants with the same accessible label", () => {
  const standard = load("https://example.org/login");
  assert.equal(standard.button.className, "id21-sign-in");
  assert.equal(standard.button.textContent, "Sign in with 21ID");
  const compact = load("https://example.org/login", undefined, undefined, "2");
  assert.equal(compact.button.className, "id21-sign-in id21-sign-in-2");
  assert.equal(compact.button.textContent, "Sign in with 21ID");
});
