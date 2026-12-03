#!/usr/bin/env python3
"""Publish one GitHub Pages file per public sitemap path.

GitHub Pages serves a directory index and an extensionless HTML file differently:

- ``path/index.html`` alone: ``/path`` is 301 to ``/path/``, and ``/path/`` is 200.
- ``path.html`` alone: ``/path`` is 200, and ``/path/`` is 404.
- both files: ``/path`` and ``/path/`` are both 200. The HTML file wins for the
  URL without a trailing slash, so Pages does not 301 that URL.

The apex sitemap lists paths without a trailing slash (except the homepage).
Each of those paths is written as both ``path.html`` and ``path/index.html``
so www returns HTTP 200 for either form. The browser script still forwards to
the same path on https://pb-consult.com, including the query and hash.
"""

from __future__ import annotations

import argparse
import html
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit

SITEMAP_URL = "https://pb-consult.com/sitemap.xml"
HOST = "pb-consult.com"
APEX = "https://pb-consult.com"
MARKER = "<!-- pb-consult-www-redirect -->"
SITEMAP_NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
SKIP_DIRS = {".git", "scripts"}

REDIRECT_SCRIPT = """\
  var path = window.location.pathname;
  if (path.endsWith("/index.html")) {
    path = path.slice(0, -"index.html".length);
  } else if (path.endsWith("/index")) {
    path = path.slice(0, -"index".length);
  } else if (path.endsWith(".html")) {
    path = path.slice(0, -".html".length);
  }
  if (path === "") path = "/";
  window.location.replace("https://pb-consult.com" + path + window.location.search + window.location.hash);"""

PAGE_TEMPLATE = """\
<!DOCTYPE html>
<html lang="__LANG__">
<head>
<meta charset="utf-8">
<title>Weiterleitung zu pb-consult.com</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<meta http-equiv="refresh" content="0; url=__URL__">
<link rel="canonical" href="__URL__">
<script>
__SCRIPT__
</script>
<noscript><meta http-equiv="refresh" content="0; url=__URL__"></noscript>
</head>
<body>
<p>Weiterleitung zu <a href="__URL__">__URL__</a> …</p>
</body>
</html>
"""


def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def fetch_sitemap(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "www-redirect-pb-consult"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def sitemap_paths(xml_bytes: bytes) -> list[str]:
    root = ET.fromstring(xml_bytes)
    paths: list[str] = []
    seen: set[str] = set()
    for loc in root.findall("sm:url/sm:loc", SITEMAP_NS):
        if loc.text is None:
            raise SystemExit("sitemap contains an empty loc")
        raw = loc.text.strip()
        parts = urlsplit(raw)
        if parts.scheme != "https" or parts.netloc != HOST:
            raise SystemExit(f"sitemap loc is outside https://{HOST}: {raw}")
        if parts.query or parts.fragment:
            raise SystemExit(f"sitemap loc includes a query or fragment: {raw}")
        path = parts.path or "/"
        if path != "/":
            path = path.rstrip("/")
        segments = [segment for segment in path.split("/") if segment != ""]
        if path != "/" and path.split("/")[0] != "":
            raise SystemExit(f"sitemap path is not absolute: {raw}")
        if any(segment in {"", ".", ".."} for segment in segments):
            raise SystemExit(f"sitemap path is not a single public page: {raw}")
        if path in seen:
            continue
        seen.add(path)
        paths.append(path)
    if not paths or paths[0] != "/":
        # Order is not required, but the homepage must be present.
        if "/" not in seen:
            raise SystemExit("sitemap has no homepage loc")
    return paths


def page_url(path: str) -> str:
    if path == "/":
        return APEX + "/"
    return APEX + path


def render_page(path: str) -> str:
    url = html.escape(page_url(path), quote=True)
    lang = "en" if path == "/en" or path.startswith("/en/") else "de"
    return PAGE_TEMPLATE.replace("__LANG__", lang).replace("__URL__", url).replace("__SCRIPT__", REDIRECT_SCRIPT).replace(
        "<!DOCTYPE html>", f"<!DOCTYPE html>\n{MARKER}", 1
    )


def generated_files(root: Path) -> list[Path]:
    found: list[Path] = []
    for path in root.rglob("*.html"):
        if any(part in SKIP_DIRS for part in path.relative_to(root).parts):
            continue
        text = path.read_text(encoding="utf-8")
        if MARKER in text:
            found.append(path)
    return found


def remove_generated(root: Path) -> None:
    for path in generated_files(root):
        path.unlink()
    for directory in sorted((p for p in root.rglob("*") if p.is_dir()), reverse=True):
        if any(part in SKIP_DIRS for part in directory.relative_to(root).parts):
            continue
        if directory == root:
            continue
        if any(directory.iterdir()):
            continue
        directory.rmdir()


def target_files(path: str) -> list[Path]:
    relative = path.lstrip("/")
    return [Path(relative + ".html"), Path(relative) / "index.html"]


def write_pages(root: Path, paths: list[str]) -> list[str]:
    written: list[str] = []
    for path in paths:
        if path == "/":
            continue
        body = render_page(path)
        for relative in target_files(path):
            destination = root / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(body, encoding="utf-8")
            written.append(destination.relative_to(root).as_posix())
    return written


def check_pages(root: Path, paths: list[str]) -> None:
    expected: set[Path] = set()
    subpages = [path for path in paths if path != "/"]
    for path in subpages:
        body = render_page(path)
        url = page_url(path)
        for relative in target_files(path):
            destination = root / relative
            expected.add(destination)
            if not destination.is_file():
                raise SystemExit(f"missing {relative.as_posix()}")
            actual = destination.read_text(encoding="utf-8")
            if actual != body:
                raise SystemExit(f"outdated redirect page: {relative.as_posix()}")
            if f'href="{url}"' not in actual or f"url={url}" not in actual:
                raise SystemExit(f"redirect target mismatch: {relative.as_posix()}")
            if 'href="https://pb-consult.com/"' in actual or "url=https://pb-consult.com/" in actual.split(url, 1)[0]:
                raise SystemExit(f"subpage claims the homepage: {relative.as_posix()}")
            if REDIRECT_SCRIPT not in actual:
                raise SystemExit(f"missing redirect script: {relative.as_posix()}")

    extras = set(generated_files(root)) - expected
    if extras:
        formatted = ", ".join(sorted(path.relative_to(root).as_posix() for path in extras))
        raise SystemExit(f"generated files are not in the sitemap: {formatted}")

    index = (root / "index.html").read_text(encoding="utf-8")
    for snippet in (
        'content="0; url=https://pb-consult.com/"',
        'href="https://pb-consult.com/"',
        REDIRECT_SCRIPT,
    ):
        if snippet not in index:
            raise SystemExit("homepage index.html no longer redirects to https://pb-consult.com/")
    if MARKER in index:
        raise SystemExit("homepage index.html was overwritten by a subpage template")

    missing = (root / "404.html").read_text(encoding="utf-8")
    if 'rel="canonical"' in missing or "<noscript>" in missing:
        raise SystemExit("404.html still publishes a homepage canonical or noscript refresh")
    if REDIRECT_SCRIPT not in missing:
        raise SystemExit("404.html lost the same-path redirect script")

    print(f"checked {len(subpages)} sitemap paths ({len(expected)} files)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify committed pages against the live sitemap")
    parser.add_argument("--sitemap", type=Path, help="read sitemap XML from a file instead of the network")
    args = parser.parse_args()

    xml_bytes = args.sitemap.read_bytes() if args.sitemap else fetch_sitemap(SITEMAP_URL)
    paths = sitemap_paths(xml_bytes)
    root = repo_root()
    if args.check:
        check_pages(root, paths)
        return

    remove_generated(root)
    written = write_pages(root, paths)
    check_pages(root, paths)
    print(f"wrote {len(written)} files for {len(paths) - 1} paths")
    for path in paths:
        print(path)


if __name__ == "__main__":
    try:
        main()
    except urllib.error.URLError as error:
        sys.exit(f"could not fetch sitemap: {error}")
