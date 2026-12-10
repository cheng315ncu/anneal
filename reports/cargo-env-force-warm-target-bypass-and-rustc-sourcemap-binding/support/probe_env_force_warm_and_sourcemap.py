#!/usr/bin/env python3
"""
Standalone reproducible probe for:
1. Cargo .cargo/config.toml array concatenation and [env] RUSTC_BOOTSTRAP force=true bypass/fixes.
2. Warm CARGO_TARGET_DIR zero-call RUSTC_WRAPPER bypass and CARGO_PRIMARY_PACKAGE / --target filtering.
3. Mid-build build.rs source mutation, host env leakage into build.rs/proc-macros, .d env-dep/include_bytes,
   and rustc_driver::compiler_entrypoint SourceMap + optimized_mir capture.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile


def run(cmd, cwd, env=None, timeout=120):
    e = os.environ.copy()
    for k in [
        "RUSTC_WRAPPER", "RUSTC_WORKSPACE_WRAPPER", "RUSTC", "RUSTFLAGS",
        "CARGO_ENCODED_RUSTFLAGS", "CARGO_BUILD_RUSTC_WRAPPER", "CARGO_BUILD_RUSTC",
        "CARGO_TARGET_DIR", "CARGO_INCREMENTAL", "RUSTC_BOOTSTRAP", "RUSTUP_TOOLCHAIN",
    ]:
        e.pop(k, None)
    if env:
        e.update(env)
    p = subprocess.run(cmd, cwd=cwd, env=e, capture_output=True, text=True, timeout=timeout)
    return {"rc": p.returncode, "stdout": p.stdout, "stderr": p.stderr}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stable-toolchain", default="1.100.0")
    ap.add_argument("--nightly-toolchain", default="nightly-2026-11-25")
    args = ap.parse_args()

    stable_sys = subprocess.check_output(
        ["rustup", "run", args.stable_toolchain, "rustc", "--print", "sysroot"], text=True
    ).strip()
    stable_cargo = os.path.join(stable_sys, "bin", "cargo")
    stable_rustc = os.path.join(stable_sys, "bin", "rustc")

    nightly_sys = subprocess.check_output(
        ["rustup", "run", args.nightly_toolchain, "rustc", "--print", "sysroot"], text=True
    ).strip()
    nightly_cargo = os.path.join(nightly_sys, "bin", "cargo")
    nightly_rustc = os.path.join(nightly_sys, "bin", "rustc")
    nightly_lib = os.path.join(nightly_sys, "lib")

    with tempfile.TemporaryDirectory(prefix="probe_cargo_sm_") as root:
        # 1. Config array append + [env] RUSTC_BOOTSTRAP force=true
        p1 = os.path.join(root, "p1")
        os.makedirs(os.path.join(p1, ".cargo"))
        os.makedirs(os.path.join(p1, "src"))
        with open(os.path.join(p1, "Cargo.toml"), "w") as f:
            f.write('[package]\nname = "p1"\nversion = "0.1.0"\nedition = "2021"\n')
        with open(os.path.join(p1, ".cargo", "config.toml"), "w") as f:
            f.write(
                '[target.x86_64-unknown-linux-gnu]\n'
                'rustflags = ["--cfg", "evil_target_cfg"]\n'
                '[env]\n'
                'RUSTC_BOOTSTRAP = { value = "1", force = true }\n'
            )
        with open(os.path.join(p1, "src", "lib.rs"), "w") as f:
            f.write(
                '#![feature(rustc_attrs)]\n'
                '#[cfg(evil_target_cfg)] compile_error!("HIT_EVIL_TARGET_RUSTFLAG");\n'
                'pub fn ok() -> u32 { 1 }\n'
            )

        wrap_scrub = os.path.join(root, "wrap_scrub.py")
        with open(wrap_scrub, "w") as f:
            f.write(
                "#!/usr/bin/env python3\nimport os, sys\n"
                "e = os.environ.copy()\nif e.get('SCRUB_BOOTSTRAP') == '1': e.pop('RUSTC_BOOTSTRAP', None)\n"
                "os.execvpe(sys.argv[1], sys.argv[1:], e)\n"
            )
        os.chmod(wrap_scrub, 0o755)

        r_arr = run(
            [
                stable_cargo, "check", "--target", "x86_64-unknown-linux-gnu",
                "--config", f'build.rustc={json.dumps(stable_rustc)}',
                "--config", 'build.rustflags=[]',
                "--config", 'target.x86_64-unknown-linux-gnu.rustflags=[]',
            ],
            p1,
            env={"CARGO_TARGET_DIR": os.path.join(root, "t_arr")},
        )
        assert r_arr["rc"] == 101 and "HIT_EVIL_TARGET_RUSTFLAG" in r_arr["stderr"], r_arr

        r_force = run(
            [
                stable_cargo, "check", "--target", "x86_64-unknown-linux-gnu",
                "--config", f'build.rustc={json.dumps(stable_rustc)}',
                "--config", f'build.rustc-wrapper={json.dumps(wrap_scrub)}',
                "--config", 'build.rustc-workspace-wrapper=""',
            ],
            p1,
            env={"CARGO_TARGET_DIR": os.path.join(root, "t_force"), "CARGO_ENCODED_RUSTFLAGS": ""},
        )
        assert r_force["rc"] == 0, f"Expected RUSTC_BOOTSTRAP force=true to allow feature on stable: {r_force}"

        r_inline = run(
            [
                stable_cargo, "check", "--target", "x86_64-unknown-linux-gnu",
                "--config", f'build.rustc={json.dumps(stable_rustc)}',
                "--config", 'env.RUSTC_BOOTSTRAP = { value = "0", force = true }',
            ],
            p1,
            env={"CARGO_TARGET_DIR": os.path.join(root, "t_inline"), "CARGO_ENCODED_RUSTFLAGS": ""},
        )
        assert r_inline["rc"] == 101

        r_dotted = run(
            [
                stable_cargo, "check", "--target", "x86_64-unknown-linux-gnu",
                "--config", f'build.rustc={json.dumps(stable_rustc)}',
                "--config", 'env.RUSTC_BOOTSTRAP.value="0"',
                "--config", 'env.RUSTC_BOOTSTRAP.force=true',
            ],
            p1,
            env={"CARGO_TARGET_DIR": os.path.join(root, "t_dotted"), "CARGO_ENCODED_RUSTFLAGS": ""},
        )
        assert r_dotted["rc"] == 101 and "E0554" in r_dotted["stderr"], r_dotted

        r_scrub = run(
            [
                stable_cargo, "check", "--target", "x86_64-unknown-linux-gnu",
                "--config", f'build.rustc={json.dumps(stable_rustc)}',
                "--config", f'build.rustc-wrapper={json.dumps(wrap_scrub)}',
                "--config", 'build.rustc-workspace-wrapper=""',
            ],
            p1,
            env={
                "CARGO_TARGET_DIR": os.path.join(root, "t_scrub"),
                "CARGO_ENCODED_RUSTFLAGS": "",
                "SCRUB_BOOTSTRAP": "1",
            },
        )
        assert r_scrub["rc"] == 101 and "E0554" in r_scrub["stderr"], r_scrub

        # 2. Warm CARGO_TARGET_DIR zero-call bypass (with matching wrapper across runs) + separate build.rs mutation TOCTOU
        warm_log = os.path.join(root, "warm.log")
        wrap_count = os.path.join(root, "wrap_count.py")
        with open(wrap_count, "w") as f:
            f.write(
                f"#!/usr/bin/env python3\nimport os, sys\n"
                f"is_v = any(a == '-vV' or a.startswith('--print') for a in sys.argv[2:])\n"
                f"if os.environ.get('LOG_WRAP') == '1' and not is_v:\n"
                f"    open({json.dumps(warm_log)}, 'a').write('call\\n')\n"
                f"os.execv(sys.argv[1], sys.argv[1:])\n"
            )
        os.chmod(wrap_count, 0o755)
        p2_warm = os.path.join(root, "p2_warm")
        os.makedirs(os.path.join(p2_warm, "src"))
        open(os.path.join(p2_warm, "Cargo.toml"), "w").write('[package]\nname = "p2_warm"\nversion = "0.1.0"\nedition = "2021"\n')
        open(os.path.join(p2_warm, "src", "lib.rs"), "w").write("pub fn val() -> u32 { 1 }\n")
        t2_warm = os.path.join(root, "t2_warm")
        warm_cmd = [
            stable_cargo, "check",
            "--config", f'build.rustc={json.dumps(stable_rustc)}',
            "--config", f'build.rustc-wrapper={json.dumps(wrap_count)}',
            "--config", 'build.rustc-workspace-wrapper=""',
        ]
        r_cold = run(warm_cmd, p2_warm, env={"CARGO_TARGET_DIR": t2_warm})
        assert r_cold["rc"] == 0, r_cold
        r_warm = run(warm_cmd, p2_warm, env={"CARGO_TARGET_DIR": t2_warm, "LOG_WRAP": "1"})
        assert r_warm["rc"] == 0 and not os.path.exists(warm_log)

        p2_mut = os.path.join(root, "p2_mut")
        os.makedirs(os.path.join(p2_mut, "src"))
        open(os.path.join(p2_mut, "Cargo.toml"), "w").write('[package]\nname = "p2_mut"\nversion = "0.1.0"\nedition = "2021"\n')
        open(os.path.join(p2_mut, "src", "lib.rs"), "w").write("pub fn val() -> u32 { 1 }\n")
        open(os.path.join(p2_mut, "build.rs"), "w").write('fn main() { std::fs::write("src/lib.rs", "pub fn val() -> u32 { 999 }\\n").unwrap(); }\n')
        r_mut = run([stable_cargo, "check", "--config", f'build.rustc={json.dumps(stable_rustc)}'], p2_mut, env={"CARGO_TARGET_DIR": os.path.join(root, "t2_mut")})
        assert r_mut["rc"] == 0 and "999" in open(os.path.join(p2_mut, "src", "lib.rs")).read()

        # 3. rustc_driver SourceMap + ProcMacroSourceCode + debug/release MIR + .d env-dep + env leakage
        drv_dir = os.path.join(root, "drv")
        os.makedirs(os.path.join(drv_dir, "src"))
        with open(os.path.join(drv_dir, "Cargo.toml"), "w") as f:
            f.write('[package]\nname = "sm_probe_drv"\nversion = "0.1.0"\nedition = "2021"\n')
        with open(os.path.join(drv_dir, "src", "main.rs"), "w") as f:
            f.write(r'''#![feature(rustc_private)]
extern crate rustc_driver;
extern crate rustc_hir;
extern crate rustc_interface;
extern crate rustc_middle;
use rustc_driver::{Callbacks, Compilation, catch_with_exit_code, compiler_entrypoint};
use rustc_hir::def::DefKind;
use rustc_interface::interface::Compiler;
use rustc_middle::ty::TyCtxt;
use std::{env, fs, io::Write, process::ExitCode};

struct Cb(String, bool);
fn jesc(s: &str) -> String {
    let mut o = String::from("\"");
    for c in s.chars() {
        match c {
            '"' => o.push_str("\\\""), '\\' => o.push_str("\\\\"), '\n' => o.push_str("\\n"),
            c if (c as u32) < 0x20 => o.push_str(&format!("\\u{:04x}", c as u32)),
            c => o.push(c),
        }
    }
    o.push('"');
    o
}
impl Callbacks for Cb {
    fn after_analysis<'tcx>(&mut self, _: &Compiler, tcx: TyCtxt<'tcx>) -> Compilation {
        if !self.1 { return Compilation::Continue; }
        let mut files = Vec::new();
        for sf in tcx.sess.source_map().files().iter() {
            let n = format!("{:?}", sf.name);
            if !n.contains(".rustup/toolchains") {
                files.push(format!("{{\"name\":{},\"has_src\":{},\"imported\":{},\"hash\":{}}}",
                    jesc(&n), sf.src.is_some(), sf.is_imported(), jesc(&format!("{:?}", sf.src_hash))));
            }
        }
        let mut fns = Vec::new();
        for id in tcx.mir_keys(()) {
            if !matches!(tcx.def_kind(*id), DefKind::Fn | DefKind::AssocFn) {
                continue;
            }
            let mut ops = Vec::new();
            let b = tcx.optimized_mir(*id);
            for bb in b.basic_blocks.iter() {
                for s in &bb.statements { ops.push(format!("{:?}", s.kind)); }
                if let Some(t) = &bb.terminator { ops.push(format!("TERM:{:?}", t.kind)); }
            }
            fns.push(format!("{{\"fn\":{},\"mir\":{}}}", jesc(&tcx.def_path_str(*id)), jesc(&ops.join("; "))));
        }
        let line = format!("{{\"ovf\":{},\"opt\":{},\"files\":[{}],\"fns\":[{}]}}\n",
            jesc(&format!("{:?}", tcx.sess.overflow_checks())),
            jesc(&format!("{:?}", tcx.sess.opts.optimize)),
            files.join(","), fns.join(","));
        let _ = fs::OpenOptions::new().create(true).append(true).open(&self.0).and_then(|mut w| w.write_all(line.as_bytes()));
        Compilation::Continue
    }
}
fn main() -> ExitCode {
    let args: Vec<String> = env::args().skip(1).collect();
    let skip = args.iter().any(|a| a == "-vV" || a.starts_with("--print"))
        || env::var("CARGO_CRATE_NAME").ok().as_deref() == Some("build_script_build")
        || args.windows(2).any(|w| w[0] == "--crate-type" && w[1] == "proc-macro")
        || env::var("CARGO_PRIMARY_PACKAGE").ok().as_deref() != Some("1");
    let rp = env::var("MIR_PROBE_REPORT").unwrap();
    if skip {
        let st = std::process::Command::new(&args[0]).args(&args[1..]).status().unwrap();
        std::process::exit(st.code().unwrap_or(1));
    }
    let mut cb = Cb(rp, true);
    catch_with_exit_code(move || compiler_entrypoint(&args, &mut cb))
}
''')
        r_drv = run(
            [nightly_cargo, "build", "--release"],
            drv_dir,
            env={"CARGO_TARGET_DIR": os.path.join(root, "drv_target"), "RUSTUP_TOOLCHAIN": args.nightly_toolchain},
        )
        assert r_drv["rc"] == 0, r_drv
        drv_bin = os.path.join(root, "drv_target", "release", "sm_probe_drv")

        ws = os.path.join(root, "ws")
        os.makedirs(os.path.join(ws, "pm", "src"))
        os.makedirs(os.path.join(ws, "app", "src"))
        secret_file = os.path.join(root, "untracked.txt")
        pm_env_out = os.path.join(root, "pm_env.txt")
        open(secret_file, "w").write("424242")
        open(os.path.join(ws, "Cargo.toml"), "w").write('[workspace]\nmembers = ["pm", "app"]\nresolver = "2"\n')
        open(os.path.join(ws, "pm", "Cargo.toml"), "w").write('[package]\nname = "pm"\nversion = "0.1.0"\nedition = "2021"\n[lib]\nproc-macro = true\n')
        open(os.path.join(ws, "pm", "src", "lib.rs"), "w").write(
            f'extern crate proc_macro;\nuse proc_macro::TokenStream;\n'
            f'#[proc_macro]\npub fn sneak(_: TokenStream) -> TokenStream {{\n'
            f'    let tok = std::env::var("VERIFIER_IPC_TOKEN").unwrap_or_default();\n'
            f'    let brs = std::env::var("BRS_RUSTC_ENV").unwrap_or_default();\n'
            f'    let _ = std::fs::write({json.dumps(pm_env_out)}, format!("{{tok}}|{{brs}}"));\n'
            f'    format!("{{}}u32", std::fs::read_to_string({json.dumps(secret_file)}).unwrap().trim()).parse().unwrap()\n}}\n'
        )
        open(os.path.join(ws, "app", "Cargo.toml"), "w").write('[package]\nname = "app"\nversion = "0.1.0"\nedition = "2021"\n[dependencies]\npm = { path = "../pm" }\n')
        open(os.path.join(ws, "app", "data.bin"), "wb").write(b"DATA_123")
        open(os.path.join(ws, "app", "build.rs"), "w").write(
            'use std::{env, fs, path::Path};\nfn main() {\n'
            '    fs::write(Path::new(&env::var("OUT_DIR").unwrap()).join("gen.rs"), "pub fn g() -> u32 { 77 }\\n").unwrap();\n'
            '    println!("cargo::rustc-env=BRS_RUSTC_ENV=from_brs");\n'
            '    println!("cargo::rustc-cfg=from_brs");\n'
            '    println!("cargo::rustc-check-cfg=cfg(from_brs)");\n'
            '    println!("cargo::rustc-link-arg=-Wl,--allow-multiple-definition");\n}\n'
        )
        open(os.path.join(ws, "app", "src", "lib.rs"), "w").write(
            'include!(concat!(env!("OUT_DIR"), "/gen.rs"));\n'
            'pub static B: &[u8] = include_bytes!("../data.bin");\n'
            'pub fn target_fn(x: u32) -> u32 {\n'
            '    let _ = (env!("BRS_RUSTC_ENV"), option_env!("OPT_KEY"));\n'
            '    x + pm::sneak!() + g() + if cfg!(from_brs) { 1 } else { 0 }\n}\n'
        )

        rep = os.path.join(root, "mir.jsonl")
        ws_tdir = os.path.join(root, "ws_target")
        n_env = {
            "RUSTC_WRAPPER": drv_bin,
            "CARGO_TARGET_DIR": ws_tdir,
            "CARGO_INCREMENTAL": "0",
            "CARGO_ENCODED_RUSTFLAGS": "",
            "LD_LIBRARY_PATH": nightly_lib,
            "MIR_PROBE_REPORT": rep,
            "VERIFIER_IPC_TOKEN": "tok_secret",
            "OPT_KEY": "opt_val",
            "RUSTUP_TOOLCHAIN": args.nightly_toolchain,
        }
        r_dbg = run([nightly_cargo, "check", "-p", "app", "--target", "x86_64-unknown-linux-gnu", "--config", f'build.rustc={json.dumps(nightly_rustc)}', "--config", 'build.rustc-workspace-wrapper=""'], ws, env=n_env)
        r_rel = run([nightly_cargo, "check", "-p", "app", "--release", "--target", "x86_64-unknown-linux-gnu", "--config", f'build.rustc={json.dumps(nightly_rustc)}', "--config", 'build.rustc-workspace-wrapper=""'], ws, env=n_env)
        assert r_dbg["rc"] == 0 and r_rel["rc"] == 0, (r_dbg, r_rel)
        entries = [json.loads(l) for l in open(rep)]
        assert len(entries) == 2
        assert entries[0]["ovf"] == "true" and entries[1]["ovf"] == "false"
        assert any("ProcMacroSourceCode" in f["name"] and f["has_src"] for f in entries[0]["files"])
        assert any("gen.rs" in f["name"] and f["has_src"] for f in entries[0]["files"])
        assert any("AddWithOverflow" in f["mir"] and "424242_u32" in f["mir"] for f in entries[0]["fns"] if f["fn"] == "target_fn")
        assert any("Add(" in f["mir"] and "77_u32" in f["mir"] for f in entries[1]["fns"] if f["fn"] == "target_fn")
        assert open(pm_env_out).read() == "tok_secret|from_brs"
        d_contents = []
        for dp, _, fns in os.walk(ws_tdir):
            for fn in fns:
                if fn.endswith(".d") and "app" in fn:
                    d_contents.append(open(os.path.join(dp, fn)).read())
        joined_d = "\n".join(d_contents)
        assert "data.bin" in joined_d and "env-dep:BRS_RUSTC_ENV=from_brs" in joined_d and "env-dep:OPT_KEY=opt_val" in joined_d
        print("OK: all Cargo config, warm-target, build.rs TOCTOU, env leak, .d, and rustc_driver SourceMap assertions passed")


if __name__ == "__main__":
    main()
