#!/usr/bin/env node
// 21ID brand check. No dependencies. Usage: node check-brand.mjs [dir] [--config brand-check.json]
import { createHash } from "node:crypto";
import { existsSync, readFileSync, readdirSync, realpathSync } from "node:fs";
import { basename, dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const SKIP_DIRS = new Set([
  ".git", "node_modules", "dist", "build", "coverage", ".venv", "venv", "__pycache__",
  ".ruff_cache", ".pytest_cache", ".mypy_cache", ".next", ".demo", ".astro", ".vitepress",
]);
const CODE = /\.(css|scss|sass|less|html|htm|jinja|j2|tsx|ts|jsx|js|mjs|vue|svelte|astro)$/;
const SKIP_FILES = /(\.min\.|\.test\.|\.spec\.|\.d\.ts$)/;
const GENERIC_FONTS = new Set([
  "manrope", "manrope variable", "jetbrains mono", "jetbrains mono variable",
  "serif", "sans-serif", "monospace", "system-ui", "ui-monospace", "ui-sans-serif", "ui-serif",
  "ui-rounded", "math", "emoji", "inherit", "initial", "unset", "revert", "none",
]);
const UNDERLINE_PATH = "M817.827 417H0";
const LOGO_NAME = /^(21\.svg|21id([-_](logo|blue|white|black))*\.(svg|png)|logo[-_]21id.*\.(svg|png)|favicon\.(svg|ico)|apple-touch-icon\.png|icon(-maskable)?-(192|512)\.png)$/i;

const sha = (data) => createHash("sha256").update(data).digest("hex");

function rgbKey(r, g, b) {
  return `${Math.round(r)},${Math.round(g)},${Math.round(b)}`;
}

function parseHex(hex) {
  const h = hex.length <= 4 ? [...hex.slice(0, 3)].map((c) => c + c).join("") : hex.slice(0, 6);
  return [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16));
}

function hslToRgb(h, s, l) {
  const f = (n) => {
    const k = (n + h / 30) % 12;
    return 255 * (l - s * Math.min(l, 1 - l) * Math.max(-1, Math.min(k - 3, 9 - k, 1)));
  };
  return [f(0), f(8), f(4)];
}

// Greys, including the blue- and green-tinted ones, are not accents.
const isAccent = ([r, g, b]) => Math.max(r, g, b) - Math.min(r, g, b) >= 40;

function tokenColours() {
  const css = readFileSync(join(HERE, "tokens.css"), "utf8");
  return new Set([...css.matchAll(/#([0-9a-f]{6}|[0-9a-f]{3})\b/gi)].map((m) => rgbKey(...parseHex(m[1]))));
}

const NAMED = "red|orange|yellow|green|blue|purple|pink|violet|indigo|teal|cyan|magenta|fuchsia|lime|gold|coral|salmon|crimson|turquoise|rebeccapurple|hotpink|tomato|navy|maroon|olive|aqua";
const NAMED_RE = new RegExp(`(?<![-\\w])(?:color|background|background-color|backgroundColor|border-color|borderColor|fill|stroke)\\s*:\\s*["']?[^;"'{}\\n]*?(?<![-\\w.])(${NAMED})(?![-\\w.(])`, "gi");
const TAILWIND_RE = /(?<![-\w])(?:bg|text|border|from|via|to|ring|fill|stroke|shadow|outline|decoration|accent)-(?:red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)-\d{2,3}\b/g;

export function colourFindings(line, allowed) {
  const found = [];
  const test = (text, rgb) => {
    if (isAccent(rgb) && !allowed.has(rgbKey(...rgb))) found.push(text);
  };
  // Hex: skip URL fragments, HTML entities and ids such as href="#add".
  for (const m of line.matchAll(/(?<![&\w/])(?<!href=["'])(?<!url\()#([0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})(?![\w-])/g))
    test(m[0], parseHex(m[1]));
  for (const m of line.matchAll(/\brgba?\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)/g))
    test(m[0] + ")", [+m[1], +m[2], +m[3]]);
  for (const m of line.matchAll(/\bhsla?\(\s*([\d.]+)(?:deg)?[\s,]+([\d.]+)%[\s,]+([\d.]+)%/g))
    test(m[0] + ")", hslToRgb(+m[1], m[2] / 100, m[3] / 100));
  for (const m of line.matchAll(/\boklch\(\s*[\d.]+%?\s+([\d.]+)/g)) if (+m[1] > 0.05) found.push(m[0] + " …)");
  for (const m of line.matchAll(NAMED_RE)) found.push(m[1]);
  for (const m of line.matchAll(TAILWIND_RE)) found.push(m[0]);
  return found;
}

function familyList(value) {
  return value
    .replace(/!important/g, "")
    .replace(/var\([^()]*(\([^()]*\))?[^()]*\)/g, "")
    .split(",")
    .map((f) => f.trim().replace(/^["']+|["']+$/g, "").trim())
    .filter((f) => f && !/[${}()]/.test(f));
}

export function fontFindings(line) {
  const found = [];
  const test = (value) => {
    for (const family of familyList(value)) if (!GENERIC_FONTS.has(family.toLowerCase())) found.push(family);
  };
  // CSS declarations, custom properties named --*font* and JS style objects.
  for (const m of line.matchAll(/(?:font-family|--[\w-]*font-(?:ui|mono|sans|serif|display|body|heading)|--font-[\w-]+)\s*:\s*([^;{}]+)/g)) test(m[1]);
  for (const m of line.matchAll(/fontFamily\s*[:=]\s*\{?\s*(["'`])((?:(?!\1).)*)\1/g)) test(m[2]);
  for (const m of line.matchAll(/(?<![-\w])font\s*:\s*(?:[\w-]+\s+)*?(?:[\d.]+(?:px|rem|em|pt|%)|(?:clamp|calc)\([^;]*?\))(?:\s*\/\s*[\d.]+\w*)?\s+([^;{}]+)/g)) test(m[1]);
  for (const m of line.matchAll(/fonts\.(?:googleapis|gstatic|bunny)\.\w+|use\.typekit\.net/g)) found.push(m[0]);
  for (const m of line.matchAll(/@fontsource(?:-variable)?\/([\w-]+)/g))
    if (!["manrope", "jetbrains-mono"].includes(m[1])) found.push(m[0]);
  return found;
}

const TEXT = String.raw`\s*(?:21\s?ID|\{\s*(?:\{\s*)?t\(\s*["']brand["']\s*\)\s*\}?\s*\})\s*<`;
const LOGO_CLASS = new RegExp(String.raw`class(?:Name)?\s*=\s*["'{\`][^"'\`>}]*(?<![\w])(?:logo|brand|wordmark)(?![\w])[^>]*>${TEXT}`, "gi");

export function logoTextFindings(source) {
  const found = [];
  for (const m of source.matchAll(LOGO_CLASS)) found.push({ index: m.index, text: m[0].slice(-60) });
  for (const header of source.matchAll(/<header\b[\s\S]*?<\/header>/g)) {
    for (const m of header[0].matchAll(new RegExp(">" + TEXT, "g")))
      found.push({ index: header.index + m.index, text: m[0] });
  }
  return found;
}

const globRe = (glob) =>
  // The pattern comes from this repository's own brand-check.json, with metacharacters escaped.
  // nosemgrep: javascript.lang.security.audit.detect-non-literal-regexp.detect-non-literal-regexp
  new RegExp(
    "^" + glob.replace(/[.+^${}()|[\]\\]/g, "\\$&").replace(/\*\*\/?|\*/g, (s) => (s === "*" ? "[^/]*" : ".*")) + "$",
  );

function loadConfig(path) {
  if (!existsSync(path)) return [];
  const { ignore = [] } = JSON.parse(readFileSync(path, "utf8"));
  return ignore.map((entry) => {
    if (!entry.file || !entry.reason?.trim()) throw new Error(`${path}: every ignore entry needs "file" and "reason"`);
    return { ...entry, re: globRe(entry.file) };
  });
}

function walk(dir, out = []) {
  for (const e of readdirSync(dir, { withFileTypes: true })) {
    if (e.name.startsWith("temp-")) continue;
    const path = join(dir, e.name);
    if (e.isDirectory()) {
      if (!SKIP_DIRS.has(e.name)) walk(path, out);
    } else if (e.isFile()) out.push(path);
  }
  return out;
}

export function check(root, configPath = join(root, "brand-check.json")) {
  const hashes = JSON.parse(readFileSync(join(HERE, "hashes.json"), "utf8"));
  const official = new Set(Object.entries(hashes).filter(([n]) => n.startsWith("logo/")).map(([, h]) => h));
  const allowed = tokenColours();
  const ignore = loadConfig(configPath);
  const findings = [];
  const add = (rule, file, line, text) => {
    if (!ignore.some((i) => i.re.test(file) && (!i.rule || i.rule === rule) && (!i.match || text.includes(i.match))))
      findings.push({ rule, file, line, text });
  };
  for (const path of walk(root)) {
    const file = relative(root, path).split("\\").join("/");
    const name = basename(path);
    const isSvg = name.endsWith(".svg");
    if (LOGO_NAME.test(name)) {
      if (!official.has(sha(readFileSync(path)))) add("logo-file", file, 1, `${name} is not an official logo file`);
      continue;
    }
    if (isSvg) {
      const data = readFileSync(path);
      if (data.includes(UNDERLINE_PATH) && !official.has(sha(data))) add("logo-file", file, 1, "modified copy of the logo");
      continue;
    }
    if (name === "tokens.css" && readFileSync(path, "utf8").includes("21ID design tokens")) {
      if (sha(readFileSync(path)) !== hashes["tokens.css"]) add("color", file, 1, "tokens.css differs from brand/tokens.css");
      continue;
    }
    if (!CODE.test(name) || SKIP_FILES.test(name) || name === "check-brand.mjs") continue;
    const source = readFileSync(path, "utf8");
    if (source.length > 1_000_000) continue;
    source.split("\n").forEach((line, i) => {
      for (const text of fontFindings(line)) add("font", file, i + 1, text);
      for (const text of colourFindings(line, allowed)) add("color", file, i + 1, text);
      if (line.includes(UNDERLINE_PATH)) add("logo-file", file, i + 1, "logo redrawn inline; use the file");
    });
    if (/\.(html|htm|jinja|j2|tsx|jsx|vue|svelte|astro)$/.test(name))
      for (const { index, text } of logoTextFindings(source))
        add("logo-text", file, source.slice(0, index).split("\n").length, text.replace(/\s+/g, " "));
  }
  return findings;
}

// Real path: run through a symlink, a plain comparison would check nothing and exit 0.
if (process.argv[1] && realpathSync(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const args = process.argv.slice(2);
  const c = args.indexOf("--config");
  const config = c >= 0 ? resolve(args.splice(c, 2)[1]) : undefined;
  const findings = check(resolve(args[0] ?? "."), config);
  for (const f of findings) console.log(`${f.file}:${f.line} [${f.rule}] ${f.text}`);
  console.log(findings.length ? `brand check: ${findings.length} problem(s)` : "brand check: ok");
  process.exitCode = findings.length ? 1 : 0;
}
