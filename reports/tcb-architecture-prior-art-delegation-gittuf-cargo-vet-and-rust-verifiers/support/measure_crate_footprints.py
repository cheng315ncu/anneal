#!/usr/bin/env python3
"""Reproducibly measure transitive Rust crate, build.rs, and proc-macro footprints.

Runs `cargo metadata --format-version 1 --filter-platform <triple>` on synthetic
single-dependency and composite Cargo manifests in a temporary directory and
counts normal + build dependencies reachable from the root package.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

CASES: list[tuple[str, str]] = [
    ("std_only", ""),
    ("anyhow", 'anyhow = "1"'),
    ("serde_no_derive", 'serde = { version = "1", default-features = false }'),
    ("clap_no_derive", 'clap = { version = "4", default-features = false, features = ["std"] }'),
    ("thiserror", 'thiserror = "2"'),
    ("sha2", 'sha2 = "0.10"'),
    ("serde_json_with_derive", 'serde = { version = "1", features = ["derive"] }\nserde_json = "1"'),
    ("toml", 'toml = "0.8"'),
    ("clap_derive", 'clap = { version = "4", features = ["derive"] }'),
    ("rustls", 'rustls = "0.23"'),
    ("ed25519_dalek", 'ed25519-dalek = "2"'),
    ("git2", 'git2 = "0.20"'),
    ("reqwest_rustls", 'reqwest = { version = "0.12", default-features = false, features = ["rustls-tls"] }'),
    ("gix", 'gix = "0.70"'),
    (
        "bundle_cli_crypto_toml_json",
        'serde = { version = "1", features = ["derive"] }\n'
        'serde_json = "1"\n'
        'toml = "0.8"\n'
        'clap = { version = "4", features = ["derive"] }\n'
        'anyhow = "1"\n'
        'sha2 = "0.10"\n'
        'ed25519-dalek = "2"',
    ),
    (
        "bundle_plus_git2_reqwest",
        'serde = { version = "1", features = ["derive"] }\n'
        'serde_json = "1"\n'
        'toml = "0.8"\n'
        'clap = { version = "4", features = ["derive"] }\n'
        'anyhow = "1"\n'
        'sha2 = "0.10"\n'
        'ed25519-dalek = "2"\n'
        'git2 = "0.20"\n'
        'reqwest = { version = "0.12", default-features = false, features = ["rustls-tls"] }',
    ),
    (
        "bundle_plus_gix",
        'serde = { version = "1", features = ["derive"] }\n'
        'serde_json = "1"\n'
        'toml = "0.8"\n'
        'clap = { version = "4", features = ["derive"] }\n'
        'anyhow = "1"\n'
        'sha2 = "0.10"\n'
        'ed25519-dalek = "2"\n'
        'gix = "0.70"',
    ),
]

TRACKED_ROOTS = {
    "anyhow",
    "clap",
    "ed25519-dalek",
    "git2",
    "gix",
    "reqwest",
    "rustls",
    "serde",
    "serde_json",
    "sha2",
    "thiserror",
    "toml",
}


def measure_case(base: Path, name: str, deps: str, target_triple: str) -> dict:
    crate_dir = base / name
    (crate_dir / "src").mkdir(parents=True, exist_ok=True)
    (crate_dir / "src" / "lib.rs").write_text("pub fn noop() {}\n", encoding="utf-8")
    (crate_dir / "Cargo.toml").write_text(
        f'[package]\nname = "probe_{name}"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\n{deps}\n',
        encoding="utf-8",
    )
    out = subprocess.check_output(
        ["cargo", "metadata", "--format-version", "1", "--filter-platform", target_triple],
        cwd=crate_dir,
        text=True,
    )
    meta = json.loads(out)
    root_id = meta["resolve"]["root"]
    node_map = {node["id"]: node for node in meta["resolve"]["nodes"]}

    visited: set[str] = set()
    stack = [root_id]
    while stack:
        cur = stack.pop()
        if cur in visited:
            continue
        visited.add(cur)
        for dep in node_map[cur]["deps"]:
            kinds = [dk["kind"] for dk in dep.get("dep_kinds", [])]
            if not kinds or any(kind in (None, "build") for kind in kinds):
                stack.append(dep["pkg"])
    visited.discard(root_id)

    pkgs = [pkg for pkg in meta["packages"] if pkg["id"] in visited]
    custom_build = sorted({pkg["name"] for pkg in pkgs if any("custom-build" in t["kind"] for t in pkg["targets"])})
    proc_macros = sorted({pkg["name"] for pkg in pkgs if any("proc-macro" in t["kind"] for t in pkg["targets"])})
    root_versions = {pkg["name"]: pkg["version"] for pkg in pkgs if pkg["name"] in TRACKED_ROOTS}
    return {
        "case": name,
        "root_versions": dict(sorted(root_versions.items())),
        "transitive_crates": len(pkgs),
        "custom_build_count": len(custom_build),
        "proc_macro_count": len(proc_macros),
        "custom_build_crates": custom_build,
        "proc_macro_crates": proc_macros,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", default="x86_64-unknown-linux-gnu")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    rustc_ver = subprocess.check_output(["rustc", "--version"], text=True).strip()
    cargo_ver = subprocess.check_output(["cargo", "--version"], text=True).strip()

    with tempfile.TemporaryDirectory(prefix="crate-footprint-") as tmp:
        base = Path(tmp)
        measurements = [measure_case(base, name, deps, args.target) for name, deps in CASES]

    payload = {
        "target_triple": args.target,
        "rustc_version": rustc_ver,
        "cargo_version": cargo_ver,
        "dependency_scope": "normal + build transitive dependencies reachable from root (excluding dev-dependencies)",
        "measurements": measurements,
    }
    text = json.dumps(payload, indent=2) + "\n"
    if args.out is not None:
        args.out.write_text(text, encoding="utf-8")
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
