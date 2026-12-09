#!/usr/bin/env python3
# Copyright 2026 The Fuchsia Authors
#
# Licensed under a BSD-style license <LICENSE-BSD>, Apache License, Version 2.0
# <LICENSE-APACHE or https://www.apache.org/licenses/LICENSE-2.0>, or the MIT
# license <LICENSE-MIT or https://opensource.org/licenses/MIT>, at your option.
# This file may not be copied, modified, or distributed except according to
# those terms.

"""Static schema, fixture-reference, tactic-safety, and Zone-2 hygiene checker
for `site/`."""

from __future__ import annotations

import argparse
import gzip
import json
from pathlib import Path
import re
import sys

BANNED_LEAN_TACTICS_RE = re.compile(r"\b(omega|grind)\b")
Z2_LEAK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("internal_corp_host", re.compile(r"\b[a-z0-9.-]+\.corp\.[a-z0-9.-]+\b", re.I)),
    ("internal_go_link", re.compile(r"(?<![a-zA-Z0-9_/])go/[a-zA-Z0-9_-]{3,}")),
    ("shared_array_buffer", re.compile(r"\bSharedArrayBuffer\b")),
    ("cpp_frontend_leftover", re.compile(r"\bauthoring-cpp\b|\banneal_authoring_cpp\b")),
)

VALID_ENGINES = {"mir_eval", "receipt", "receipt_diff", "kernel_quorum", "lean4", "static_preview"}


def check_specimens(repo_root: Path, manifest: dict[str, object] | None) -> list[str]:
    errors: list[str] = []
    spec_dir = repo_root / "site" / "data" / "specimens"
    if not spec_dir.is_dir():
        return ["missing site/data/specimens/ directory"]

    manifest_fixtures = set((manifest or {}).get("fixtures", {}).keys())

    for p in sorted(spec_dir.glob("*.json")):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception as e:
            errors.append(f"{p.name}: JSON parse error: {e}")
            continue
        if data.get("schema") != "anneal-specimen/1":
            errors.append(f"{p.name}: schema must be 'anneal-specimen/1'")
        if data.get("id") != p.stem:
            errors.append(f"{p.name}: id {data.get('id')!r} != stem {p.stem!r}")
        engine = data.get("engine")
        if engine not in VALID_ENGINES:
            errors.append(f"{p.name}: invalid engine {engine!r}")
        if engine == "lean4":
            lean = data.get("lean") or {}
            for field in ("locked_preamble", "editable_starter", "solution", "locked_epilogue", "target_theorem"):
                if not lean.get(field):
                    errors.append(f"{p.name}: lean.{field} is required")
            # Enforce the 51-module pack constraint: no `omega` or `grind`.
            for field in ("locked_preamble", "editable_starter", "solution", "locked_epilogue"):
                txt = str(lean.get(field, ""))
                # Strip line comments before checking tactics
                code_only = "\n".join(line.split("--", 1)[0] for line in txt.splitlines())
                m = BANNED_LEAN_TACTICS_RE.search(code_only)
                if m:
                    errors.append(
                        f"{p.name}: lean.{field} uses banned tactic {m.group(1)!r} "
                        "(absent from 51-module v4.35.0 foundation pack)"
                    )
        if manifest is not None:
            for key in ("fixture_id", "base_fixture_id", "head_fixture_id"):
                fid = data.get(key)
                if fid and fid not in manifest_fixtures:
                    errors.append(f"{p.name}: missing manifest fixture {fid!r}")
            for v in data.get("variants") or []:
                for key in ("fixture_id", "base_fixture_id", "head_fixture_id"):
                    fid = v.get(key)
                    if fid and fid not in manifest_fixtures:
                        errors.append(f"{p.name}: variant {v.get('id')!r} missing fixture {fid!r}")
            pipe = data.get("spec_pipeline") or {}
            if pipe:
                for key in ("capture_fixture_id", "captured_lean_fixture_id"):
                    fid = pipe.get(key)
                    if fid and fid not in manifest_fixtures:
                        errors.append(f"{p.name}: spec_pipeline.{key} missing fixture {fid!r}")
                man_overlays = set(((manifest.get("tier2_lean") or {}).get("overlays") or {}).keys())
                for ov in pipe.get("overlays") or []:
                    if ov not in man_overlays:
                        errors.append(f"{p.name}: spec_pipeline overlay {ov!r} missing from manifest.tier2_lean.overlays")
            if data.get("capture_mode") == "browser_wasm":
                r2 = manifest.get("tier2_rustc") or {}
                if not (r2.get("assets") or {}).get("capture_wasm"):
                    errors.append(f"{p.name}: capture_mode='browser_wasm' requires manifest.tier2_rustc.assets.capture_wasm")
            tabs = data.get("tabs") or {}
            mir_tab = tabs.get("mir") or {}
            if mir_tab.get("fixture_id") and mir_tab["fixture_id"] not in manifest_fixtures:
                errors.append(f"{p.name}: tabs.mir.fixture_id missing fixture {mir_tab['fixture_id']!r}")
    return errors


def check_z2_hygiene(repo_root: Path, built_dir: Path | None) -> list[str]:
    errors: list[str] = []
    scan_roots = [repo_root / "site"]
    if built_dir is not None and built_dir.is_dir():
        scan_roots.append(built_dir)

    text_exts = {".html", ".md", ".css", ".js", ".mjs", ".json", ".toml", ".xml", ".txt"}
    for root in scan_roots:
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            # Skip vendored CM6 bundle and Emscripten lean-runtime (check only
            # our own files plus HTML/JSON).
            if path.name in ("cm6-anneal.bundle.mjs", "worker-lean.js"):
                continue
            if path.suffix.lower() not in text_exts:
                continue
            try:
                content = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for label, rx in Z2_LEAK_PATTERNS:
                m = rx.search(content)
                if m:
                    errors.append(f"Z2 hygiene ({label}) in {path}: matched {m.group(0)!r}")

    # Check CM6 gzipped bundle budget (<= 145 KiB)
    cm6 = repo_root / "site/static/js/vendor/cm6-anneal.bundle.mjs"
    if cm6.is_file():
        gz_len = len(gzip.compress(cm6.read_bytes(), compresslevel=9, mtime=0))
        if gz_len > 145 * 1024:
            errors.append(f"CM6 bundle exceeds 145 KiB gz cap: {gz_len} B")

    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--built-dir", type=Path, default=None)
    args = parser.parse_args(argv)

    repo_root = args.repo_root.resolve()
    built_dir = args.built_dir.resolve() if args.built_dir else None
    manifest = None
    if built_dir is not None:
        man_path = built_dir / "assets" / "wasm" / "manifest.json"
        if man_path.is_file():
            manifest = json.loads(man_path.read_text(encoding="utf-8"))

    errors = check_specimens(repo_root, manifest) + check_z2_hygiene(repo_root, built_dir)
    if errors:
        for e in errors:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1
    print("OK: specimen schemas, tactic bounds, CM6 size cap, and Z2 hygiene passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
