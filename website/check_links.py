#!/usr/bin/env python3
"""Verify generated website/dist/ internal links, fragment IDs, search index, and hygiene."""
from __future__ import annotations

import json
import os
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "website" / "dist"


class PageInspector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: set[str] = set()
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        amap = dict(attrs)
        if amap.get("id"):
            self.ids.add(amap["id"])
        for attr in ("href", "src", "data-index-url"):
            val = amap.get(attr)
            if val:
                self.links.append(val)


def resolve_local(url: str, current_file: Path, base: str) -> tuple[Path | None, str]:
    path_part, _, frag = url.partition("#")
    if not path_part:
        return current_file, frag
    if path_part.startswith(("http://", "https://", "mailto:", "javascript:", "data:")):
        return None, frag
    if base and path_part.startswith(base + "/"):
        rel = path_part[len(base) + 1 :]
    elif base and path_part == base:
        rel = ""
    elif path_part.startswith("/"):
        rel = path_part[1:]
    else:
        rel = os.path.normpath(os.path.join(os.path.relpath(current_file.parent, DIST), path_part))
    cand = DIST / rel
    if cand.is_dir():
        cand = cand / "index.html"
    return cand, frag


def main() -> None:
    if not DIST.is_dir():
        print(f"FAIL: {DIST} does not exist; run python3 -u website/build.py first", file=sys.stderr)
        sys.exit(1)

    base = os.environ.get("SITE_BASE", "").rstrip("/")
    html_files = sorted(DIST.rglob("*.html"))
    if not html_files:
        print("FAIL: no HTML files found in website/dist", file=sys.stderr)
        sys.exit(1)

    inspectors: dict[Path, PageInspector] = {}
    errs: list[str] = []

    for hf in html_files:
        txt = hf.read_text(encoding="utf-8")
        if re.search(r"\{\{[A-Za-z0-9_.]+\}\}", txt):
            errs.append(f"{hf.relative_to(DIST)}: unexpanded template placeholder found")
        if "\x00TOK" in txt or "TOK0" in txt:
            errs.append(f"{hf.relative_to(DIST)}: unexpanded inline token placeholder found")
        banned_domain = "aortix" + ".dev"
        if banned_domain in txt:
            errs.append(f"{hf.relative_to(DIST)}: unprovisioned placeholder domain found")
        insp = PageInspector()
        insp.feed(txt)
        inspectors[hf.resolve()] = insp

    for hf, insp in inspectors.items():
        rel_src = hf.relative_to(DIST.resolve())
        for url in insp.links:
            target, frag = resolve_local(url, hf, base)
            if target is None:
                continue
            target_res = target.resolve()
            if not target_res.is_file():
                errs.append(f"{rel_src}: broken internal link {url!r} -> {target}")
                continue
            if frag and target_res in inspectors and frag not in inspectors[target_res].ids:
                errs.append(f"{rel_src}: missing anchor #{frag} in {target_res.relative_to(DIST.resolve())}")

    search_path = DIST / "search.json"
    if not search_path.is_file():
        errs.append("missing search.json")
    else:
        entries = json.loads(search_path.read_text(encoding="utf-8"))
        if not entries:
            errs.append("search.json is empty")
        for ent in entries:
            target, _ = resolve_local(ent["url"], DIST / "index.html", base)
            if target is None or not target.is_file():
                errs.append(f"search.json broken url: {ent['url']!r}")

    llms_dist = DIST / "llms.txt"
    if not llms_dist.is_file() or "aortix" not in llms_dist.read_text(encoding="utf-8"):
        errs.append("missing or invalid website/dist/llms.txt")

    if errs:
        for e in errs:
            print(f"FAIL: {e}", file=sys.stderr)
        sys.exit(1)

    total_links = sum(len(i.links) for i in inspectors.values())
    print(f"PASS: verified {len(html_files)} HTML pages, {total_links} links, search.json, and llms.txt")


if __name__ == "__main__":
    main()
