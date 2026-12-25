"use strict";
{
  const { root } = document.body.dataset;
  const ru = document.documentElement.lang === "ru";
  const text = ru
    ? {
        auth: "Сервис входа", web: "Web API", loading: "Загрузка…", parameters: "Параметры",
        body: "Тело запроса", responses: "Ответы",
        unavailable: "Описание API сейчас недоступно. Попробуйте позже или откройте файл:",
      }
    : {
        auth: "Sign-in service", web: "Web API", loading: "Loading…", parameters: "Parameters",
        body: "Request body", responses: "Responses",
        unavailable: "This API description is unavailable right now. Try later or open the file:",
      };
  const METHODS = ["get", "post", "put", "patch", "delete"];

  function el(tag, props = {}, ...children) {
    const node = Object.assign(document.createElement(tag), props);
    node.append(...children.filter(Boolean));
    return node;
  }

  // Schemas as a compact outline, following local $ref only and stopping on cycles.
  function outline(spec, schema, seen = new Set()) {
    if (!schema) return "any";
    if (schema.$ref) {
      const name = schema.$ref.split("/").pop();
      if (seen.has(name) || seen.size > 3) return name;
      return outline(spec, spec.components?.schemas?.[name], new Set([...seen, name]));
    }
    const options = schema.anyOf ?? schema.oneOf;
    if (options) return options.map((option) => outline(spec, option, seen)).join(" | ");
    if (schema.enum) return schema.enum.map((value) => JSON.stringify(value)).join(" | ");
    if (schema.type === "array") return `[${outline(spec, schema.items, seen)}]`;
    if (schema.properties) {
      const required = new Set(schema.required);
      const rows = Object.entries(schema.properties).map(
        ([name, value]) => `${name}${required.has(name) ? "" : "?"}: ${outline(spec, value, seen)}`,
      );
      return `{\n${rows.join(",\n").replace(/^/gm, "  ")}\n}`;
    }
    return schema.type ?? "any";
  }

  function schemaBlock(spec, title, content) {
    const schema = content?.["application/json"]?.schema ?? Object.values(content ?? {})[0]?.schema;
    return schema && el("div", {}, el("h4", { textContent: title }), el("pre", {}, el("code", { textContent: outline(spec, schema) })));
  }

  function operation(spec, path, method, info) {
    const parameters = (info.parameters ?? []).map((parameter) => el("li", {},
      el("code", { textContent: parameter.name }),
      ` (${parameter.in}${parameter.required ? ", required" : ""}): ${outline(spec, parameter.schema)}`,
    ));
    const responses = Object.entries(info.responses ?? {}).map(([status, response]) =>
      el("div", {}, el("p", {}, el("code", { textContent: status }), ` ${response.description ?? ""}`),
        schemaBlock(spec, "", response.content)));
    const node = el("details", { className: "operation" },
      el("summary", {},
        el("span", { className: "method", textContent: method.toUpperCase() }),
        el("code", { textContent: path }),
        ` ${info.summary ?? ""}`,
      ));
    node.dataset.search = `${method} ${path} ${info.summary ?? ""}`.toLowerCase();
    // Build the body only when opened.
    node.addEventListener("toggle", () => {
      node.append(el("div", {},
        info.description && el("p", { textContent: info.description }),
        parameters.length > 0 && el("h4", { textContent: text.parameters }),
        parameters.length > 0 && el("ul", {}, ...parameters),
        schemaBlock(spec, text.body, info.requestBody?.content),
        el("h4", { textContent: text.responses }),
        ...responses,
      ));
      window.addCopyButtons(node);
    }, { once: true });
    return node;
  }

  async function show(holder, url, prefix) {
    const status = el("p", { textContent: text.loading });
    holder.append(status);
    try {
      const response = await fetch(url, { credentials: "omit" });
      if (!response.ok) throw new Error(String(response.status));
      const spec = await response.json();
      const nodes = Object.entries(spec.paths)
        .filter(([path]) => path.startsWith(prefix))
        .flatMap(([path, item]) => METHODS.filter((method) => item[method])
          .map((method) => operation(spec, path, method, item[method])));
      if (!nodes.length) throw new Error("empty");
      status.replaceWith(...nodes);
    } catch {
      status.className = "note";
      status.replaceChildren(`${text.unavailable} `, el("a", { href: url, textContent: url }));
    }
  }

  async function start() {
    const specs = document.getElementById("specs");
    const sources = [["auth", `${root}openapi/auth.json`, "/"]];
    const config = await fetch(`${root}config.json`).then((response) => response.json());
    sources.push(["web", `${config.appUrl}/api/openapi.json`, "/api/v1/"]);
    for (const [key, url, prefix] of sources) {
      const holder = el("div", {}, el("h3", { textContent: text[key] }));
      specs.append(holder);
      void show(holder, url, prefix);
    }
    document.getElementById("filter").addEventListener("input", (event) => {
      const needle = event.target.value.trim().toLowerCase();
      for (const node of specs.querySelectorAll("details.operation")) {
        node.hidden = !node.dataset.search.includes(needle);
      }
    });
  }
  void start();
}
