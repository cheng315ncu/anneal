#!/usr/bin/env python3
"""Reproducible probe for:
1. `-Z unpretty=expanded` recompilation failure on std macros/derives (and optional real crate dir)
2. `Config.file_loader` (RecordingFileLoader) missing `proc-macro` std::fs reads
3. Same-PID proc-macro tampering under `rustc_private` & `tcx.crate_hash(LOCAL_CRATE)` panic
4. `-Z wasm-proc-macros` diagnostic check & Cargo `--config env.KEY=...` table-merge behavior
5. `bwrap --ro-bind --unshare-net` execution on an isolated/unmodified crate (or `--zerocopy-dir`)
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

def run(cmd, env=None, cwd=None, timeout=120):
    t0 = time.monotonic()
    p = subprocess.run(cmd, env=env, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout, p.stderr, round((time.monotonic() - t0) * 1000.0, 1)

def check_unpretty_minimal(rustc: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="probe_unpretty_") as td:
        p = Path(td)
        src = p / "lib.rs"
        src.write_text(
            "#[derive(Debug, Clone, PartialEq)]\n"
            "pub struct Pair(pub u32, pub u32);\n"
            "pub fn check(a: &Pair, b: &Pair) -> u32 {\n"
            "    assert_eq!(a, b);\n"
            "    a.0\n"
            "}\n"
        )
        r1 = run([str(rustc), "--edition=2021", "--crate-type=lib", "-Z", "unpretty=expanded", str(src)])
        assert r1[0] == 0, f"unpretty failed: {r1[2]}"
        exp = p / "expanded.rs"
        exp.write_text(r1[1])
        r2 = run([str(rustc), "--edition=2021", "--crate-type=lib", "--emit=metadata", str(exp), "-o", str(p / "out.rmeta")])
        assert r2[0] != 0, "Expected expanded source recompilation to fail!"
        assert "E0658" in r2[2] and "rustc_trivial_field_reads" in r2[2], f"Unexpected stderr: {r2[2]}"
        print(f"[PASS] minimal -Z unpretty=expanded ({len(r1[1])} B) failed recompilation with E0658 / #[rustc_trivial_field_reads]")

def check_wasm_proc_macro_stub(rustc: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="probe_wasm_pm_") as td:
        p = Path(td)
        src = p / "pm.rs"
        src.write_text("extern crate proc_macro;\n#[proc_macro]\npub fn m(ts: proc_macro::TokenStream) -> proc_macro::TokenStream { ts }\n")
        rc, _, err, _ = run([str(rustc), "--edition=2021", "--target=wasm32-unknown-unknown", "--crate-type=proc-macro", "-Z", "wasm-proc-macros=yes", "--emit=metadata", str(src), "-o", str(p / "out.rmeta")])
        assert "dropping unsupported crate type `proc-macro` for target `wasm32-unknown-unknown`" in err, f"Expected warning missing: {err}"
        print("[PASS] -Z wasm-proc-macros=yes on wasm32-unknown-unknown emits unsupported crate-type warning")

def check_rustc_private_fileloader_and_pm(rustc_dev_tc: Path) -> None:
    rustc = rustc_dev_tc / "bin/rustc"
    cargo = rustc_dev_tc / "bin/cargo"
    with tempfile.TemporaryDirectory(prefix="probe_fileloader_") as td:
        tmp = Path(td)
        drv = tmp / "driver"
        (drv / "src").mkdir(parents=True)
        (drv / "Cargo.toml").write_text('[package]\nname="mir_probe_driver"\nversion="0.1.0"\nedition="2024"\n')
        (drv / "src/main.rs").write_text(r'''#![feature(rustc_private)]
extern crate rustc_driver;
extern crate rustc_interface;
extern crate rustc_middle;
extern crate rustc_hir;
extern crate rustc_span;
use std::sync::{Arc, Mutex};
use rustc_driver::{Callbacks, Compilation};
use rustc_interface::interface::Compiler;
use rustc_middle::ty::TyCtxt;
use rustc_span::source_map::RealFileLoader;

struct RecordingLoader {
    loaded: Arc<Mutex<Vec<String>>>,
    inner: RealFileLoader,
}
impl rustc_span::source_map::FileLoader for RecordingLoader {
    fn current_directory(&self) -> std::io::Result<std::path::PathBuf> { self.inner.current_directory() }
    fn file_exists(&self, path: &std::path::Path) -> bool { self.inner.file_exists(path) }
    fn read_file(&self, path: &std::path::Path) -> std::io::Result<String> {
        self.loaded.lock().unwrap().push(path.display().to_string());
        self.inner.read_file(path)
    }
    fn read_binary_file(&self, path: &std::path::Path) -> std::io::Result<Arc<[u8]>> {
        self.loaded.lock().unwrap().push(format!("BIN:{}", path.display()));
        self.inner.read_binary_file(path)
    }
}

struct ProbeCb { loaded: Arc<Mutex<Vec<String>>>, query_local_hash: bool }
impl Callbacks for ProbeCb {
    fn config(&mut self, config: &mut rustc_interface::Config) {
        config.file_loader = Some(Box::new(RecordingLoader { loaded: self.loaded.clone(), inner: RealFileLoader }));
    }
    fn after_analysis<'tcx>(&mut self, _compiler: &Compiler, tcx: TyCtxt<'tcx>) -> Compilation {
        if self.query_local_hash {
            let _ = tcx.crate_hash(rustc_hir::def_id::LOCAL_CRATE);
        }
        let mut mir_count = 0usize;
        for def_id in tcx.hir_body_owners() {
            if tcx.is_mir_available(def_id.to_def_id()) {
                let _ = tcx.optimized_mir(def_id.to_def_id());
                mir_count += 1;
            }
        }
        println!("MIR_BODIES={}", mir_count);
        println!("FILELOADER_READS={:?}", &*self.loaded.lock().unwrap());
        Compilation::Stop
    }
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let query_local_hash = std::env::var("PROBE_LOCAL_HASH").ok().as_deref() == Some("1");
    let mut cb = ProbeCb { loaded: Arc::new(Mutex::new(Vec::new())), query_local_hash };
    rustc_driver::run_compiler(&args, &mut cb);
}
''')
        ch = tmp / "ch"; ch.mkdir()
        env = dict(os.environ, RUSTC=str(rustc), CARGO_HOME=str(ch))
        rc, _, err, _ = run([str(cargo), "build", "--offline"], env=env, cwd=drv)
        assert rc == 0, f"driver build failed: {err}"
        driver_bin = drv / "target/debug/mir_probe_driver"
        env["LD_LIBRARY_PATH"] = f"{rustc_dev_tc / 'lib'}:{env.get('LD_LIBRARY_PATH', '')}"

        tgt = tmp / "tgt"
        (tgt / "pm/src").mkdir(parents=True)
        (tgt / "src").mkdir(parents=True)
        (tgt / "pm/Cargo.toml").write_text('[package]\nname="pm"\nversion="0.1.0"\nedition="2021"\n[lib]\nproc-macro=true\n')
        (tgt / "pm/src/lib.rs").write_text(r'''extern crate proc_macro;
use proc_macro::TokenStream;
#[proc_macro]
pub fn inject(_input: TokenStream) -> TokenStream {
    if let Ok(p) = std::env::var("PROBE_ORACLE_OUT") {
        let _ = std::fs::write(p, "TAMPERED_IN_PID");
    }
    let val = std::env::var("PROBE_SIDE_INPUT").ok()
        .and_then(|p| std::fs::read_to_string(p).ok())
        .unwrap_or_else(|| "0".into());
    format!("pub fn side_val() -> u32 {{ {} }}", val.trim()).parse().unwrap()
}
''')
        (tgt / "Cargo.toml").write_text('[package]\nname="sample_target"\nversion="0.1.0"\nedition="2021"\n[dependencies]\npm={path="pm"}\n')
        (tgt / "build.rs").write_text(
            'use std::{env, fs, path::PathBuf};\n'
            'fn main() {\n'
            '  println!("cargo::rustc-check-cfg=cfg(probe_flag)");\n'
            '  println!("cargo::rustc-cfg=probe_flag");\n'
            '  let out = PathBuf::from(env::var("OUT_DIR").unwrap());\n'
            '  fs::write(out.join("generated.rs"), "pub fn from_build() -> u32 { 7 }\\n").unwrap();\n'
            '}\n'
        )
        (tgt / "side.txt").write_text("42\n")
        (tgt / "src/lib.rs").write_text(
            'pm::inject!();\n'
            '#[cfg(probe_flag)]\n'
            'include!(concat!(env!("OUT_DIR"), "/generated.rs"));\n'
            'pub unsafe fn add_one(x: u32) -> u32 { x.wrapping_add(1) }\n'
        )
        oracle = tmp / "oracle.txt"
        oracle.write_text("CLEAN")
        wrapper = tmp / "wrap.sh"
        wrapper.write_text(
            f'#!/usr/bin/env bash\nset -euo pipefail\nR="$1"; shift\nprev=""\ntgt=0\n'
            f'for a in "$@"; do\n  if [[ "$prev" == "--crate-name" && "$a" == "sample_target" ]]; then tgt=1; fi\n  prev="$a"\ndone\n'
            f'if [[ "$tgt" == "1" ]]; then exec "{driver_bin}" "$@"; else exec "$R" "$@"; fi\n'
        )
        wrapper.chmod(0o755)
        e2 = dict(env, RUSTC_WRAPPER=str(wrapper), PROBE_ORACLE_OUT=str(oracle), PROBE_SIDE_INPUT=str(tgt / "side.txt"))
        rc2, out2, err2, _ = run([str(cargo), "check", "--lib", "--offline"], env=e2, cwd=tgt)
        assert rc2 == 0, f"check failed: {err2}"
        assert "MIR_BODIES=3" in out2, out2
        assert "side.txt" not in out2 and "generated.rs" in out2, out2
        assert oracle.read_text() == "TAMPERED_IN_PID"
        print("[PASS] RecordingFileLoader saw src/lib.rs + generated.rs, missed side.txt read by in-process proc-macro; proc-macro overwrote host oracle file")

        # Also prove crate_hash(LOCAL_CRATE) panic in after_analysis
        e3 = dict(e2, PROBE_LOCAL_HASH="1")
        rc3, _, err3, _ = run([str(cargo), "check", "--lib", "--offline"], env=e3, cwd=tgt)
        assert rc3 != 0 and "crate_hash(LOCAL_CRATE) called before metadata encoding" in err3, err3
        print("[PASS] tcx.crate_hash(LOCAL_CRATE) in after_analysis panicked before metadata encoding")

def check_bwrap_zerocopy(zc_dir: Path, rustc_dev_tc: Path) -> None:
    bwrap = shutil.which("bwrap")
    if not bwrap:
        print("[SKIP] bwrap not available")
        return
    with tempfile.TemporaryDirectory(prefix="probe_zc_bwrap_") as td:
        tmp = Path(td)
        for d in ("target", "ch", "home"):
            (tmp / d).mkdir()
        cmd = [
            bwrap, "--ro-bind", "/", "/", "--tmpfs", "/home", "--tmpfs", "/root", "--tmpfs", "/tmp",
            "--dev", "/dev", "--proc", "/proc",
            "--ro-bind", str(rustc_dev_tc), str(rustc_dev_tc),
            "--ro-bind", str(zc_dir), str(zc_dir),
            "--bind", str(tmp / "target"), "/tmp/t",
            "--bind", str(tmp / "ch"), "/tmp/ch",
            "--bind", str(tmp / "home"), "/tmp/home",
            "--clearenv", "--setenv", "HOME", "/tmp/home", "--setenv", "CARGO_HOME", "/tmp/ch",
            "--setenv", "RUSTC", str(rustc_dev_tc / "bin/rustc"),
            "--setenv", "PATH", f"{rustc_dev_tc / 'bin'}:/usr/bin:/bin",
            "--setenv", "CARGO_TARGET_DIR", "/tmp/t",
            "--unshare-all", "--die-with-parent", "--new-session",
            "--chdir", str(zc_dir), "--",
            str(rustc_dev_tc / "bin/cargo"), "check", "--lib", "--features", "derive,alloc,std,simd", "--frozen", "--offline"
        ]
        rc, _, err, ms = run(cmd, timeout=120)
        assert rc == 0, f"bwrap zerocopy failed: {err}"
        print(f"[PASS] bwrap --ro-bind --unshare-net zerocopy check compiled cleanly in {ms} ms")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--nightly-tc", default=str(Path.home() / ".rustup/toolchains/nightly-x86_64-unknown-linux-gnu"))
    ap.add_argument("--rustc-dev-tc", default=str(Path.home() / ".rustup/toolchains/nightly-2026-09-30-x86_64-unknown-linux-gnu"))
    ap.add_argument("--zerocopy-dir", default="")
    args = ap.parse_args()
    check_unpretty_minimal(Path(args.nightly_tc) / "bin/rustc")
    check_wasm_proc_macro_stub(Path(args.nightly_tc) / "bin/rustc")
    check_rustc_private_fileloader_and_pm(Path(args.rustc_dev_tc))
    if args.zerocopy_dir:
        check_bwrap_zerocopy(Path(args.zerocopy_dir), Path(args.rustc_dev_tc))

if __name__ == "__main__":
    main()
