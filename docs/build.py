"""Build the developer site: python docs/build.py [output-directory] (standard library only)."""
# ruff: noqa: INP001, RUF001 - a standalone script with Russian interface strings

import html
import json
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import urlsplit

DOCS = Path(__file__).resolve().parent
SITE = DOCS / "site"
PAGES = ("index", "reference", "console")
SCRIPTS = {"reference": ["reference.js"], "console": ["oauth.js", "console.js"]}
UI = {
    "en": {
        "index": "Guide",
        "reference": "API reference",
        "console": "Sandbox console",
        "skip": "Skip to content",
        "search": "Search the docs",
        "theme": "Light or dark theme",
        "menu": "Menu",
        "copy": "Copy",
        "copied": "Copied",
        "nothing": "Nothing found",
        "other": "Русский",
        "developers": "Developers",
    },
    "ru": {
        "index": "Руководство",
        "reference": "Справочник API",
        "console": "Песочница",
        "skip": "К содержимому",
        "search": "Поиск по документации",
        "theme": "Светлая или тёмная тема",
        "menu": "Меню",
        "copy": "Копировать",
        "copied": "Скопировано",
        "nothing": "Ничего не найдено",
        "other": "English",
        "developers": "Разработчикам",
    },
}


def origin(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        msg = f"config.json: not an absolute URL: {url!r}"
        raise SystemExit(msg)
    return f"{parts.scheme}://{parts.netloc}"


def csp(config: dict[str, str]) -> str:
    api = origin(config["appUrl"])
    return (
        "default-src 'none'; script-src 'self'; style-src 'self'; "
        f"img-src 'self' data: {api}; connect-src 'self' {origin(config['issuer'])} {api}; "
        "manifest-src 'self'; base-uri 'none'; form-action 'none'"
    )


def fill(text: str, values: dict[str, str]) -> str:
    """Replace %%name%% markers; an unknown name fails the build."""
    return re.sub(r"%%(\w+)%%", lambda match: values[match[1]], text)


def plain(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def sections(page: str, url: str) -> list[dict[str, str]]:
    found = re.findall(
        r'<section id="([\w-]+)"[^>]*>\s*<h2>(.*?)</h2>(.*?)</section>', page, re.DOTALL
    )
    return [
        {"url": f"{url}#{anchor}", "title": plain(title), "text": plain(body)}
        for anchor, title, body in found
    ]


def render(lang: str, name: str, config: dict[str, str]) -> tuple[str, str]:
    text = (SITE / "pages" / lang / f"{name}.html").read_text(encoding="utf-8")
    meta = re.match(r"<!--\s*(.*?)\s*\|\s*(.*?)\s*-->\n", text)
    if meta is None:
        msg = f"{lang}/{name}.html must start with <!-- title | description -->"
        raise SystemExit(msg)
    content = fill(text[meta.end() :], config)
    root = "" if lang == "en" else "../"
    ui = UI[lang]
    current = ' aria-current="page"'
    nav = "".join(
        f'<a href="{page}.html"{current if page == name else ""}>{ui[page]}</a>' for page in PAGES
    )
    other = f"ru/{name}.html" if lang == "en" else f"../{name}.html"
    scripts = "".join(
        f'<script defer src="{root}assets/{script}"></script>'
        for script in ["site.js", *SCRIPTS.get(name, [])]
    )
    layout = (SITE / "layout.html").read_text(encoding="utf-8")
    values = {
        **config,
        **{f"t_{key}": value for key, value in ui.items()},
        "lang": lang,
        "page": name,
        "title": meta[1],
        "description": meta[2],
        "root": root,
        "nav": nav,
        "other_url": other,
        "other_lang": "ru" if lang == "en" else "en",
        "scripts": scripts,
        "csp": csp(config),
        "content": content,
    }
    return fill(layout, values), content


def build(out: Path) -> None:
    config = json.loads((SITE / "config.json").read_text(encoding="utf-8"))
    config = {key: value.rstrip("/") for key, value in config.items()}
    markup = {key: html.escape(value) for key, value in config.items()}
    shutil.copytree(SITE / "assets", out / "assets", dirs_exist_ok=True)
    (out / "ru").mkdir(parents=True, exist_ok=True)
    for lang in UI:
        index: list[dict[str, str]] = []
        for name in PAGES:
            page, content = render(lang, name, markup)
            path = f"{name}.html" if lang == "en" else f"ru/{name}.html"
            (out / path).write_text(page, encoding="utf-8")
            index += sections(content, path)
        (out / f"search-{lang}.json").write_text(
            json.dumps(index, ensure_ascii=False), encoding="utf-8"
        )
    callback = (SITE / "callback.html").read_text(encoding="utf-8")
    (out / "callback.html").write_text(
        fill(callback, {**markup, "csp": csp(config)}), encoding="utf-8"
    )
    llm = (SITE / "llm.txt").read_text(encoding="utf-8")
    (out / "llm.txt").write_text(fill(llm, config), encoding="utf-8")
    (out / "config.json").write_text(json.dumps(config), encoding="utf-8")
    (out / "openapi").mkdir(exist_ok=True)
    spec = DOCS.parent / "openapi.json"
    if spec.is_file():
        shutil.copyfile(spec, out / "openapi" / "auth.json")
    # nginx includes this; frame-ancestors only works as a header.
    (out.parent / "security-headers.conf").write_text(
        f"add_header Content-Security-Policy \"{csp(config)}; frame-ancestors 'none'\" always;\n"
        'add_header X-Content-Type-Options "nosniff" always;\n'
        'add_header Referrer-Policy "no-referrer" always;\n'
        'add_header Permissions-Policy "camera=(), microphone=(), geolocation=()" always;\n'
        'add_header Strict-Transport-Security "max-age=31536000" always;\n'
        'add_header Cache-Control "no-cache" always;\n',
        encoding="utf-8",
    )


if __name__ == "__main__":
    build(Path(sys.argv[1] if len(sys.argv) > 1 else "_site/public").resolve())
