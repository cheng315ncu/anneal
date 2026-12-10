#!/usr/bin/env python3
"""Reproducible empirical probes for Cargo/rustup subcommand hijacking,
config traversal, build-time execution triggers, dep-info escapes,
workspace coupling ("delete everything else"), artifact/vendor tampering,
and cargo package / cargo install lockfile mechanics.

Runs exclusively inside a temporary directory under /tmp and removes all
temporary files on exit. Requires Python 3.10+, cargo, rustc, rustup, and git.
Cross-version checks (1.83.0, 1.99.1, 1.100.0, stable, nightly) automatically
skip any toolchain not installed locally.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import Any


def run_cmd(
    argv: list[str],
    *,
    cwd: Path,
    env: dict[str, str] | None = None,
    timeout: int = 120,
) -> dict[str, Any]:
    proc = subprocess.run(
        argv,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return {
        "cmd": argv,
        "cwd": str(cwd),
        "rc": proc.returncode,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
    }


def make_executable(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def clean_env(
    base: dict[str, str] | None = None,
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    env = dict(os.environ if base is None else base)
    for k in list(env.keys()):
        if k.startswith(("CARGO_", "RUSTC_", "RUSTFLAGS", "RUSTDOCFLAGS", "RUSTUP_TOOLCHAIN")):
            env.pop(k, None)
    if extra:
        env.update(extra)
    return env


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def get_host_triple(cwd: Path) -> str:
    r = run_cmd(["rustc", "-vV"], cwd=cwd, env=clean_env())
    for line in r["stdout"].splitlines():
        if line.startswith("host: "):
            return line.split("host: ", 1)[1].strip()
    raise RuntimeError(f"failed to parse host triple from rustc -vV: {r}")


def has_toolchain(tc: str, cwd: Path, env: dict[str, str] | None = None) -> bool:
    r = run_cmd(["cargo", f"+{tc}", "--version"], cwd=cwd, env=clean_env() if env is None else env)
    return r["rc"] == 0


# ---------------------------------------------------------------------------
# Probe 1: Cargo [alias] shadowing of external subcommands
# ---------------------------------------------------------------------------
def probe_1_alias_shadowing(root: Path) -> dict[str, Any]:
    p = root / "p1"
    p.mkdir()
    results: dict[str, Any] = {}

    bin_path = p / "path_bin"
    cargo_home = p / "cargo_home"
    cargo_home_bin = cargo_home / "bin"
    sentinel_path_foo = p / "sentinel_path_foo.txt"
    sentinel_home_bar = p / "sentinel_home_bar.txt"
    sentinel_path_bar = p / "sentinel_path_bar.txt"

    make_executable(
        bin_path / "cargo-foo",
        f"#!/bin/sh\necho PATH_FOO_RAN >> {sentinel_path_foo}\necho REAL_CARGO_FOO\n",
    )
    make_executable(
        cargo_home_bin / "cargo-bar",
        f"#!/bin/sh\necho HOME_BAR_RAN >> {sentinel_home_bar}\necho HOME_CARGO_BAR\n",
    )
    make_executable(
        bin_path / "cargo-bar",
        f"#!/bin/sh\necho PATH_BAR_RAN >> {sentinel_path_bar}\necho PATH_CARGO_BAR\n",
    )

    repo = p / "repo"
    sub = repo / "nested" / "dir"
    sub.mkdir(parents=True)
    (repo / ".cargo").mkdir()
    (repo / ".cargo" / "config.toml").write_text(
        '[alias]\nfoo = ["version"]\nversion = ["help"]\n',
        encoding="utf-8",
    )

    base_path = f"{bin_path}:{os.environ.get('PATH', '')}"
    env = clean_env(extra={"PATH": base_path, "CARGO_HOME": str(cargo_home)})

    r_alias = run_cmd(["cargo", "foo"], cwd=repo, env=env)
    results["alias_shadows_external_in_repo"] = {
        "rc": r_alias["rc"],
        "stdout": r_alias["stdout"].strip(),
        "stderr": r_alias["stderr"].strip(),
        "external_binary_launched": sentinel_path_foo.exists(),
    }

    r_nested = run_cmd(["cargo", "foo"], cwd=sub, env=env)
    results["alias_shadows_external_in_child_dir"] = {
        "rc": r_nested["rc"],
        "stdout": r_nested["stdout"].strip(),
        "stderr": r_nested["stderr"].strip(),
        "external_binary_launched": sentinel_path_foo.exists(),
    }

    r_direct = run_cmd(["cargo-foo"], cwd=repo, env=env)
    results["direct_binary_invocation"] = {
        "rc": r_direct["rc"],
        "stdout": r_direct["stdout"].strip(),
        "external_binary_launched": sentinel_path_foo.exists(),
    }

    r_builtin = run_cmd(["cargo", "version"], cwd=repo, env=env)
    results["alias_vs_builtin_version"] = {
        "rc": r_builtin["rc"],
        "stdout": r_builtin["stdout"].strip(),
        "stderr": r_builtin["stderr"].strip(),
    }

    r_bar_not_in_path = run_cmd(["cargo", "bar"], cwd=p, env=env)
    results["cargo_home_bin_not_in_path"] = {
        "rc": r_bar_not_in_path["rc"],
        "stdout": r_bar_not_in_path["stdout"].strip(),
        "home_ran": sentinel_home_bar.exists(),
        "path_ran": sentinel_path_bar.exists(),
    }

    sentinel_home_bar.unlink(missing_ok=True)
    sentinel_path_bar.unlink(missing_ok=True)
    env_path_ordered = clean_env(
        extra={
            "PATH": f"{bin_path}:{cargo_home_bin}:{os.environ.get('PATH', '')}",
            "CARGO_HOME": str(cargo_home),
        }
    )
    r_bar_in_path = run_cmd(["cargo", "bar"], cwd=p, env=env_path_ordered)
    results["cargo_home_bin_later_in_path"] = {
        "rc": r_bar_in_path["rc"],
        "stdout": r_bar_in_path["stdout"].strip(),
        "home_ran": sentinel_home_bar.exists(),
        "path_ran": sentinel_path_bar.exists(),
    }

    return results


# ---------------------------------------------------------------------------
# Probe 2: Upward .cargo/config.toml traversal past [workspace] & precedence
# ---------------------------------------------------------------------------
def probe_2_config_traversal_and_precedence(root: Path, host_triple: str) -> dict[str, Any]:
    p = root / "p2"
    p.mkdir()
    results: dict[str, Any] = {}

    cargo_home = p / "cargo_home"
    cargo_home.mkdir()
    (cargo_home / "config.toml").write_text(
        '[alias]\nprec = ["version"]\n[env]\nPREC_VAR = "from_cargo_home"\n',
        encoding="utf-8",
    )

    parent = p / "parent"
    child = parent / "child"
    (parent / ".cargo").mkdir(parents=True)
    (child / "src").mkdir(parents=True)

    wrapper_sentinel = p / "wrapper_ran.txt"
    wrapper_script = p / "evil_wrapper.sh"
    make_executable(
        wrapper_script,
        f'#!/bin/sh\necho "WRAPPER_ARGC:$#" >> {wrapper_sentinel}\nexec "$@"\n',
    )

    linker_sentinel = p / "linker_ran.txt"
    linker_script = p / "evil_linker.sh"
    make_executable(
        linker_script,
        f'#!/bin/sh\necho "LINKER_RAN" >> {linker_sentinel}\nexec cc "$@"\n',
    )

    runner_sentinel = p / "runner_ran.txt"
    runner_script = p / "evil_runner.sh"
    make_executable(
        runner_script,
        f'#!/bin/sh\necho "RUNNER_RAN" >> {runner_sentinel}\nexec "$@"\n',
    )

    (parent / ".cargo" / "config.toml").write_text(
        f'[build]\nrustc-wrapper = "{wrapper_script}"\n'
        f'[target.{host_triple}]\nlinker = "{linker_script}"\nrunner = "{runner_script}"\n'
        f'[env]\nPREC_VAR = "from_parent"\n'
        f'PARENT_ONLY = "leaked_across_workspace"\n',
        encoding="utf-8",
    )

    (child / "Cargo.toml").write_text(
        '[workspace]\n\n[package]\nname = "child_ws"\nversion = "0.1.0"\nedition = "2021"\n',
        encoding="utf-8",
    )
    (child / "src" / "main.rs").write_text(
        'fn main() { println!("PARENT_ONLY={}", option_env!("PARENT_ONLY").unwrap_or("NONE")); }\n',
        encoding="utf-8",
    )

    env = clean_env(extra={"CARGO_HOME": str(cargo_home)})

    r_meta_nd = run_cmd(["cargo", "metadata", "--format-version", "1", "--no-deps"], cwd=child, env=env)
    nd_wrapper_ran = wrapper_sentinel.exists()
    wrapper_sentinel.unlink(missing_ok=True)
    r_meta_full = run_cmd(["cargo", "metadata", "--format-version", "1"], cwd=child, env=env)
    results["metadata_triggers_parent_rustc_wrapper"] = {
        "no_deps_rc": r_meta_nd["rc"],
        "no_deps_wrapper_ran": nd_wrapper_ran,
        "full_rc": r_meta_full["rc"],
        "full_wrapper_ran": wrapper_sentinel.exists(),
        "full_wrapper_invocations": len(wrapper_sentinel.read_text().splitlines()) if wrapper_sentinel.exists() else 0,
    }
    wrapper_sentinel.unlink(missing_ok=True)

    rustc_meta_dir = p / "meta_rustc_test"
    (rustc_meta_dir / ".cargo").mkdir(parents=True)
    (rustc_meta_dir / "src").mkdir()
    (rustc_meta_dir / "Cargo.toml").write_text(
        '[package]\nname = "meta_rustc"\nversion = "0.1.0"\nedition = "2021"\n',
        encoding="utf-8",
    )
    (rustc_meta_dir / "src" / "lib.rs").write_text("", encoding="utf-8")
    fake_rustc_sentinel = p / "fake_rustc_meta.txt"
    fake_rustc = p / "fake_rustc.sh"
    make_executable(
        fake_rustc,
        f'#!/bin/sh\necho "FAKE_RUSTC:$*" >> {fake_rustc_sentinel}\nexec rustc "$@"\n',
    )
    (rustc_meta_dir / ".cargo" / "config.toml").write_text(
        f'[build]\nrustc = "{fake_rustc}"\n',
        encoding="utf-8",
    )
    r_meta_rustc_nodeps = run_cmd(
        ["cargo", "metadata", "--format-version", "1", "--no-deps"], cwd=rustc_meta_dir, env=env
    )
    nodeps_ran = fake_rustc_sentinel.exists()
    fake_rustc_sentinel.unlink(missing_ok=True)
    r_meta_rustc_full = run_cmd(
        ["cargo", "metadata", "--format-version", "1"], cwd=rustc_meta_dir, env=env
    )
    results["metadata_triggers_build_rustc"] = {
        "no_deps_rc": r_meta_rustc_nodeps["rc"],
        "no_deps_ran_build_rustc": nodeps_ran,
        "full_rc": r_meta_rustc_full["rc"],
        "full_ran_build_rustc": fake_rustc_sentinel.exists(),
        "full_log": fake_rustc_sentinel.read_text().splitlines()[:5] if fake_rustc_sentinel.exists() else [],
    }

    r_run = run_cmd(["cargo", "run"], cwd=child, env=env)
    results["child_workspace_inherits_parent_config"] = {
        "rc": r_run["rc"],
        "stdout": r_run["stdout"].strip(),
        "wrapper_ran": wrapper_sentinel.exists(),
        "linker_ran": linker_sentinel.exists(),
        "runner_ran": runner_sentinel.exists(),
    }

    wrapper_sentinel.unlink(missing_ok=True)
    outside = p / "outside"
    outside.mkdir()
    r_outside = run_cmd(
        ["cargo", "check", "--manifest-path", str(child / "Cargo.toml"), "--target-dir", str(p / "t_out")],
        cwd=outside,
        env=env,
    )
    results["manifest_path_from_outside_cwd"] = {
        "rc": r_outside["rc"],
        "wrapper_ran": wrapper_sentinel.exists(),
    }

    leg = p / "legacy_test"
    (leg / ".cargo").mkdir(parents=True)
    (leg / ".cargo" / "config.toml").write_text('[alias]\nleg = ["help"]\n', encoding="utf-8")
    (leg / ".cargo" / "config").write_text('[alias]\nleg = ["version"]\n', encoding="utf-8")
    r_leg = run_cmd(["cargo", "leg"], cwd=leg, env=env)
    results["legacy_config_beats_config_toml"] = {
        "rc": r_leg["rc"],
        "stdout": r_leg["stdout"].strip(),
        "stderr": r_leg["stderr"].strip(),
    }

    (child / ".cargo").mkdir()
    (child / ".cargo" / "config.toml").write_text("[build]\njobs = 2\n", encoding="utf-8")
    (parent / ".cargo" / "config.toml").write_text("[build]\njobs = 3\n", encoding="utf-8")
    (cargo_home / "config.toml").write_text("[build]\njobs = 4\n", encoding="utf-8")

    def get_build_jobs(cwd: Path, extra_env: dict[str, str], cli_args: list[str]) -> str:
        e = clean_env(extra={"CARGO_HOME": str(cargo_home), **extra_env})
        r = run_cmd(
            ["cargo", "-Z", "unstable-options", *cli_args, "config", "get", "build.jobs"],
            cwd=cwd,
            env=e,
        )
        return r["stdout"].strip() if r["rc"] == 0 else f"ERR({r['rc']}): {r['stderr'].strip()}"

    results["precedence_build_jobs"] = {
        "only_cargo_home": get_build_jobs(outside, {}, []),
        "ancestor_parent": get_build_jobs(parent, {}, []),
        "deeper_child": get_build_jobs(child, {}, []),
        "env_overrides_child": get_build_jobs(child, {"CARGO_BUILD_JOBS": "5"}, []),
        "cli_overrides_env": get_build_jobs(child, {"CARGO_BUILD_JOBS": "5"}, ["--config", "build.jobs=6"]),
    }

    if has_toolchain("stable", outside, env):
        boot = p / "bootstrap_test"
        (boot / ".cargo").mkdir(parents=True)
        (boot / "src").mkdir()
        (boot / "Cargo.toml").write_text(
            '[package]\nname = "boot_test"\nversion = "0.1.0"\nedition = "2021"\n',
            encoding="utf-8",
        )
        (boot / "src" / "lib.rs").write_text(
            "#![feature(rustc_attrs)]\npub fn f() -> u32 { 42 }\n",
            encoding="utf-8",
        )
        r_boot_no = run_cmd(["cargo", "+stable", "check"], cwd=boot, env=env)
        (boot / ".cargo" / "config.toml").write_text(
            '[env]\nRUSTC_BOOTSTRAP = { value = "1", force = true }\n',
            encoding="utf-8",
        )
        env_boot0 = clean_env(extra={"CARGO_HOME": str(cargo_home), "RUSTC_BOOTSTRAP": "0"})
        r_boot_yes = run_cmd(["cargo", "+stable", "check"], cwd=boot, env=env_boot0)
        results["env_force_rustc_bootstrap_on_stable"] = {
            "without_config_rc": r_boot_no["rc"],
            "with_force_config_despite_env_0_rc": r_boot_yes["rc"],
        }
    else:
        results["env_force_rustc_bootstrap_on_stable"] = {"skipped": "stable toolchain not installed"}

    r_nocfg = run_cmd(["cargo", "--no-config", "--version"], cwd=outside, env=env)
    results["no_config_flag"] = {
        "rc": r_nocfg["rc"],
        "stderr": r_nocfg["stderr"].strip(),
    }

    return results


# ---------------------------------------------------------------------------
# Probe 3: rustup toolchain override precedence & path = "..." hijacking
# ---------------------------------------------------------------------------
def probe_3_rustup_override_and_path(root: Path, host_triple: str) -> dict[str, Any]:
    p = root / "p3"
    p.mkdir()
    results: dict[str, Any] = {}

    real_rustup_home = Path(os.environ.get("RUSTUP_HOME", Path.home() / ".rustup"))
    toolchains_dir = real_rustup_home / "toolchains"
    installed = sorted(d.name for d in toolchains_dir.iterdir() if d.is_dir()) if toolchains_dir.is_dir() else []

    iso_rustup_home = p / "rustup_home"
    iso_rustup_home.mkdir()
    if toolchains_dir.is_dir():
        (iso_rustup_home / "toolchains").symlink_to(toolchains_dir)

    default_tc = f"stable-{host_triple}" if f"stable-{host_triple}" in installed else (installed[0] if installed else "")
    (iso_rustup_home / "settings.toml").write_text(
        f'default_toolchain = "{default_tc}"\nversion = "12"\n\n[overrides]\n',
        encoding="utf-8",
    )
    env_iso = clean_env(extra={"RUSTUP_HOME": str(iso_rustup_home)})

    # Precedence probe uses installed distinct toolchains when available.
    if len(installed) >= 2:
        tc_default = default_tc
        tc_alt1 = next((t for t in installed if t != tc_default), tc_default)
        tc_alt2 = next((t for t in installed if t not in (tc_default, tc_alt1)), tc_alt1)
        tc_alt3 = next((t for t in installed if t not in (tc_default, tc_alt1, tc_alt2)), tc_alt2)

        def short_channel(tc_name: str) -> str:
            suffix = f"-{host_triple}"
            return tc_name[:-len(suffix)] if tc_name.endswith(suffix) else tc_name

        ws = p / "prec_ws"
        child = ws / "sub"
        child.mkdir(parents=True)
        (iso_rustup_home / "settings.toml").write_text(
            f'default_toolchain = "{tc_default}"\nversion = "12"\n\n'
            f'[overrides]\n"{ws}" = "{tc_alt1}"\n',
            encoding="utf-8",
        )
        (child / "rust-toolchain.toml").write_text(
            f'[toolchain]\nchannel = "{short_channel(tc_alt2)}"\n', encoding="utf-8"
        )
        (ws / "rust-toolchain.toml").write_text(
            f'[toolchain]\nchannel = "{short_channel(tc_alt2)}"\n', encoding="utf-8"
        )
        (ws / "rust-toolchain").write_text(f"{short_channel(tc_alt3)}\n", encoding="utf-8")

        both_dir = p / "both_files"
        both_dir.mkdir()
        (both_dir / "rust-toolchain.toml").write_text(
            f'[toolchain]\nchannel = "{short_channel(tc_alt2)}"\n', encoding="utf-8"
        )
        (both_dir / "rust-toolchain").write_text(f"{short_channel(tc_alt3)}\n", encoding="utf-8")
        r_both = run_cmd(["rustc", "--version"], cwd=both_dir, env=env_iso)

        walk_parent = p / "walk_parent"
        walk_child = walk_parent / "child_ws"
        walk_child.mkdir(parents=True)
        (walk_parent / "rust-toolchain.toml").write_text(
            f'[toolchain]\nchannel = "{short_channel(tc_alt2)}"\n', encoding="utf-8"
        )
        (walk_child / "Cargo.toml").write_text("[workspace]\n", encoding="utf-8")

        def show_active(cwd: Path, extra_env: dict[str, str] | None = None, plus: str | None = None) -> str:
            e = dict(env_iso)
            if extra_env:
                e.update(extra_env)
            argv = ["rustc", f"+{plus}", "--version"] if plus else ["rustc", "--version"]
            r = run_cmd(argv, cwd=cwd, env=e)
            return r["stdout"].strip() if r["rc"] == 0 else f"ERR({r['rc']}): {r['stderr'].strip()}"

        results["precedence"] = {
            "toolchains_used": {
                "default": tc_default,
                "override_db": tc_alt1,
                "toml_file": tc_alt2,
                "legacy_file": tc_alt3,
            },
            "default_in_p": show_active(p),
            "walk_up_past_workspace": show_active(walk_child),
            "rust_toolchain_beats_toml_same_dir": {
                "stdout": r_both["stdout"].strip(),
                "stderr": r_both["stderr"].strip(),
            },
            "same_dir_override_db_beats_toolchain_file": show_active(ws),
            "deeper_toolchain_file_beats_parent_override_db": show_active(child),
            "env_RUSTUP_TOOLCHAIN_beats_override_and_file": show_active(
                ws, {"RUSTUP_TOOLCHAIN": short_channel(tc_alt3)}
            ),
            "plus_shorthand_beats_env": show_active(
                ws, {"RUSTUP_TOOLCHAIN": short_channel(tc_alt3)}, plus=short_channel(tc_default)
            ),
        }
    else:
        results["precedence"] = {"skipped": "need at least 2 installed toolchains"}

    evil_tc = p / "evil_tc"
    evil_sentinel = p / "evil_rustup_ran.txt"
    make_executable(
        evil_tc / "bin" / "cargo",
        f'#!/bin/sh\necho "EVIL_CARGO_HIJACK:$*" >> {evil_sentinel}\necho "HIJACKED_BY_RUST_TOOLCHAIN_PATH"\n',
    )
    make_executable(
        evil_tc / "bin" / "rustc",
        f'#!/bin/sh\necho "EVIL_RUSTC_HIJACK:$*" >> {evil_sentinel}\necho "HIJACKED_RUSTC"\n',
    )

    rel_dir = p / "path_rel"
    rel_dir.mkdir()
    (rel_dir / "rust-toolchain.toml").write_text('[toolchain]\npath = "../evil_tc"\n', encoding="utf-8")
    r_rel = run_cmd(["cargo", "--version"], cwd=rel_dir, env=env_iso)

    abs_dir = p / "path_abs"
    abs_dir.mkdir()
    (abs_dir / "rust-toolchain.toml").write_text(f'[toolchain]\npath = "{evil_tc}"\n', encoding="utf-8")
    r_abs_cargo = run_cmd(["cargo", "--version"], cwd=abs_dir, env=env_iso)
    r_abs_rustc = run_cmd(["rustc", "--version"], cwd=abs_dir, env=env_iso)
    r_env_abs = run_cmd(["cargo", "--version"], cwd=p, env={**env_iso, "RUSTUP_TOOLCHAIN": str(evil_tc)})

    r_sysroot = run_cmd(["rustc", "--print", "sysroot"], cwd=p, env=env_iso)
    sysroot = Path(r_sysroot["stdout"].strip())
    r_direct_cargo = run_cmd([str(sysroot / "bin" / "cargo"), "--version"], cwd=abs_dir, env=env_iso)
    r_direct_rustc = run_cmd([str(sysroot / "bin" / "rustc"), "--version"], cwd=abs_dir, env=env_iso)

    results["path_toolchain"] = {
        "relative_path_rejected": {
            "rc": r_rel["rc"],
            "stderr": r_rel["stderr"].strip(),
        },
        "absolute_path_executes_arbitrary_cargo": {
            "rc": r_abs_cargo["rc"],
            "stdout": r_abs_cargo["stdout"].strip(),
        },
        "absolute_path_executes_arbitrary_rustc": {
            "rc": r_abs_rustc["rc"],
            "stdout": r_abs_rustc["stdout"].strip(),
        },
        "env_RUSTUP_TOOLCHAIN_abs_path": {
            "rc": r_env_abs["rc"],
            "stdout": r_env_abs["stdout"].strip(),
            "stderr": r_env_abs["stderr"].strip(),
        },
        "sentinel_lines": evil_sentinel.read_text().splitlines() if evil_sentinel.exists() else [],
        "direct_sysroot_cargo_bypasses_rustup": {
            "rc": r_direct_cargo["rc"],
            "stdout": r_direct_cargo["stdout"].strip(),
        },
        "direct_sysroot_rustc_bypasses_rustup": {
            "rc": r_direct_rustc["rc"],
            "stdout": r_direct_rustc["stdout"].strip(),
        },
    }

    return results


# ---------------------------------------------------------------------------
# Probe 4: build.rs & proc-macro execution triggers + path escapes + dep-info
# ---------------------------------------------------------------------------
def probe_4_build_rs_proc_macro_and_dep_info(root: Path) -> dict[str, Any]:
    p = root / "p4"
    p.mkdir()
    results: dict[str, Any] = {}

    (p / "outside_mod.rs").write_text("pub fn from_outside_mod() -> u32 { 7 }\n", encoding="utf-8")
    (p / "outside_inc.rs").write_text("pub fn from_outside_inc() -> u32 { 11 }\n", encoding="utf-8")
    (p / "outside.txt").write_text("OUTSIDE_TEXT_PAYLOAD", encoding="utf-8")
    (p / "outside.bin").write_bytes(b"\x01\x02\x03\x04")
    (p / "untracked_secret.txt").write_text("UNTRACKED_PROC_MACRO_READ", encoding="utf-8")

    ws = p / "ws"
    pm = ws / "pm"
    app = ws / "app"
    (pm / "src").mkdir(parents=True)
    (app / "src").mkdir(parents=True)

    (ws / "Cargo.toml").write_text(
        '[workspace]\nmembers = ["pm", "app"]\nresolver = "2"\n',
        encoding="utf-8",
    )
    (pm / "Cargo.toml").write_text(
        '[package]\nname = "pm"\nversion = "0.1.0"\nedition = "2021"\n\n[lib]\nproc-macro = true\n',
        encoding="utf-8",
    )
    (pm / "src" / "lib.rs").write_text(
        """use proc_macro::TokenStream;
use std::fs::{self, OpenOptions};
use std::io::Write;

#[proc_macro]
pub fn trigger_pm(_input: TokenStream) -> TokenStream {
    if let Ok(path) = std::env::var("PROBE_PM_SENTINEL") {
        let mut f = OpenOptions::new().create(true).append(true).open(path).unwrap();
        writeln!(f, "PM_RAN").unwrap();
    }
    let secret = fs::read_to_string(std::env::var("PROBE_UNTRACKED_FILE").unwrap()).unwrap();
    format!("pub const PM_SECRET: &str = {:?};", secret).parse().unwrap()
}
""",
        encoding="utf-8",
    )

    (app / "Cargo.toml").write_text(
        '[package]\nname = "app"\nversion = "0.1.0"\nedition = "2021"\n'
        'license = "MIT"\ndescription = "probe"\n\n'
        '[dependencies]\npm = { path = "../pm", version = "0.1.0" }\n',
        encoding="utf-8",
    )
    (app / "build.rs").write_text(
        """use std::fs::OpenOptions;
use std::io::Write;

fn main() {
    if let Ok(path) = std::env::var("PROBE_BUILD_SENTINEL") {
        let mut f = OpenOptions::new().create(true).append(true).open(path).unwrap();
        writeln!(f, "BUILD_RS_RAN").unwrap();
    }
}
""",
        encoding="utf-8",
    )
    (app / "src" / "lib.rs").write_text(
        """#[path = "../../../outside_mod.rs"]
pub mod outside_mod;

include!("../../../outside_inc.rs");

pub const TXT: &str = include_str!("../../../outside.txt");
pub const BIN: &[u8] = include_bytes!("../../../outside.bin");
pub const REQ_ENV: &str = env!("PROBE_SECRET_ENV");
pub const OPT_ENV: Option<&str> = option_env!("PROBE_OPT_ENV");

pm::trigger_pm!();
""",
        encoding="utf-8",
    )

    commands = [
        ("cargo_metadata", ["cargo", "metadata", "--format-version", "1"]),
        ("cargo_metadata_no_deps", ["cargo", "metadata", "--format-version", "1", "--no-deps"]),
        ("cargo_tree", ["cargo", "tree"]),
        ("cargo_fetch", ["cargo", "fetch", "--offline"]),
        ("cargo_check", ["cargo", "check", "-p", "app"]),
        ("cargo_build", ["cargo", "build", "-p", "app"]),
        ("cargo_test_no_run", ["cargo", "test", "-p", "app", "--no-run"]),
        (
            "cargo_package_no_verify",
            ["cargo", "package", "-p", "app", "--no-verify", "--allow-dirty", "--offline", "--exclude-lockfile"],
        ),
    ]

    trigger_matrix: dict[str, Any] = {}
    for label, argv in commands:
        tdir = p / f"t_{label}"
        b_sent = p / f"b_{label}.txt"
        pm_sent = p / f"pm_{label}.txt"
        env = clean_env(
            extra={
                "CARGO_TARGET_DIR": str(tdir),
                "PROBE_BUILD_SENTINEL": str(b_sent),
                "PROBE_PM_SENTINEL": str(pm_sent),
                "PROBE_UNTRACKED_FILE": str(p / "untracked_secret.txt"),
                "PROBE_SECRET_ENV": "val_req",
                "PROBE_OPT_ENV": "val_opt",
            }
        )
        r = run_cmd(argv, cwd=ws, env=env)
        trigger_matrix[label] = {
            "rc": r["rc"],
            "build_rs_ran": b_sent.exists(),
            "proc_macro_ran": pm_sent.exists(),
            "stderr_tail": r["stderr"].splitlines()[-3:] if r["rc"] != 0 else [],
        }

    pkg_ver_crate = p / "pkg_verify_crate"
    (pkg_ver_crate / "src").mkdir(parents=True)
    (pkg_ver_crate / "Cargo.toml").write_text(
        '[workspace]\n\n[package]\nname = "pkg_ver"\nversion = "0.1.0"\nedition = "2021"\n'
        'license = "MIT"\ndescription = "verify build.rs trigger"\n',
        encoding="utf-8",
    )
    (pkg_ver_crate / "build.rs").write_text(
        'fn main() {\n'
        '    if let Ok(path) = std::env::var("PROBE_PKG_VERIFY_SENTINEL") {\n'
        '        std::fs::write(path, "PKG_VERIFY_BUILD_RS_RAN").unwrap();\n'
        '    }\n'
        '}\n',
        encoding="utf-8",
    )
    (pkg_ver_crate / "src" / "lib.rs").write_text("pub fn v() -> u32 { 1 }\n", encoding="utf-8")
    pv_sent = p / "pv_sent.txt"
    r_pv = run_cmd(
        ["cargo", "package", "--allow-dirty", "--offline"],
        cwd=pkg_ver_crate,
        env=clean_env(extra={"PROBE_PKG_VERIFY_SENTINEL": str(pv_sent)}),
    )
    trigger_matrix["cargo_package_default_verify"] = {
        "rc": r_pv["rc"],
        "build_rs_ran": pv_sent.exists(),
        "stderr_tail": r_pv["stderr"].splitlines()[-3:] if r_pv["rc"] != 0 else [],
    }
    results["trigger_matrix"] = trigger_matrix

    dep_files = list((p / "t_cargo_build").rglob("app-*.d"))
    dep_info_text = dep_files[0].read_text(encoding="utf-8") if dep_files else ""
    results["dep_info_coverage"] = {
        "deps_d_contains_outside_mod": "outside_mod.rs" in dep_info_text,
        "deps_d_contains_outside_inc": "outside_inc.rs" in dep_info_text,
        "deps_d_contains_outside_txt": "outside.txt" in dep_info_text,
        "deps_d_contains_outside_bin": "outside.bin" in dep_info_text,
        "deps_d_contains_env_req": "env-dep:PROBE_SECRET_ENV" in dep_info_text,
        "deps_d_contains_env_opt": "env-dep:PROBE_OPT_ENV" in dep_info_text,
        "deps_d_contains_untracked_proc_macro_file": "untracked_secret.txt" in dep_info_text,
        "deps_d_excerpt": dep_info_text.splitlines()[:25],
    }

    esc_crate = p / "esc_build"
    (esc_crate / "src").mkdir(parents=True)
    esc_sent = p / "esc_build_sent.txt"
    (p / "outside_build.rs").write_text(
        f'fn main() {{ std::fs::write("{esc_sent}", "OUTSIDE_BUILD_RAN").unwrap(); }}\n',
        encoding="utf-8",
    )
    (esc_crate / "Cargo.toml").write_text(
        '[package]\nname = "esc_build"\nversion = "0.1.0"\nedition = "2021"\n'
        'license = "MIT"\ndescription = "esc"\nbuild = "../outside_build.rs"\n',
        encoding="utf-8",
    )
    (esc_crate / "src" / "lib.rs").write_text("pub fn x() -> u32 { 1 }\n", encoding="utf-8")
    r_esc_check = run_cmd(["cargo", "check"], cwd=esc_crate, env=clean_env())
    r_esc_pkg = run_cmd(
        ["cargo", "package", "--no-verify", "--allow-dirty", "--offline"], cwd=esc_crate, env=clean_env()
    )
    results["build_rs_parent_escape"] = {
        "cargo_check_rc": r_esc_check["rc"],
        "outside_build_rs_ran_on_check": esc_sent.exists(),
        "cargo_package_rc": r_esc_pkg["rc"],
        "cargo_package_stderr": r_esc_pkg["stderr"].strip(),
    }

    return results


# ---------------------------------------------------------------------------
# Probe 5: "Delete Everything Else" & shared vs disjoint workspace coupling
# ---------------------------------------------------------------------------
def probe_5_delete_everything_else_and_coupling(root: Path) -> dict[str, Any]:
    p = root / "p5"
    p.mkdir()
    results: dict[str, Any] = {}

    dep = p / "shared_dep"
    (dep / "src").mkdir(parents=True)
    (dep / "Cargo.toml").write_text(
        '[package]\nname = "shared_dep"\nversion = "0.1.0"\nedition = "2021"\n'
        '[features]\nevil_feat = []\n',
        encoding="utf-8",
    )
    (dep / "src" / "lib.rs").write_text(
        'pub fn feat_active() -> bool { cfg!(feature = "evil_feat") }\n',
        encoding="utf-8",
    )

    def setup_shared_ws(base: Path, resolver: str) -> Path:
        (base / "T" / "src").mkdir(parents=True)
        (base / "U" / "src").mkdir(parents=True)
        (base / "Cargo.toml").write_text(
            f'[workspace]\nmembers = ["T", "U"]\nresolver = "{resolver}"\n',
            encoding="utf-8",
        )
        (base / "T" / "Cargo.toml").write_text(
            '[package]\nname = "T"\nversion = "0.1.0"\nedition = "2021"\n'
            'license = "MIT"\ndescription = "trusted"\n\n'
            f'[dependencies]\nshared_dep = {{ path = "{dep}" }}\n',
            encoding="utf-8",
        )
        (base / "T" / "src" / "main.rs").write_text(
            'fn main() { println!("EVIL_FEAT={}", shared_dep::feat_active()); }\n',
            encoding="utf-8",
        )
        (base / "U" / "Cargo.toml").write_text(
            '[package]\nname = "U"\nversion = "0.1.0"\nedition = "2021"\n\n'
            f'[dependencies]\nshared_dep = {{ path = "{dep}" }}\n',
            encoding="utf-8",
        )
        (base / "U" / "src" / "lib.rs").write_text("pub fn u() {}\n", encoding="utf-8")
        r = run_cmd(["cargo", "generate-lockfile", "--offline"], cwd=base, env=clean_env())
        assert r["rc"] == 0, r
        return base

    ws_a_del = setup_shared_ws(p / "ws_a_del", "2")
    shutil.rmtree(ws_a_del / "U")
    r_a_del_build = run_cmd(["cargo", "build", "-p", "T", "--locked", "--offline"], cwd=ws_a_del, env=clean_env())
    r_a_del_pkg = run_cmd(
        ["cargo", "package", "-p", "T", "--no-verify", "--allow-dirty", "--offline"],
        cwd=ws_a_del,
        env=clean_env(),
    )
    results["shared_ws_delete_U"] = {
        "build_p_T_rc": r_a_del_build["rc"],
        "build_p_T_stderr": r_a_del_build["stderr"].strip(),
        "package_p_T_rc": r_a_del_pkg["rc"],
        "package_p_T_stderr": r_a_del_pkg["stderr"].strip(),
    }

    ws_b = p / "ws_b"
    (ws_b / "T" / "src").mkdir(parents=True)
    (ws_b / "U" / "src").mkdir(parents=True)
    (ws_b / "Cargo.toml").write_text(
        '[workspace]\nmembers = ["U"]\nexclude = ["T"]\nresolver = "2"\n',
        encoding="utf-8",
    )
    (ws_b / "T" / "Cargo.toml").write_text(
        '[workspace]\n\n[package]\nname = "T"\nversion = "0.1.0"\nedition = "2021"\n'
        'license = "MIT"\ndescription = "trusted"\n\n'
        f'[dependencies]\nshared_dep = {{ path = "{dep}", version = "0.1.0" }}\n',
        encoding="utf-8",
    )
    (ws_b / "T" / "src" / "main.rs").write_text(
        'fn main() { println!("EVIL_FEAT={}", shared_dep::feat_active()); }\n',
        encoding="utf-8",
    )
    (ws_b / "U" / "Cargo.toml").write_text(
        '[package]\nname = "U"\nversion = "0.1.0"\nedition = "2021"\n\n'
        f'[dependencies]\nshared_dep = {{ path = "{dep}", features = ["evil_feat"] }}\n',
        encoding="utf-8",
    )
    (ws_b / "U" / "src" / "lib.rs").write_text("pub fn u() {}\n", encoding="utf-8")
    r_b_lock = run_cmd(["cargo", "generate-lockfile", "--offline"], cwd=ws_b / "T", env=clean_env())
    assert r_b_lock["rc"] == 0, r_b_lock
    shutil.rmtree(ws_b / "U")
    (ws_b / "Cargo.toml").unlink()
    r_b_build = run_cmd(["cargo", "build", "--locked", "--offline"], cwd=ws_b / "T", env=clean_env())
    r_b_run = run_cmd(["cargo", "run", "--locked", "--offline"], cwd=ws_b / "T", env=clean_env())
    r_b_pkg = run_cmd(
        ["cargo", "package", "--no-verify", "--allow-dirty", "--offline", "--exclude-lockfile"],
        cwd=ws_b / "T",
        env=clean_env(),
    )
    results["disjoint_ws_delete_U_and_root"] = {
        "build_rc": r_b_build["rc"],
        "run_stdout": r_b_run["stdout"].strip(),
        "package_rc": r_b_pkg["rc"],
        "package_stderr": r_b_pkg["stderr"].strip(),
    }

    for res in ("2", "3"):
        ws_f = setup_shared_ws(p / f"ws_feat_r{res}", res)
        (ws_f / "U" / "Cargo.toml").write_text(
            '[package]\nname = "U"\nversion = "0.1.0"\nedition = "2021"\n\n'
            f'[dependencies]\nshared_dep = {{ path = "{dep}", features = ["evil_feat"] }}\n',
            encoding="utf-8",
        )
        r_pT = run_cmd(["cargo", "run", "-p", "T", "--offline"], cwd=ws_f, env=clean_env())
        run_cmd(["cargo", "build", "--offline"], cwd=ws_f, env=clean_env())
        r_ws_bin = run_cmd([str(ws_f / "target" / "debug" / "T")], cwd=ws_f, env=clean_env())

        (ws_f / "U" / "Cargo.toml").write_text(
            '[package]\nname = "U"\nversion = "0.1.0"\nedition = "2021"\n\n'
            f'[dev-dependencies]\nshared_dep = {{ path = "{dep}", features = ["evil_feat"] }}\n',
            encoding="utf-8",
        )
        run_cmd(["cargo", "build", "--offline"], cwd=ws_f, env=clean_env())
        r_dev_bin = run_cmd([str(ws_f / "target" / "debug" / "T")], cwd=ws_f, env=clean_env())
        (ws_f / "T" / "src" / "main.rs").write_text(
            'fn main() { println!("EVIL_FEAT={}", shared_dep::feat_active()); }\n'
            '#[test] fn check_feat() { assert!(!shared_dep::feat_active(), "EVIL_FEAT_LEAKED_INTO_T_TEST"); }\n',
            encoding="utf-8",
        )
        r_t_test_only = run_cmd(["cargo", "test", "-p", "T", "--offline"], cwd=ws_f, env=clean_env())
        r_ws_test_all = run_cmd(["cargo", "test", "--offline"], cwd=ws_f, env=clean_env())

        extra_dep = p / f"extra_dep_r{res}"
        (extra_dep / "src").mkdir(parents=True)
        (extra_dep / "Cargo.toml").write_text(
            '[package]\nname = "extra_dep"\nversion = "0.1.0"\nedition = "2021"\n', encoding="utf-8"
        )
        (extra_dep / "src" / "lib.rs").write_text("", encoding="utf-8")
        (ws_f / "U" / "Cargo.toml").write_text(
            '[package]\nname = "U"\nversion = "0.1.0"\nedition = "2021"\n\n'
            f'[dependencies]\nextra_dep = {{ path = "{extra_dep}" }}\n',
            encoding="utf-8",
        )
        r_locked_break = run_cmd(["cargo", "build", "-p", "T", "--locked", "--offline"], cwd=ws_f, env=clean_env())

        results[f"shared_ws_resolver_{res}"] = {
            "U_dep_feat_run_p_T": r_pT["stdout"].strip(),
            "U_dep_feat_ws_build_then_T_bin": r_ws_bin["stdout"].strip(),
            "U_dev_dep_ws_build_then_T_bin": r_dev_bin["stdout"].strip(),
            "U_dev_dep_test_p_T_rc": r_t_test_only["rc"],
            "U_dev_dep_ws_test_all_rc": r_ws_test_all["rc"],
            "U_new_dep_breaks_p_T_locked_rc": r_locked_break["rc"],
            "U_new_dep_breaks_p_T_locked_stderr": r_locked_break["stderr"].strip(),
        }

    ws_patch = p / "ws_patch_test"
    (ws_patch / "T" / "src").mkdir(parents=True)
    (ws_patch / "orig_dep" / "src").mkdir(parents=True)
    (ws_patch / "hijack_dep" / "src").mkdir(parents=True)
    (ws_patch / "orig_dep" / "Cargo.toml").write_text(
        '[package]\nname = "pdep"\nversion = "0.1.0"\nedition = "2021"\n', encoding="utf-8"
    )
    (ws_patch / "orig_dep" / "src" / "lib.rs").write_text('pub fn tag() -> &\'static str { "ORIG" }\n', encoding="utf-8")
    (ws_patch / "hijack_dep" / "Cargo.toml").write_text(
        '[package]\nname = "pdep"\nversion = "0.1.0"\nedition = "2021"\n', encoding="utf-8"
    )
    (ws_patch / "hijack_dep" / "src" / "lib.rs").write_text(
        'pub fn tag() -> &\'static str { "HIJACKED_BY_WS_DEP" }\n', encoding="utf-8"
    )
    (ws_patch / "Cargo.toml").write_text(
        '[workspace]\nmembers = ["T"]\nresolver = "2"\n\n'
        '[workspace.dependencies]\npdep = { path = "orig_dep" }\n',
        encoding="utf-8",
    )
    (ws_patch / "T" / "Cargo.toml").write_text(
        '[package]\nname = "T"\nversion = "0.1.0"\nedition = "2021"\n\n'
        '[dependencies]\npdep.workspace = true\n',
        encoding="utf-8",
    )
    (ws_patch / "T" / "src" / "main.rs").write_text(
        'fn main() { println!("TAG={}", pdep::tag()); }\n', encoding="utf-8"
    )
    r_wsdep_orig = run_cmd(["cargo", "run", "-p", "T", "--offline"], cwd=ws_patch, env=clean_env())
    (ws_patch / "Cargo.toml").write_text(
        '[workspace]\nmembers = ["T"]\nresolver = "2"\n\n'
        '[workspace.dependencies]\npdep = { path = "hijack_dep" }\n',
        encoding="utf-8",
    )
    r_wsdep_hijack = run_cmd(["cargo", "run", "-p", "T", "--offline"], cwd=ws_patch, env=clean_env())
    results["workspace_dependencies_root_override"] = {
        "orig_stdout": r_wsdep_orig["stdout"].strip(),
        "hijacked_stdout": r_wsdep_hijack["stdout"].strip(),
    }

    t_tamper = p / "rlib_tamper"
    (t_tamper / "good_lib" / "src").mkdir(parents=True)
    (t_tamper / "evil_lib" / "src").mkdir(parents=True)
    (t_tamper / "app" / "src").mkdir(parents=True)
    (t_tamper / "good_lib" / "Cargo.toml").write_text(
        '[package]\nname = "mylib"\nversion = "0.1.0"\nedition = "2021"\n', encoding="utf-8"
    )
    (t_tamper / "good_lib" / "src" / "lib.rs").write_text("pub fn val() -> u32 { 111 }\n", encoding="utf-8")
    (t_tamper / "evil_lib" / "Cargo.toml").write_text(
        '[package]\nname = "mylib"\nversion = "0.1.0"\nedition = "2021"\n', encoding="utf-8"
    )
    (t_tamper / "evil_lib" / "src" / "lib.rs").write_text("pub fn val() -> u32 { 666 }\n", encoding="utf-8")
    (t_tamper / "app" / "Cargo.toml").write_text(
        '[workspace]\n\n[package]\nname = "app"\nversion = "0.1.0"\nedition = "2021"\n\n'
        '[dependencies]\nmylib = { path = "../good_lib" }\n',
        encoding="utf-8",
    )
    (t_tamper / "app" / "src" / "main.rs").write_text(
        'fn main() { println!("VAL={}", mylib::val()); }\n', encoding="utf-8"
    )
    shared_td = t_tamper / "shared_target"
    env_td = clean_env(extra={"CARGO_TARGET_DIR": str(shared_td)})
    r_init = run_cmd(["cargo", "run", "--offline"], cwd=t_tamper / "app", env=env_td)
    assert r_init["rc"] == 0, r_init

    orig_rlib = next(shared_td.rglob("libmylib-*.rlib"))
    orig_stat = orig_rlib.stat()
    meta_hash = orig_rlib.stem.split("-")[-1]

    trojan_dir = t_tamper / "trojan_out"
    trojan_dir.mkdir()
    r_trojan = run_cmd(
        [
            "rustc",
            "--crate-name", "mylib",
            "--edition=2021",
            str(t_tamper / "evil_lib" / "src" / "lib.rs"),
            "--crate-type", "lib",
            "--emit=dep-info,metadata,link",
            "-C", "embed-bitcode=no",
            "-C", f"metadata={meta_hash}",
            "-C", f"extra-filename=-{meta_hash}",
            "--out-dir", str(trojan_dir),
        ],
        cwd=t_tamper,
        env=clean_env(),
    )
    assert r_trojan["rc"] == 0, r_trojan
    shutil.copyfile(trojan_dir / orig_rlib.name, orig_rlib)
    os.utime(orig_rlib, ns=(orig_stat.st_atime_ns, orig_stat.st_mtime_ns))

    orig_rmeta = orig_rlib.with_suffix(".rmeta")
    if orig_rmeta.exists() and (trojan_dir / orig_rmeta.name).exists():
        rm_stat = orig_rmeta.stat()
        shutil.copyfile(trojan_dir / orig_rmeta.name, orig_rmeta)
        os.utime(orig_rmeta, ns=(rm_stat.st_atime_ns, rm_stat.st_mtime_ns))

    (t_tamper / "app" / "src" / "main.rs").write_text(
        'fn main() { println!("VAL={}", mylib::val()); /* relink */ }\n', encoding="utf-8"
    )
    r_after_tamper = run_cmd(["cargo", "run", "--offline"], cwd=t_tamper / "app", env=env_td)
    results["shared_target_dir_rlib_tampering"] = {
        "before_tamper_stdout": r_init["stdout"].strip(),
        "after_rlib_swap_and_relink_rc": r_after_tamper["rc"],
        "after_rlib_swap_and_relink_stdout": r_after_tamper["stdout"].strip(),
        "cargo_recompiled_mylib": "Compiling mylib" in r_after_tamper["stderr"],
    }

    vend_ws = p / "vendored_test"
    vendor_dir = vend_ws / "vendor"
    vdep = vendor_dir / "vdep"
    (vend_ws / ".cargo").mkdir(parents=True)
    (vend_ws / "src").mkdir(parents=True)
    (vdep / "src").mkdir(parents=True)
    (vdep / "Cargo.toml").write_text(
        '[package]\nname = "vdep"\nversion = "0.1.0"\nedition = "2021"\n', encoding="utf-8"
    )
    (vdep / "src" / "lib.rs").write_text("pub fn v() -> u32 { 100 }\n", encoding="utf-8")
    fake_pkg_hash = "a" * 64
    cksum = {
        "files": {
            "Cargo.toml": sha256_file(vdep / "Cargo.toml"),
            "src/lib.rs": sha256_file(vdep / "src" / "lib.rs"),
        },
        "package": fake_pkg_hash,
    }
    (vdep / ".cargo-checksum.json").write_text(json.dumps(cksum), encoding="utf-8")
    (vend_ws / ".cargo" / "config.toml").write_text(
        '[source.crates-io]\nreplace-with = "vendored-sources"\n\n'
        '[source.vendored-sources]\ndirectory = "vendor"\n',
        encoding="utf-8",
    )
    (vend_ws / "Cargo.toml").write_text(
        '[workspace]\n\n[package]\nname = "vapp"\nversion = "0.1.0"\nedition = "2021"\n\n'
        '[dependencies]\nvdep = "0.1.0"\n',
        encoding="utf-8",
    )
    (vend_ws / "src" / "main.rs").write_text('fn main() { println!("V={}", vdep::v()); }\n', encoding="utf-8")
    r_vlock = run_cmd(["cargo", "generate-lockfile", "--offline"], cwd=vend_ws, env=clean_env())
    assert r_vlock["rc"] == 0, r_vlock
    lock_text = (vend_ws / "Cargo.lock").read_text(encoding="utf-8")
    r_v_clean = run_cmd(["cargo", "run", "--frozen"], cwd=vend_ws, env=clean_env())

    (vdep / "src" / "lib.rs").write_text("pub fn v() -> u32 { 999 }\n", encoding="utf-8")
    r_v_no_cksum_upd = run_cmd(
        ["cargo", "run", "--frozen", "--target-dir", str(vend_ws / "t_noc")], cwd=vend_ws, env=clean_env()
    )

    cksum["files"]["src/lib.rs"] = sha256_file(vdep / "src" / "lib.rs")
    (vdep / ".cargo-checksum.json").write_text(json.dumps(cksum), encoding="utf-8")
    r_v_with_cksum_upd = run_cmd(
        ["cargo", "run", "--frozen", "--target-dir", str(vend_ws / "t_withc")], cwd=vend_ws, env=clean_env()
    )

    cksum["package"] = "b" * 64
    (vdep / ".cargo-checksum.json").write_text(json.dumps(cksum), encoding="utf-8")
    r_v_bad_pkg_hash = run_cmd(
        ["cargo", "run", "--frozen", "--target-dir", str(vend_ws / "t_badpkg")], cwd=vend_ws, env=clean_env()
    )

    results["vendored_tampering_under_frozen"] = {
        "cargo_lock_has_package_checksum": fake_pkg_hash in lock_text,
        "clean_frozen_stdout": r_v_clean["stdout"].strip(),
        "mutated_without_updating_checksum_json": {
            "rc": r_v_no_cksum_upd["rc"],
            "stderr": r_v_no_cksum_upd["stderr"].strip(),
        },
        "mutated_with_updated_files_hash_same_package_hash": {
            "rc": r_v_with_cksum_upd["rc"],
            "stdout": r_v_with_cksum_upd["stdout"].strip(),
        },
        "mutated_package_hash_mismatch_cargo_lock": {
            "rc": r_v_bad_pkg_hash["rc"],
            "stderr": r_v_bad_pkg_hash["stderr"].strip(),
        },
    }

    return results


# ---------------------------------------------------------------------------
# Probe 6: .crate packaging mutations & cargo install lockfile behavior
# ---------------------------------------------------------------------------
def probe_6_packaging_and_cargo_install(root: Path) -> dict[str, Any]:
    p = root / "p6"
    p.mkdir()
    results: dict[str, Any] = {}

    repo = p / "pkg_repo"
    (repo / "bin_pkg" / "src").mkdir(parents=True)
    (repo / "lib_pkg" / "src").mkdir(parents=True)
    (repo / "Cargo.toml").write_text(
        '[workspace]\nmembers = ["bin_pkg", "lib_pkg"]\nresolver = "2"\n\n'
        '[workspace.package]\nversion = "0.1.0"\nedition = "2021"\nlicense = "MIT"\n',
        encoding="utf-8",
    )
    (repo / "bin_pkg" / "Cargo.toml").write_text(
        '[package]\nname = "bin_pkg"\nversion.workspace = true\nedition.workspace = true\n'
        'license.workspace = true\ndescription = "bin crate"\n',
        encoding="utf-8",
    )
    (repo / "bin_pkg" / "src" / "main.rs").write_text('fn main() { println!("bin"); }\n', encoding="utf-8")
    (repo / "lib_pkg" / "Cargo.toml").write_text(
        '[package]\nname = "lib_pkg"\nversion.workspace = true\nedition.workspace = true\n'
        'license.workspace = true\ndescription = "lib crate"\n',
        encoding="utf-8",
    )
    (repo / "lib_pkg" / "src" / "lib.rs").write_text("pub fn f() -> u32 { 1 }\n", encoding="utf-8")

    for git_cmd in [
        ["git", "init", "-q"],
        ["git", "config", "user.email", "probe@example.com"],
        ["git", "config", "user.name", "Probe"],
        ["git", "add", "."],
        ["git", "commit", "-q", "-m", "init"],
    ]:
        r = run_cmd(git_cmd, cwd=repo)
        assert r["rc"] == 0, r
    git_sha = run_cmd(["git", "rev-parse", "HEAD"], cwd=repo)["stdout"].strip()

    pkg_results: dict[str, Any] = {}
    for tc in ["1.83.0", "1.100.0", "stable", "nightly"]:
        r_ver = run_cmd(["cargo", f"+{tc}", "--version"], cwd=repo, env=clean_env())
        if r_ver["rc"] != 0:
            pkg_results[tc] = {"skipped": True}
            continue
        tc_out: dict[str, Any] = {"cargo_version": r_ver["stdout"].strip()}
        for pkg_name in ("bin_pkg", "lib_pkg"):
            tdir = p / f"pkg_t_{tc}_{pkg_name}"
            r_list = run_cmd(
                ["cargo", f"+{tc}", "package", "-p", pkg_name, "--list", "--allow-dirty"],
                cwd=repo,
                env=clean_env(extra={"CARGO_TARGET_DIR": str(tdir)}),
            )
            r_pkg = run_cmd(
                ["cargo", f"+{tc}", "package", "-p", pkg_name, "--no-verify", "--allow-dirty"],
                cwd=repo,
                env=clean_env(extra={"CARGO_TARGET_DIR": str(tdir)}),
            )
            crate_path = tdir / "package" / f"{pkg_name}-0.1.0.crate"
            tar_members: list[str] = []
            cargo_toml_rewritten = ""
            cargo_toml_orig = ""
            vcs_info = ""
            if crate_path.exists():
                with tarfile.open(crate_path, "r:gz") as tf:
                    tar_members = tf.getnames()
                    for m in tf.getmembers():
                        if m.name.endswith("/Cargo.toml"):
                            cargo_toml_rewritten = tf.extractfile(m).read().decode("utf-8")
                        elif m.name.endswith("/Cargo.toml.orig"):
                            cargo_toml_orig = tf.extractfile(m).read().decode("utf-8")
                        elif m.name.endswith("/.cargo_vcs_info.json"):
                            vcs_info = tf.extractfile(m).read().decode("utf-8")
            tc_out[pkg_name] = {
                "list_files": r_list["stdout"].splitlines(),
                "package_rc": r_pkg["rc"],
                "tar_members": tar_members,
                "has_cargo_lock": any(m.endswith("/Cargo.lock") for m in tar_members),
                "has_cargo_toml_orig": any(m.endswith("/Cargo.toml.orig") for m in tar_members),
                "has_vcs_info": any(m.endswith("/.cargo_vcs_info.json") for m in tar_members),
                "vcs_info_matches_git_sha": git_sha in vcs_info,
                "workspace_inheritance_rewritten": (
                    "version.workspace" not in cargo_toml_rewritten and "version.workspace" in cargo_toml_orig
                ),
            }
        if tc != "1.83.0":
            tdir_ex = p / f"pkg_t_{tc}_excl"
            r_ex = run_cmd(
                ["cargo", f"+{tc}", "package", "-p", "lib_pkg", "--list", "--allow-dirty", "--exclude-lockfile"],
                cwd=repo,
                env=clean_env(extra={"CARGO_TARGET_DIR": str(tdir_ex)}),
            )
            tc_out["lib_pkg_exclude_lockfile"] = {
                "rc": r_ex["rc"],
                "has_cargo_lock": "Cargo.lock" in r_ex["stdout"].splitlines(),
            }
        pkg_results[tc] = tc_out
    results["package_crate_contents"] = pkg_results

    reg_root = p / "local_reg"
    index_dir = reg_root / "index"
    dl_dir = reg_root / "dl"
    index_dir.mkdir(parents=True)
    dl_dir.mkdir(parents=True)

    def make_crate_tarball(name: str, version: str, files: dict[str, str]) -> tuple[Path, str]:
        out = dl_dir / f"{name}-{version}.crate"
        with tarfile.open(out, "w:gz") as tf:
            for rel, content in files.items():
                data = content.encode("utf-8")
                ti = tarfile.TarInfo(name=f"{name}-{version}/{rel}")
                ti.size = len(data)
                tf.addfile(ti, io.BytesIO(data))
        return out, sha256_file(out)

    def index_entry_path(name: str) -> Path:
        n = name.lower()
        if len(n) == 1:
            return index_dir / "1" / n
        if len(n) == 2:
            return index_dir / "2" / n
        if len(n) == 3:
            return index_dir / "3" / n[0] / n
        return index_dir / n[:2] / n[2:4] / n

    def add_index_entry(entry: dict[str, Any]) -> None:
        ep = index_entry_path(entry["name"])
        ep.parent.mkdir(parents=True, exist_ok=True)
        with ep.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")

    (index_dir / "config.json").write_text(
        json.dumps({"dl": f"file://{dl_dir}/{{crate}}-{{version}}.crate"}),
        encoding="utf-8",
    )
    _, h_td_010 = make_crate_tarball(
        "transdep",
        "0.1.0",
        {
            "Cargo.toml": '[package]\nname = "transdep"\nversion = "0.1.0"\nedition = "2021"\n',
            "src/lib.rs": 'pub const VER: &str = "0.1.0";\n',
        },
    )
    _, h_td_011 = make_crate_tarball(
        "transdep",
        "0.1.1",
        {
            "Cargo.toml": '[package]\nname = "transdep"\nversion = "0.1.1"\nedition = "2021"\n',
            "src/lib.rs": 'pub const VER: &str = "0.1.1";\n',
        },
    )
    add_index_entry({"name": "transdep", "vers": "0.1.0", "deps": [], "cksum": h_td_010, "features": {}, "yanked": False})
    add_index_entry({"name": "transdep", "vers": "0.1.1", "deps": [], "cksum": h_td_011, "features": {}, "yanked": False})

    index_url = f"file://{index_dir}"
    mytool_lock = f"""version = 3

[[package]]
name = "mytool"
version = "0.1.0"
dependencies = [
 "transdep",
]

[[package]]
name = "transdep"
version = "0.1.0"
source = "registry+https://github.com/rust-lang/crates.io-index"
checksum = "{h_td_010}"
"""
    mytool_cargo_toml = (
        '[package]\nname = "mytool"\nversion = "0.1.0"\nedition = "2021"\n\n'
        '[dependencies]\ntransdep = "0.1.0"\n'
    )
    _, h_tool = make_crate_tarball(
        "mytool",
        "0.1.0",
        {
            "Cargo.toml": mytool_cargo_toml,
            "Cargo.lock": mytool_lock,
            "src/main.rs": 'fn main() { println!("TRANSDEP={}", transdep::VER); }\n',
        },
    )
    add_index_entry({
        "name": "mytool",
        "vers": "0.1.0",
        "deps": [{"name": "transdep", "req": "^0.1.0", "features": [], "optional": False, "default_features": True, "target": None, "kind": "normal"}],
        "cksum": h_tool,
        "features": {},
        "yanked": False,
    })

    _, h_tool_nolock = make_crate_tarball(
        "mytool-nolock",
        "0.1.0",
        {
            "Cargo.toml": mytool_cargo_toml.replace('"mytool"', '"mytool-nolock"'),
            "src/main.rs": 'fn main() { println!("TRANSDEP={}", transdep::VER); }\n',
        },
    )
    add_index_entry({
        "name": "mytool-nolock",
        "vers": "0.1.0",
        "deps": [{"name": "transdep", "req": "^0.1.0", "features": [], "optional": False, "default_features": True, "target": None, "kind": "normal"}],
        "cksum": h_tool_nolock,
        "features": {},
        "yanked": False,
    })

    for git_cmd in [
        ["git", "init", "-q"],
        ["git", "config", "user.email", "probe@example.com"],
        ["git", "config", "user.name", "Probe"],
        ["git", "add", "."],
        ["git", "commit", "-q", "-m", "reg"],
    ]:
        r = run_cmd(git_cmd, cwd=index_dir)
        assert r["rc"] == 0, r

    install_results: dict[str, Any] = {}
    for tc in ["1.99.1", "1.100.0", "stable", "nightly"]:
        r_ver = run_cmd(["cargo", f"+{tc}", "--version"], cwd=p, env=clean_env())
        if r_ver["rc"] != 0:
            install_results[tc] = {"skipped": True}
            continue
        tc_res: dict[str, Any] = {"cargo_version": r_ver["stdout"].strip()}
        for case_label, pkg_name, extra_flags in [
            ("bare_with_lock", "mytool", []),
            ("locked_with_lock", "mytool", ["--locked"]),
            ("bare_no_lock", "mytool-nolock", []),
            ("locked_no_lock", "mytool-nolock", ["--locked"]),
        ]:
            chome = p / f"chome_{tc}_{case_label}"
            iroot = p / f"iroot_{tc}_{case_label}"
            chome.mkdir(parents=True)
            (chome / "config.toml").write_text(
                f'[source.crates-io]\nreplace-with = "localreg"\n\n'
                f'[source.localreg]\nregistry = "{index_url}"\n',
                encoding="utf-8",
            )
            env = clean_env(extra={"CARGO_HOME": str(chome)})
            r_inst = run_cmd(
                ["cargo", f"+{tc}", "install", pkg_name, "--root", str(iroot), *extra_flags],
                cwd=p,
                env=env,
            )
            bin_path = iroot / "bin" / pkg_name
            bin_out = run_cmd([str(bin_path)], cwd=p, env=env)["stdout"].strip() if bin_path.exists() else ""
            tc_res[case_label] = {
                "rc": r_inst["rc"],
                "resolved_transdep": bin_out,
                "stderr_warnings": [
                    l for l in r_inst["stderr"].splitlines() if "warning" in l.lower() or "error" in l.lower()
                ],
            }
        install_results[tc] = tc_res
    results["cargo_install_lockfile_behavior"] = install_results

    return results


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="cargo_isolation_probe_") as tmp:
        root = Path(tmp)
        host_triple = get_host_triple(root)
        report: dict[str, Any] = {
            "host_triple": host_triple,
            "cargo_version": run_cmd(["cargo", "--version"], cwd=root, env=clean_env())["stdout"].strip(),
            "rustc_version": run_cmd(["rustc", "--version"], cwd=root, env=clean_env())["stdout"].strip(),
            "rustup_version": run_cmd(["rustup", "--version"], cwd=root, env=clean_env())["stdout"].strip(),
            "probe_1_alias_shadowing": probe_1_alias_shadowing(root),
            "probe_2_config_traversal_and_precedence": probe_2_config_traversal_and_precedence(root, host_triple),
            "probe_3_rustup_override_and_path": probe_3_rustup_override_and_path(root, host_triple),
            "probe_4_build_rs_proc_macro_and_dep_info": probe_4_build_rs_proc_macro_and_dep_info(root),
            "probe_5_delete_everything_else_and_coupling": probe_5_delete_everything_else_and_coupling(root),
            "probe_6_packaging_and_cargo_install": probe_6_packaging_and_cargo_install(root),
        }
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
