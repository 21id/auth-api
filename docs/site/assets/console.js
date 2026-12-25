"use strict";
{
  const { root } = document.body.dataset;
  const lang = document.documentElement.lang;
  const t = {
    en: {
      signIn: "Sign in with 21ID", signOut: "Sign out", signedIn: "Signed in as", waiting: "Finish in the new tab…",
      expired: "Your session ended. Sign in again.", popup_blocked: "Allow pop-ups for this site and try again.",
      access_denied: "Sign-in was declined.", cancelled: "Cancelled.", failed: "Something went wrong:",
      loadFailed: "Could not load the configuration. Reload the page.",
      apps: "Your apps", choose: "Choose an app", none: "No apps yet. Register your first one.",
      register: "Register an app", name: "Name", description: "What the app does", url: "Website (HTTPS)",
      redirect: "Callback URL (HTTPS)", privacy: "Privacy policy URL", tos: "Terms URL", permissions: "Permissions",
      actionScopes: "Other apps' actions (space separated, like app.rooms.book)", reason: "Why you need",
      clientType: "Client type", public: "Public (browser or mobile)", confidential: "Confidential (server with secret)",
      device: "Device flow (screens without a browser)", create: "Create", saved: "Done.",
      status: "Status", testClient: "Test client ID", prodClient: "Production client ID", newSecret: "New test secret",
      secretOnce: "Copy it now. It is shown only once.", testers: "Testers", nickname: "Nickname", invite: "Invite",
      actions: "Your actions", slug: "App slug (chosen once)", action: "Action name", title: "Title", explain: "Description",
      sensitive: "Sensitive", submit: "Send for review", noActions: "No actions yet.",
      keys: "API keys", newKey: "New key", mode: "Key type", live: "Live (production)", test: "Test (sandbox only)", recent: "For this change, sign in again.", signInAgain: "Sign in again", revoke: "Revoke", revoked: "revoked", confirm: "Revoke this key? Servers using it will stop working.",
      templates: "Message templates", templateText: "Message text, with {{placeholders}}", templatesNote: "Templates can be submitted after the app is approved.",
      sandbox: "Sandbox", sandboxHelp: "Pick permissions, preview the consent screen, then sign in as yourself. The data you get back is a made-up test student.",
      preview: "Preview consent", run: "Run test sign-in", runSecret: "A confidential app needs its secret on a server, so use the code below. Test endpoints still work here.",
      claims: "ID token claims", userinfo: "UserInfo", granted: "Granted", call: "Test endpoints", response: "Response",
      template: "Template", values: "Values (JSON)", send: "Check message", code: "Code for this setup",
      introspect: "Check a token from your server", limits: "Message limits", asks: "wants access to", through: "through", badJson: "Values must be valid JSON.",
    },
    ru: {
      signIn: "Войти через 21ID", signOut: "Выйти", signedIn: "Вы вошли как", waiting: "Завершите вход в новой вкладке…",
      expired: "Сессия закончилась. Войдите снова.", popup_blocked: "Разрешите всплывающие окна и попробуйте снова.",
      access_denied: "Вход отклонён.", cancelled: "Отменено.", failed: "Что-то пошло не так:",
      loadFailed: "Не удалось загрузить настройки. Обновите страницу.",
      apps: "Ваши приложения", choose: "Выберите приложение", none: "Пока нет приложений. Зарегистрируйте первое.",
      register: "Зарегистрировать приложение", name: "Название", description: "Что делает приложение", url: "Сайт (HTTPS)",
      redirect: "Адрес возврата (HTTPS)", privacy: "Ссылка на политику конфиденциальности", tos: "Ссылка на условия", permissions: "Разрешения",
      actionScopes: "Действия других приложений (через пробел, например app.rooms.book)", reason: "Зачем нужно",
      clientType: "Тип клиента", public: "Публичный (браузер или телефон)", confidential: "Confidential (сервер с секретом)",
      device: "Device flow (экраны без браузера)", create: "Создать", saved: "Готово.",
      status: "Статус", testClient: "Тестовый client ID", prodClient: "Рабочий client ID", newSecret: "Новый тестовый секрет",
      secretOnce: "Скопируйте сейчас. Больше он не покажется.", testers: "Тестировщики", nickname: "Ник", invite: "Пригласить",
      actions: "Ваши действия", slug: "Slug приложения (выбирается один раз)", action: "Имя действия", title: "Название", explain: "Описание",
      sensitive: "Чувствительное", submit: "Отправить на проверку", noActions: "Пока нет действий.",
      keys: "API-ключи", newKey: "Новый ключ", mode: "Тип ключа", live: "Live (прод)", test: "Test (только песочница)", recent: "Для этого изменения войдите снова.", signInAgain: "Войти снова", revoke: "Отозвать", revoked: "отозван", confirm: "Отозвать ключ? Серверы с ним перестанут работать.",
      templates: "Шаблоны сообщений", templateText: "Текст сообщения с {{подстановками}} латиницей", templatesNote: "Шаблоны можно отправить после одобрения приложения.",
      sandbox: "Тестовый вход", sandboxHelp: "Выберите разрешения, посмотрите экран согласия и войдите под собой. В ответ придут данные выдуманного тестового студента.",
      preview: "Показать согласие", run: "Тестовый вход", runSecret: "Секрет confidential-приложения должен быть только на сервере, используйте код ниже. Тестовые адреса работают и здесь.",
      claims: "Claims ID-токена", userinfo: "UserInfo", granted: "Выдано", call: "Тестовые адреса", response: "Ответ",
      template: "Шаблон", values: "Значения (JSON)", send: "Проверить сообщение", code: "Код для этой настройки",
      introspect: "Проверка токена на сервере", limits: "Лимиты сообщений", asks: "запрашивает доступ", through: "через", badJson: "Значения должны быть корректным JSON.",
    },
  }[lang];
  const LANGS = ["en", "ru", "uz", "uz_new", "tg"];
  const NO_REASON = ["openid", "profile", "offline_access"];
  const ENDPOINTS = [
    ["students", null], ["directory", "directory:read"], ["me/contacts", "contacts:read"],
    ["me/communities", "communities:read"], ["me/card", "card:read"], ["me/school", "school:read"],
  ];

  const host = document.getElementById("console");
  const statusLine = document.getElementById("status");
  let config;
  let catalog = [];
  let session = null;

  function el(tag, props = {}, ...children) {
    const node = Object.assign(document.createElement(tag), props);
    node.append(...children.flat().filter((child) => child !== null && child !== undefined && child !== false));
    return node;
  }
  const field = (label, control) => el("label", {}, label, control);
  const input = (name, extra = {}) => el("input", { name, required: true, ...extra });
  const check = (label, props) => {
    const box = el("input", { type: "checkbox", ...props });
    return el("label", { className: "check" }, box, label);
  };
  const code = (value) => el("pre", {}, el("code", { textContent: value }));
  const json = (value) => code(JSON.stringify(value, null, 2));
  const card = (title, ...children) => el("div", { className: "card" }, el("h2", { textContent: title }), ...children);

  function say(message, error = false) {
    statusLine.textContent = message;
    statusLine.className = error ? "error" : "";
  }

  // Every click and submit goes through here, so errors are always visible.
  async function guard(button, work) {
    if (button) button.disabled = true;
    say("");
    try {
      await work();
      window.addCopyButtons(host);
    } catch (error) {
      if (error.message === "recent_sign_in_required") offerSignIn(work);
      else say(t[error.message] ?? `${t.failed} ${error.message}`, true);
    } finally {
      if (button) button.disabled = false;
    }
  }
  const button = (label, work, props = {}) => {
    const node = el("button", { type: "button", textContent: label, ...props });
    node.addEventListener("click", () => guard(node, work));
    return node;
  };
  // Key and secret changes need a fresh sign-in; then the same change is repeated.
  function offerSignIn(work) {
    say(t.recent, true);
    statusLine.append(" ", button(t.signInAgain, async () => {
      const fresh = await flow(config.clientId, "openid profile apps:manage", { prompt: "login" });
      const sameStudent = fresh.claims.sub === session?.claims.sub;
      session = fresh;
      if (sameStudent) await work();
      else await dashboard();
    }));
    statusLine.scrollIntoView({ block: "nearest" });
  }
  const form = (label, fields, work) => {
    const submit = el("button", { type: "submit", textContent: label });
    const node = el("form", {}, ...fields, el("div", {}, submit));
    node.addEventListener("submit", (event) => {
      event.preventDefault();
      void guard(submit, () => work(new FormData(node), node));
    });
    return node;
  };

  async function call(path, { method = "GET", body, token = session?.accessToken } = {}) {
    const response = await fetch(`${config.appUrl}/api/v1${path}`, {
      method,
      credentials: "omit",
      headers: {
        Authorization: `Bearer ${token}`,
        ...(body && { "Content-Type": "application/json" }),
      },
      body: body && JSON.stringify(body),
    });
    if (response.status === 204) return null;
    const data = await response.json().catch(() => null);
    if (response.ok) return data;
    if (response.status === 401 && token === session?.accessToken) {
      session = null;
      signedOut();
      throw new Error("expired");
    }
    if (data?.code === "recent_sign_in_required") throw new Error(data.code);
    throw new Error(data?.message ?? data?.detail ?? `HTTP ${response.status}`);
  }

  const flow = (clientId, scope, extra) => {
    say(t.waiting);
    return window.authorize({
      issuer: config.issuer,
      clientId,
      redirectUri: `${config.docsUrl}/callback.html`,
      scope,
      extra,
    });
  };

  function signedOut() {
    host.replaceChildren(el("p", {}, button(t.signIn, async () => {
      session = await flow(config.clientId, "openid profile apps:manage");
      catalog = await fetch(`${config.appUrl}/auth/scopes`, { credentials: "omit" })
        .then((response) => {
          if (!response.ok) throw new Error(`/auth/scopes: HTTP ${response.status}`);
          return response.json();
        });
      await dashboard();
      say("");
    })));
  }

  async function dashboard(selected) {
    const apps = await call("/apps");
    const select = el("select", {}, el("option", { value: "", textContent: t.choose }),
      apps.map((app) => el("option", { value: app.id, textContent: app.name })));
    const detail = el("div");
    select.addEventListener("change", () => guard(null, async () => {
      const app = apps.find((item) => item.id === select.value);
      detail.replaceChildren(...(app ? await appCards(app) : []));
    }));
    host.replaceChildren(
      el("div", { className: "row" },
        `${t.signedIn} ${session.claims.preferred_username ?? session.claims.login ?? session.claims.sub}`,
        button(t.signOut, async () => { session = null; signedOut(); }, { className: "ghost" })),
      card(t.apps,
        apps.length ? field(t.apps, select) : el("p", { textContent: t.none }),
        el("details", {}, el("summary", { textContent: t.register }), registerForm())),
      detail,
    );
    if (selected) {
      select.value = selected;
      select.dispatchEvent(new Event("change"));
    }
  }

  function registerForm() {
    const reasons = el("div", { className: "fields" });
    const boxes = el("fieldset", {}, el("legend", { textContent: t.permissions }),
      catalog.filter((scope) => scope.id !== "apps:manage").map((scope) => check(
        `${scope.id}: ${scope.titles?.[lang] ?? scope.titles?.en ?? ""}`,
        { name: "scope", value: scope.id, checked: scope.locked, disabled: scope.locked },
      )));
    const extra = input("actionScopes", { required: false, autocomplete: "off" });
    const scopes = () => [...new Set([
      ...[...boxes.querySelectorAll("input:checked")].map((box) => box.value),
      ...extra.value.split(/\s+/).filter(Boolean),
    ])];
    const refresh = () => {
      const typed = Object.fromEntries([...reasons.querySelectorAll("input")].map((node) => [node.name, node.value]));
      reasons.replaceChildren(...scopes().filter((scope) => !NO_REASON.includes(scope)).map((scope) =>
        field(`${t.reason} ${scope}`, input(`reason:${scope}`, { maxLength: 300, value: typed[`reason:${scope}`] ?? "" }))));
    };
    boxes.addEventListener("change", refresh);
    extra.addEventListener("change", refresh);
    const url = (name) => input(name, { type: "url", pattern: "https://.*", maxLength: 1024 });

    return form(t.create, [
      field(t.name, input("name", { maxLength: 80 })),
      field(t.description, el("textarea", { name: "description", required: true, maxLength: 2000 })),
      field(t.url, url("url")),
      field(t.redirect, url("redirect_uri")),
      field(t.privacy, url("privacy_url")),
      field(t.tos, url("tos_url")),
      boxes,
      field(t.actionScopes, extra),
      reasons,
      field(t.clientType, el("select", { name: "client_type" },
        el("option", { value: "public", textContent: t.public }),
        el("option", { value: "confidential", textContent: t.confidential }))),
      check(t.device, { name: "device_flow" }),
    ], async (data) => {
      refresh();
      const chosen = scopes();
      const app = await call("/apps", {
        method: "POST",
        body: {
          ...Object.fromEntries(["name", "description", "url", "redirect_uri", "privacy_url", "tos_url", "client_type"]
            .map((key) => [key, data.get(key)])),
          domain: new URL(data.get("redirect_uri")).hostname,
          scopes: chosen,
          scope_reasons: Object.fromEntries(chosen.filter((scope) => !NO_REASON.includes(scope))
            .map((scope) => [scope, data.get(`reason:${scope}`) ?? ""])),
          device_flow: data.has("device_flow"),
          hosting: false,
          subdomain: "",
        },
      });
      await dashboard(app.id);
      say(t.saved);
    });
  }

  async function appCards(app) {
    const [actions, keys, templates, limits] = await Promise.all(
      ["actions", "keys", "notification-templates", "message-limits"]
        .map((part) => call(`/apps/${app.id}/${part}`)),
    );
    const secret = el("div");
    const overview = card(app.name,
      el("p", {}, `${t.status}: `, el("strong", { textContent: app.status })),
      el("p", {}, `${t.testClient}: `, el("code", { textContent: app.test_client_id })),
      app.client_id && el("p", {}, `${t.prodClient}: `, el("code", { textContent: app.client_id })),
      app.client_type === "confidential" && button(t.newSecret, async () => {
        const result = await call(`/apps/${app.id}/secret`, { method: "POST", body: { environment: "test" } });
        secret.replaceChildren(el("p", { textContent: t.secretOnce }), code(result.client_secret));
      }),
      secret,
      el("h3", { textContent: t.testers }),
      el("ul", {}, app.testers.map((tester) => el("li", { textContent: `${tester.nickname}: ${tester.status}` }))),
      form(t.invite, [field(t.nickname, input("nickname"))], async (data) => {
        await call(`/apps/${app.id}/testers`, { method: "POST", body: { nickname: data.get("nickname").trim() } });
        await dashboard(app.id);
        say(t.saved);
      }),
    );
    return [overview, sandboxCard(app, templates), actionsCard(app, actions), keysCard(app, keys),
      templatesCard(app, templates, limits)];
  }

  function actionsCard(app, { slug, items }) {
    const path = `/apps/${app.id}/actions`;
    const localized = (prefix, label, maxLength) => el("fieldset", {}, el("legend", { textContent: label }),
      LANGS.map((code_) => field(code_, input(`${prefix}:${code_}`, { maxLength }))));
    const name = (key, extra) => input(key, { pattern: "[a-z0-9_\\-]{2,32}", ...extra });
    return card(t.actions,
      items.length ? el("ul", { className: "items" }, items.map((item) => el("li", {},
        el("code", { textContent: item.id }), ` ${item.status} `,
        item.review_reason && el("span", { className: "error", textContent: item.review_reason }),
        (item.status === "draft" || item.status === "rejected") && button(t.submit, async () => {
          await call(`${path}/${encodeURIComponent(item.id)}`, { method: "PATCH", body: { submit: true } });
          await dashboard(app.id);
          say(t.saved);
        }),
      ))) : el("p", { textContent: t.noActions }),
      el("details", {}, el("summary", { textContent: t.create }), form(t.create, [
        field(t.slug, name("slug", slug ? { value: slug, readOnly: true } : {})),
        field(t.action, name("name")),
        localized("titles", t.title, 120),
        localized("descriptions", t.explain, 500),
        check(t.sensitive, { name: "sensitive" }),
      ], async (data) => {
        const texts = (prefix) => Object.fromEntries(LANGS.map((code_) => [code_, data.get(`${prefix}:${code_}`)]));
        await call(path, {
          method: "POST",
          body: {
            slug: data.get("slug"), name: data.get("name"),
            titles: texts("titles"), descriptions: texts("descriptions"), sensitive: data.has("sensitive"),
          },
        });
        await dashboard(app.id);
        say(t.saved);
      })),
      el("h3", { textContent: t.introspect }),
      code(`curl "${config.appUrl}/api/v1/actions/introspect" \\\n  -H "Authorization: Bearer $APP_API_KEY" \\\n  -H "Content-Type: application/json" \\\n  -d '{"token":"'"$ACCESS_TOKEN"'"}'`),
    );
  }

  function keysCard(app, { items }) {
    const path = `/apps/${app.id}/keys`;
    const fresh = el("div");
    const list = el("ul", { className: "items" });
    const row = (key) => el("li", { className: "row" },
      el("code", { textContent: `${key.prefix}…` }),
      key.mode,
      key.revoked_at ? t.revoked : button(t.revoke, async () => {
        if (!window.confirm(t.confirm)) return;
        await call(`${path}/${key.id}`, { method: "DELETE" });
        await dashboard(app.id);
      }, { className: "ghost" }));
    list.append(...items.map(row));
    const mode = el("select", {}, ["test", "live"].map((value) => el("option", { value, textContent: t[value] })));
    return card(t.keys, list, field(t.mode, mode), button(t.newKey, async () => {
      const key = await call(path, { method: "POST", body: { mode: mode.value } });
      fresh.replaceChildren(el("p", { textContent: t.secretOnce }), code(key.key));
      list.prepend(row(key));
    }), fresh);
  }

  function templatesCard(app, templates, limits) {
    const approved = app.status === "approved";
    return card(t.templates,
      el("ul", { className: "items" }, templates.map((item) => el("li", {},
        el("code", { textContent: item.id }), ` ${item.status}`, el("p", { textContent: item.text })))),
      approved ? form(t.submit, [
        field(t.templateText, el("textarea", { name: "text", required: true, maxLength: 3000 })),
      ], async (data) => {
        const text = data.get("text");
        const fields = Object.fromEntries([...text.matchAll(/\{\{([A-Za-z_]\w*)\}\}/g)]
          .map((match) => [match[1], { type: "string" }]));
        await call(`/apps/${app.id}/notification-templates`, { method: "POST", body: { text, fields } });
        await dashboard(app.id);
        say(t.saved);
      }) : el("p", { className: "note", textContent: t.templatesNote }),
      el("h3", { textContent: t.limits }),
      json(limits),
    );
  }

  function snippet(language, app, scope) {
    const authorizeUrl = `${config.issuer}/oauth2/auth`;
    const tokenUrl = `${config.issuer}/oauth2/token`;
    const secret = app.client_type === "confidential";
    if (language === "python") {
      return `${secret ? "import os\n\n" : ""}from authlib.integrations.starlette_client import OAuth

oauth = OAuth()
oauth.register(
    "id21",
    client_id="${app.test_client_id}",${secret ? '\n    client_secret=os.environ["ID21_CLIENT_SECRET"],' : ""}
    server_metadata_url="${config.issuer}/.well-known/openid-configuration",
    client_kwargs={"scope": "${scope}", "code_challenge_method": "S256",
                   "token_endpoint_auth_method": "${secret ? "client_secret_basic" : "none"}"},
)

async def login(request):
    return await oauth.id21.authorize_redirect(request, "${app.redirect_uri}")

async def callback(request):
    return await oauth.id21.authorize_access_token(request)`;
    }
    if (language === "curl" || secret) {
      return `# 1. Open in a browser (make fresh STATE, NONCE and an S256 CODE_CHALLENGE)
${authorizeUrl}?client_id=${app.test_client_id}&response_type=code&redirect_uri=${encodeURIComponent(app.redirect_uri)}&scope=${encodeURIComponent(scope)}&state=$STATE&nonce=$NONCE&code_challenge=$CODE_CHALLENGE&code_challenge_method=S256

# 2. Check returned state before exchanging the code; validate the ID token and nonce after.
curl ${secret ? `-u "${app.test_client_id}:$CLIENT_SECRET" ` : ""}"${tokenUrl}" \\
  -d grant_type=authorization_code${secret ? "" : ` -d client_id="${app.test_client_id}"`} \\
  -d code="$CODE" -d code_verifier="$CODE_VERIFIER" \\
  -d redirect_uri="${app.redirect_uri}"`;
    }
    return `<script defer src="${config.appUrl}/auth/static/button.js"
        data-client-id="${app.test_client_id}"
        data-redirect-uri="${app.redirect_uri}"
        data-scope="${scope}"></script>`;
  }

  function sandboxCard(app, templates) {
    let test = null;
    const boxes = el("fieldset", {}, el("legend", { textContent: t.permissions }), app.scopes.map((scope) =>
      check(scope, { value: scope, checked: true, disabled: scope === "openid" || scope === "profile" })));
    const chosen = () => [...boxes.querySelectorAll("input:checked")].map((box) => box.value);
    const preview = el("div");
    const result = el("div");
    const output = el("div", { ariaLive: "polite" });
    const snippetBox = el("div");
    const language = el("select", {},
      [["javascript", "JavaScript"], ["python", "Python"], ["curl", "Server (curl)"]]
        .map(([value, textContent]) => el("option", { value, textContent })));
    const redraw = () => {
      snippetBox.replaceChildren(code(snippet(language.value, app, chosen().join(" "))));
      window.addCopyButtons(snippetBox);
    };
    language.addEventListener("change", redraw);
    boxes.addEventListener("change", () => { test = null; preview.replaceChildren(); result.replaceChildren(); redraw(); });
    redraw();

    // The flow's access token if there is one, else a one-hour test token for this app.
    const testToken = async () => {
      test ??= { token: (await call(`/apps/${app.id}/test-token`, { method: "POST" })).token };
      return test.token;
    };
    const sandboxCall = async (path, options) => {
      const data = await call(`/sandbox/${path}`, { ...options, token: await testToken() });
      output.replaceChildren(el("h3", { textContent: `${t.response}: /api/v1/sandbox/${path}` }), json(data));
    };

    return card(t.sandbox,
      el("p", { textContent: t.sandboxHelp }),
      boxes,
      el("div", { className: "row" },
        button(t.preview, async () => {
          const data = await call(`/apps/${app.id}/consent-preview?lang=${lang}`);
          const selected = new Set(chosen());
          const link = (href, label) => href && el("a", { href, textContent: label, target: "_blank", rel: "noopener noreferrer" });
          preview.replaceChildren(el("div", { className: "card preview" },
            data.app.icon_url && el("img", { src: config.appUrl + data.app.icon_url, alt: "" }),
            el("h3", { textContent: `${data.app.name} ${t.asks}` }),
            el("p", { textContent: data.app.domain }),
            data.scopes.filter((scope) => selected.has(scope.id)).map((scope) => check(
              el("span", {},
                el("strong", { textContent: scope.title }),
                scope.provider && ` (${t.through} ${scope.provider.name})`,
                scope.sensitive && ` · ${t.sensitive}`,
                el("br"), scope.description,
                scope.reason && el("br"), scope.reason && el("em", { textContent: scope.reason })),
              { checked: scope.locked, disabled: true },
            )),
            el("p", { className: "row" }, link(data.app.privacy_url, t.privacy), link(data.app.tos_url, t.tos)),
          ));
        }, { className: "ghost" }),
        app.client_type !== "confidential" && button(t.run, async () => {
          const granted = await flow(app.test_client_id, chosen().join(" "), { prompt: "consent" });
          test = { token: granted.accessToken };
          const response = await fetch(`${config.issuer}/userinfo`, {
            credentials: "omit",
            headers: { Authorization: `Bearer ${granted.accessToken}` },
          });
          if (!response.ok) throw new Error(`UserInfo: HTTP ${response.status}`);
          result.replaceChildren(
            el("p", {}, `${t.granted}: `, el("code", { textContent: granted.scope })),
            el("h3", { textContent: t.claims }), json(granted.claims),
            el("h3", { textContent: t.userinfo }), json(await response.json()),
          );
          say(t.saved);
        })),
      app.client_type === "confidential" && el("p", { className: "note", textContent: t.runSecret }),
      preview,
      result,
      el("h3", { textContent: t.call }),
      el("div", { className: "row" }, ENDPOINTS.filter(([, scope]) => !scope || app.scopes.includes(scope))
        .map(([path]) => button(`GET ${path}`, () => sandboxCall(path), { className: "ghost" }))),
      app.scopes.includes("messages:send") && templates.length > 0 && form(t.send, [
        field(t.template, el("select", { name: "template" },
          templates.map((item) => el("option", { value: item.id, textContent: item.text.slice(0, 60) })))),
        field(t.values, el("textarea", { name: "values", value: "{}", spellcheck: false })),
      ], async (data) => {
        let values;
        try {
          values = JSON.parse(data.get("values"));
        } catch {
          throw new Error("badJson");
        }
        await sandboxCall("messages", {
          method: "POST",
          body: { template_id: data.get("template"), recipient: "testanna", values, idempotency_key: crypto.randomUUID() },
        });
      }),
      output,
      el("h3", { textContent: t.code }),
      field(t.code, language),
      snippetBox,
    );
  }

  async function start() {
    try {
      const response = await fetch(`${root}config.json`);
      if (!response.ok) throw new Error(String(response.status));
      config = await response.json();
    } catch {
      say(t.loadFailed, true);
      return;
    }
    signedOut();
  }
  void start();
}
