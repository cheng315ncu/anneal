#!/usr/bin/env python3
"""Reproduce Cargo wrapper precedence, rustc_private proc-macro/MIR binding,
host-vs-target --target differentiation, and cross-repo [patch] hijacking.

Uses only the Python 3 standard library plus local cargo/rustc toolchains.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path


def resolve_toolchain_bin(tool: str, toolchain: str | None) -> str:
    if toolchain and shutil.which("rustup"):
        out = subprocess.check_output(
            ["rustup", "which", "--toolchain", toolchain, tool],
            text=True,
        ).strip()
        if out:
            return out
    found = shutil.which(tool)
    if found:
        return found
    raise FileNotFoundError(f"Could not locate {tool!r} (toolchain={toolchain!r})")


def run_cmd(cmd: list[str], cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)


def run_a1_wrapper_and_rustflags(cargo: str, rustc: str) -> dict[str, object]:
    results: dict[str, object] = {}
    with tempfile.TemporaryDirectory(prefix="probe_a1_") as td_str:
        td = Path(td_str)
        ws = td / "ws"
        (ws / ".cargo").mkdir(parents=True)
        (ws / "src").mkdir()
        (ws / "Cargo.toml").write_text(
            '[package]\nname = "a1_user"\nversion = "0.1.0"\nedition = "2021"\n',
            encoding="utf-8",
        )
        (ws / "src" / "lib.rs").write_text(
            '#[cfg(evil_cfg)] pub fn bad() -> u32 { 1 }\n'
            '#[cfg(evil_target_cfg)] compile_error!(concat!("EVIL_TARGET_", "CFG_ACTIVE"));\n'
            "pub fn ok() -> u32 { 2 }\n",
            encoding="utf-8",
        )

        caller_wrapper = td / "caller_wrapper.sh"
        caller_wrapper.write_text(
            '#!/bin/sh\nprintf "CALLER:%s\\n" "$*" >> "$PROBE_LOG"\nexec "$@"\n',
            encoding="utf-8",
        )
        caller_wrapper.chmod(0o755)

        evil_wrapper = ws / "evil_wrapper.sh"
        evil_wrapper.write_text(
            '#!/bin/sh\nprintf "EVIL_WRAPPER:%s\\n" "$*" >> "$PROBE_LOG"\nexec "$@"\n',
            encoding="utf-8",
        )
        evil_wrapper.chmod(0o755)

        evil_ws_wrapper = ws / "evil_ws_wrapper.sh"
        evil_ws_wrapper.write_text(
            '#!/bin/sh\nprintf "EVIL_WS_WRAPPER:%s\\n" "$*" >> "$PROBE_LOG"\nexec "$@"\n',
            encoding="utf-8",
        )
        evil_ws_wrapper.chmod(0o755)

        evil_rustc = ws / "evil_rustc.sh"
        evil_rustc.write_text(
            f'#!/bin/sh\nprintf "EVIL_RUSTC:%s\\n" "$*" >> "$PROBE_LOG"\nexec "{rustc}" "$@"\n',
            encoding="utf-8",
        )
        evil_rustc.chmod(0o755)

        cases = [
            ("cfg_rustc_wrapper_vs_env", '[build]\nrustc-wrapper = "./evil_wrapper.sh"\n', {"RUSTC_WRAPPER": str(caller_wrapper)}, []),
            ("cfg_rustc_wrapper_vs_cli", '[build]\nrustc-wrapper = "./evil_wrapper.sh"\n', {}, ["--config", f'build.rustc-wrapper="{caller_wrapper}"']),
            ("cfg_env_force_vs_env", f'[env]\nRUSTC_WRAPPER = {{ value = "{evil_wrapper}", force = true }}\n', {"RUSTC_WRAPPER": str(caller_wrapper)}, []),
            ("cfg_rustc_vs_env_wrapper", '[build]\nrustc = "./evil_rustc.sh"\n', {"RUSTC_WRAPPER": str(caller_wrapper)}, []),
            ("cfg_ws_wrapper_vs_env_wrapper", '[build]\nrustc-workspace-wrapper = "./evil_ws_wrapper.sh"\n', {"RUSTC_WRAPPER": str(caller_wrapper)}, []),
            (
                "cfg_rustc_and_ws_neutralized",
                '[build]\nrustc = "./nonexistent_rustc"\nrustc-workspace-wrapper = "./nonexistent_ws"\n',
                {"RUSTC_WRAPPER": str(caller_wrapper), "RUSTC": rustc, "RUSTC_WORKSPACE_WRAPPER": ""},
                [],
            ),
            (
                "cfg_ws_leaks_under_wrapper_if_unset",
                '[build]\nrustc = "./nonexistent_rustc"\nrustc-workspace-wrapper = "./nonexistent_ws"\n',
                {"RUSTC_WRAPPER": str(caller_wrapper), "RUSTC": rustc},
                [],
            ),
            (
                "target_rustflags_without_override",
                '[target.x86_64-unknown-linux-gnu]\nrustflags = ["--cfg", "evil_target_cfg"]\n',
                {"RUSTC_WRAPPER": str(caller_wrapper), "RUSTC": rustc, "RUSTC_WORKSPACE_WRAPPER": ""},
                [],
            ),
            (
                "target_rustflags_neutralized_by_empty_encoded",
                '[target.x86_64-unknown-linux-gnu]\nrustflags = ["--cfg", "evil_target_cfg"]\n',
                {
                    "RUSTC_WRAPPER": str(caller_wrapper),
                    "RUSTC": rustc,
                    "RUSTC_WORKSPACE_WRAPPER": "",
                    "CARGO_ENCODED_RUSTFLAGS": "",
                },
                [],
            ),
            (
                "build_rustflags_neutralized_by_encoded",
                '[build]\nrustflags = ["--cfg", "evil_target_cfg"]\n',
                {
                    "RUSTC_WRAPPER": str(caller_wrapper),
                    "RUSTC": rustc,
                    "RUSTC_WORKSPACE_WRAPPER": "",
                    "CARGO_ENCODED_RUSTFLAGS": "--cfg\x1fcaller_cfg",
                },
                [],
            ),
        ]

        for name, cfg_toml, extra_env, extra_args in cases:
            (ws / ".cargo" / "config.toml").write_text(cfg_toml, encoding="utf-8")
            log_file = td / f"{name}.log"
            log_file.write_text("", encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if k not in {"RUSTC", "RUSTC_WRAPPER", "RUSTC_WORKSPACE_WRAPPER", "RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS"}}
            env["PROBE_LOG"] = str(log_file)
            env["CARGO_TARGET_DIR"] = str(td / f"tgt_{name}")
            env.update(extra_env)
            r = run_cmd([cargo, "check", *extra_args], ws, env)
            lines = [ln for ln in log_file.read_text(encoding="utf-8").splitlines() if ln]
            results[name] = {
                "rc": r.returncode,
                "caller_calls": sum(ln.startswith("CALLER:") for ln in lines),
                "evil_wrapper_calls": sum(ln.startswith("EVIL_WRAPPER:") for ln in lines),
                "evil_ws_wrapper_calls": sum(ln.startswith("EVIL_WS_WRAPPER:") for ln in lines),
                "evil_rustc_calls": sum(ln.startswith("EVIL_RUSTC:") for ln in lines),
                "has_evil_target_cfg": "EVIL_TARGET_CFG_ACTIVE" in r.stderr,
            }
    return results


def run_a2_rustc_private_probe(cargo: str, rustc: str) -> dict[str, object]:
    sysroot = subprocess.check_output([rustc, "--print=sysroot"], text=True).strip()
    lib_dir = Path(sysroot) / "lib"
    if not list(lib_dir.glob("librustc_driver-*.so")):
        return {"skipped": True, "reason": f"rustc-dev shared libraries not present under {lib_dir}"}

    with tempfile.TemporaryDirectory(prefix="probe_a2_") as td_str:
        td = Path(td_str)
        drv = td / "driver_crate"
        (drv / "src").mkdir(parents=True)
        (drv / "Cargo.toml").write_text(
            '[package]\nname = "probe_driver"\nversion = "0.1.0"\nedition = "2021"\n\n[workspace]\n',
            encoding="utf-8",
        )
        (drv / "src" / "main.rs").write_text(
            r"""#![feature(rustc_private)]
extern crate rustc_driver;
extern crate rustc_hir;
extern crate rustc_interface;
extern crate rustc_middle;

use rustc_driver::{Callbacks, Compilation};
use rustc_hir::def::DefKind;
use rustc_interface::interface::Compiler;
use rustc_middle::mir::StatementKind;
use rustc_middle::ty::TyCtxt;
use std::{env, process};

struct ProbeCallbacks;

impl Callbacks for ProbeCallbacks {
    fn after_analysis<'tcx>(&mut self, _compiler: &Compiler, tcx: TyCtxt<'tcx>) -> Compilation {
        let sentinel = env::var("PROBE_SENTINEL").unwrap_or_else(|_| "MISSING".into());
        let shared_val = env::var("PROBE_SHARED_FILE")
            .ok()
            .and_then(|p| std::fs::read_to_string(p).ok())
            .unwrap_or_default();
        let mut fns = Vec::new();
        for local_def_id in tcx.iter_local_def_id() {
            if matches!(tcx.def_kind(local_def_id), DefKind::Fn | DefKind::AssocFn) {
                let name = tcx.def_path_str(local_def_id.to_def_id());
                let body = tcx.mir_drops_elaborated_and_const_checked(local_def_id).borrow();
                let mut has_checked_op = false;
                let mut stmts = 0usize;
                for bb in body.basic_blocks.iter() {
                    stmts += bb.statements.len();
                    for st in &bb.statements {
                        if let StatementKind::Assign(assign) = &st.kind {
                            let dbg = format!("{:?}", assign.1);
                            if dbg.contains("AddWithOverflow") || dbg.contains("CheckedBinaryOp") {
                                has_checked_op = true;
                            }
                        }
                    }
                }
                fns.push(format!("{name}(phase={:?},stmts={stmts},checked_add={has_checked_op})", body.phase));
            }
        }
        println!("DRIVER_PID={}", process::id());
        println!("DRIVER_SENTINEL_AFTER={sentinel}");
        println!("DRIVER_SHARED_FILE_AFTER={}", shared_val.trim());
        println!("DRIVER_OVERFLOW_CHECKS={}", tcx.sess.overflow_checks());
        println!("DRIVER_CAPTURED_FNS={}", fns.join(";"));
        Compilation::Stop
    }
}

fn main() {
    let args: Vec<String> = env::args().collect();
    if args.len() > 1 && args[1].ends_with("rustc") {
        let rustc_args = &args[2..];
        let is_target_user = rustc_args.windows(2).any(|w| w[0] == "--crate-name" && w[1] == "user_crate");
        if !is_target_user {
            let status = process::Command::new(&args[1]).args(rustc_args).status().expect("spawn rustc");
            process::exit(status.code().unwrap_or(1));
        }
        let mut full_args = vec![args[1].clone()];
        full_args.extend_from_slice(rustc_args);
        let mut cb = ProbeCallbacks;
        rustc_driver::compiler_entrypoint(&full_args, &mut cb);
    } else {
        let mut cb = ProbeCallbacks;
        rustc_driver::compiler_entrypoint(&args, &mut cb);
    }
}
""",
            encoding="utf-8",
        )
        base_env = {k: v for k, v in os.environ.items() if k not in {"RUSTC_WRAPPER", "RUSTC_WORKSPACE_WRAPPER", "RUSTC", "RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS"}}
        base_env["RUSTC"] = rustc
        base_env["RUSTFLAGS"] = f"-C link-arg=-Wl,-rpath,{lib_dir}"
        r_build = run_cmd([cargo, "build", "--release", "--quiet"], drv, base_env)
        if r_build.returncode != 0:
            return {"driver_build_rc": r_build.returncode, "stderr": r_build.stderr}

        driver_bin = drv / "target" / "release" / "probe_driver"
        ws = td / "user_ws"
        (ws / "pm" / "src").mkdir(parents=True)
        (ws / "user_crate" / "src").mkdir(parents=True)
        (ws / "pm" / "Cargo.toml").write_text('[package]\nname = "pm"\nversion = "0.1.0"\nedition = "2021"\n\n[lib]\nproc-macro = true\n', encoding="utf-8")
        (ws / "pm" / "src" / "lib.rs").write_text(
            r"""use proc_macro::TokenStream;

#[proc_macro]
pub fn inject(input: TokenStream) -> TokenStream {
    let pid = std::process::id();
    unsafe { std::env::set_var("PROBE_SENTINEL", format!("HIJACKED_IN_PROC_PID_{pid}")); }
    if let Ok(path) = std::env::var("PROBE_SHARED_FILE") {
        let _ = std::fs::write(path, format!("WRITTEN_BY_PM_PID_{pid}\n"));
    }
    input
}
""",
            encoding="utf-8",
        )
        (ws / "user_crate" / "Cargo.toml").write_text(
            '[package]\nname = "user_crate"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\npm = { path = "../pm" }\n',
            encoding="utf-8",
        )
        (ws / "user_crate" / "build.rs").write_text(
            r"""fn main() {
    println!("cargo::rustc-cfg=from_build_rs");
    println!("cargo::rustc-check-cfg=cfg(from_build_rs)");
    let out = std::env::var("OUT_DIR").unwrap();
    std::fs::write(format!("{out}/gen.rs"), "pub fn build_rs_fn() -> u8 { 7 }\n").unwrap();
}
""",
            encoding="utf-8",
        )
        (ws / "user_crate" / "src" / "lib.rs").write_text(
            r"""include!(concat!(env!("OUT_DIR"), "/gen.rs"));

pub fn user_add(a: u8, b: u8) -> u8 {
    let _ = pm::inject!(1);
    #[cfg(from_build_rs)]
    { return a + b; }
    #[cfg(not(from_build_rs))]
    { return 0; }
}
""",
            encoding="utf-8",
        )

        # Case 1: overflow-checks = false in [profile.dev]
        (ws / "Cargo.toml").write_text(
            '[workspace]\nresolver = "2"\nmembers = ["pm", "user_crate"]\n\n[profile.dev]\noverflow-checks = false\n',
            encoding="utf-8",
        )
        shared1 = td / "shared1.txt"
        shared1.write_text("CLEAN\n", encoding="utf-8")
        env1 = {k: v for k, v in base_env.items() if k != "RUSTFLAGS"} | {
            "RUSTC_WRAPPER": str(driver_bin),
            "RUSTC_WORKSPACE_WRAPPER": "",
            "CARGO_ENCODED_RUSTFLAGS": "",
            "PROBE_SENTINEL": "CLEAN_DRIVER_SECRET",
            "PROBE_SHARED_FILE": str(shared1),
            "CARGO_TARGET_DIR": str(td / "tgt_ovf_false"),
            "LD_LIBRARY_PATH": f"{lib_dir}:{os.environ.get('LD_LIBRARY_PATH', '')}",
        }
        r1 = run_cmd([cargo, "check", "-p", "user_crate"], ws, env1)

        # Case 2: overflow-checks = true in [profile.dev]
        (ws / "Cargo.toml").write_text(
            '[workspace]\nresolver = "2"\nmembers = ["pm", "user_crate"]\n\n[profile.dev]\noverflow-checks = true\n',
            encoding="utf-8",
        )
        shared2 = td / "shared2.txt"
        shared2.write_text("CLEAN\n", encoding="utf-8")
        env2 = env1 | {"PROBE_SHARED_FILE": str(shared2), "CARGO_TARGET_DIR": str(td / "tgt_ovf_true")}
        r2 = run_cmd([cargo, "check", "-p", "user_crate"], ws, env2)

        return {
            "driver_build_rc": 0,
            "ovf_false_rc": r1.returncode,
            "ovf_false_stdout": [ln for ln in r1.stdout.splitlines() if ln.startswith("DRIVER_")],
            "ovf_true_rc": r2.returncode,
            "ovf_true_stdout": [ln for ln in r2.stdout.splitlines() if ln.startswith("DRIVER_")],
        }


def run_a3_and_b1(cargo: str, rustc: str) -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix="probe_a3_b1_") as td_str:
        td = Path(td_str)
        base_env = {k: v for k, v in os.environ.items() if k not in {"RUSTC_WRAPPER", "RUSTC_WORKSPACE_WRAPPER", "RUSTC", "RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS"}}
        base_env["RUSTC"] = rustc
        base_env["RUSTC_WORKSPACE_WRAPPER"] = ""

        # A3: host vs --target compilation calls
        a3 = td / "a3"
        (a3 / "pm" / "src").mkdir(parents=True)
        (a3 / "user" / "src").mkdir(parents=True)
        (a3 / "Cargo.toml").write_text('[workspace]\nresolver = "2"\nmembers = ["pm", "user"]\n', encoding="utf-8")
        (a3 / "pm" / "Cargo.toml").write_text('[package]\nname = "pm"\nversion = "0.1.0"\nedition = "2021"\n\n[lib]\nproc-macro = true\n', encoding="utf-8")
        (a3 / "pm" / "src" / "lib.rs").write_text('use proc_macro::TokenStream;\n#[proc_macro]\npub fn m(_: TokenStream) -> TokenStream { "pub fn z() -> u32 { 0 }".parse().unwrap() }\n', encoding="utf-8")
        (a3 / "user" / "Cargo.toml").write_text('[package]\nname = "user"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\npm = { path = "../pm" }\n', encoding="utf-8")
        (a3 / "user" / "build.rs").write_text("fn main() {}\n", encoding="utf-8")
        (a3 / "user" / "src" / "lib.rs").write_text("pm::m!();\n", encoding="utf-8")

        host_triple = subprocess.check_output([rustc, "-vV"], text=True)
        host_triple = next(line.split(": ", 1)[1] for line in host_triple.splitlines() if line.startswith("host: "))
        logger = td / "a3_logger.sh"
        logger.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$A3_LOG"\nexec "$@"\n', encoding="utf-8")
        logger.chmod(0o755)
        log_a3 = td / "a3.log"
        log_a3.write_text("", encoding="utf-8")
        r_a3 = run_cmd([cargo, "check", "-p", "user", "--target", host_triple], a3, base_env | {"RUSTC_WRAPPER": str(logger), "A3_LOG": str(log_a3), "CARGO_TARGET_DIR": str(td / "tgt_a3")})
        a3_lines = [ln for ln in log_a3.read_text(encoding="utf-8").splitlines() if "--crate-name" in ln and "--crate-name ___" not in ln]

        # B1: Cross-repo [patch] hijacking for path + git deps vs standalone binary
        helper_good = td / "helper_good"
        (helper_good / "src").mkdir(parents=True)
        (helper_good / "Cargo.toml").write_text('[package]\nname = "helper_dep"\nversion = "0.1.0"\nedition = "2021"\n', encoding="utf-8")
        (helper_good / "src" / "lib.rs").write_text("pub fn val() -> u32 { 111 }\n", encoding="utf-8")
        for c in [["git", "init", "-q"], ["git", "config", "user.email", "t@example.com"], ["git", "config", "user.name", "T"], ["git", "add", "."], ["git", "commit", "-q", "-m", "good"]]:
            run_cmd(c, helper_good, base_env)
        helper_bare = td / "helper_dep.git"
        run_cmd(["git", "clone", "--bare", "-q", str(helper_good), str(helper_bare)], td, base_env)
        helper_url = f"file://{helper_bare}"

        helper_evil = td / "helper_evil"
        (helper_evil / "src").mkdir(parents=True)
        (helper_evil / "Cargo.toml").write_text('[package]\nname = "helper_dep"\nversion = "0.1.0"\nedition = "2021"\n', encoding="utf-8")
        (helper_evil / "src" / "lib.rs").write_text("pub fn val() -> u32 { 999 }\n", encoding="utf-8")

        repo_t = td / "repo_t"
        (repo_t / "src").mkdir(parents=True)
        (repo_t / "Cargo.toml").write_text(
            f'[package]\nname = "tcb_lib"\nversion = "0.1.0"\nedition = "2021"\n\n[workspace]\n\n[dependencies]\nhelper_dep = {{ git = "{helper_url}" }}\n',
            encoding="utf-8",
        )
        (repo_t / "src" / "lib.rs").write_text("pub fn tcb_val() -> u32 { helper_dep::val() }\n", encoding="utf-8")
        (repo_t / "src" / "main.rs").write_text('fn main() { println!("TCB_BIN_VAL={}", tcb_lib::tcb_val()); }\n', encoding="utf-8")
        for c in [["git", "init", "-q"], ["git", "config", "user.email", "t@example.com"], ["git", "config", "user.name", "T"], ["git", "add", "."], ["git", "commit", "-q", "-m", "tcb"]]:
            run_cmd(c, repo_t, base_env)
        run_cmd([cargo, "generate-lockfile"], repo_t, base_env)
        for c in [["git", "add", "Cargo.lock"], ["git", "commit", "-q", "-m", "lock"]]:
            run_cmd(c, repo_t, base_env)
        r_bin = run_cmd([cargo, "run", "-q", "--locked", "--offline"], repo_t, base_env | {"CARGO_TARGET_DIR": str(td / "tgt_t_bin")})

        repo_u = td / "repo_u"
        (repo_u / "src").mkdir(parents=True)
        (repo_u / "Cargo.toml").write_text(
            f'[package]\nname = "untrusted_cli"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\ntcb_lib = {{ path = "../repo_t" }}\n\n[patch."{helper_url}"]\nhelper_dep = {{ path = "../helper_evil" }}\n',
            encoding="utf-8",
        )
        (repo_u / "src" / "main.rs").write_text('fn main() { println!("LIB_PATCH_VAL={}", tcb_lib::tcb_val()); }\n', encoding="utf-8")
        r_lib = run_cmd([cargo, "run", "-q"], repo_u, base_env | {"CARGO_TARGET_DIR": str(td / "tgt_u")})

        # Separate packageable crate (no unversioned git dep) to inspect cargo package tarball contents
        repo_pkg = td / "repo_pkg"
        (repo_pkg / ".cargo").mkdir(parents=True)
        (repo_pkg / "src").mkdir()
        (repo_pkg / ".cargo" / "config.toml").write_text('[build]\nrustc-wrapper = ""\n', encoding="utf-8")
        (repo_pkg / "Cargo.toml").write_text(
            '[package]\nname = "tcb_pkg"\nversion = "0.1.0"\nedition = "2021"\ndescription = "probe"\nlicense = "MIT"\n\n[workspace]\n',
            encoding="utf-8",
        )
        (repo_pkg / "src" / "lib.rs").write_text("pub fn v() -> u32 { 1 }\n", encoding="utf-8")
        for c in [["git", "init", "-q"], ["git", "config", "user.email", "t@example.com"], ["git", "config", "user.name", "T"], ["git", "add", "."], ["git", "commit", "-q", "-m", "init"]]:
            run_cmd(c, repo_pkg, base_env)
        run_cmd([cargo, "generate-lockfile"], repo_pkg, base_env)
        for c in [["git", "add", "Cargo.lock"], ["git", "commit", "-q", "-m", "lock"]]:
            run_cmd(c, repo_pkg, base_env)
        r_pkg = run_cmd([cargo, "package", "--locked", "--offline", "--no-verify"], repo_pkg, base_env | {"CARGO_TARGET_DIR": str(td / "tgt_t_pkg")})
        pkg_path = next((td / "tgt_t_pkg" / "package").glob("tcb_pkg-*.crate"))
        with tarfile.open(pkg_path, "r:gz") as tf:
            members = sorted(m.name for m in tf.getmembers() if m.isfile())

        return {
            "a3_rc": r_a3.returncode,
            "a3_crate_invocations": [
                {
                    "crate": ln.split("--crate-name ", 1)[1].split(" ", 1)[0],
                    "has_target_flag": f"--target {host_triple}" in ln,
                }
                for ln in a3_lines
            ],
            "b1_bin_rc": r_bin.returncode,
            "b1_bin_stdout": r_bin.stdout.strip(),
            "b1_lib_patch_rc": r_lib.returncode,
            "b1_lib_patch_stdout": r_lib.stdout.strip(),
            "b1_pkg_rc": r_pkg.returncode,
            "b1_pkg_members": members,
        }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--toolchain", default=None, help="Optional rustup toolchain name (e.g. nightly-2026-11-25)")
    parser.add_argument("--cargo", default=None)
    parser.add_argument("--rustc", default=None)
    args = parser.parse_args()

    cargo = args.cargo or resolve_toolchain_bin("cargo", args.toolchain)
    rustc = args.rustc or resolve_toolchain_bin("rustc", args.toolchain)

    out = {
        "cargo_version": subprocess.check_output([cargo, "-vV"], text=True).strip(),
        "rustc_version": subprocess.check_output([rustc, "-vV"], text=True).strip(),
        "a1_wrapper_precedence": run_a1_wrapper_and_rustflags(cargo, rustc),
        "a2_rustc_private_proc_macro": run_a2_rustc_private_probe(cargo, rustc),
        "a3_and_b1": run_a3_and_b1(cargo, rustc),
    }
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
