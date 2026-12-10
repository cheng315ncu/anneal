# `-Z unpretty=expanded` Recompilation Failures, `FileLoader` Proc-Macro Blind Spots, `-Z wasm-proc-macros`, and Read-Only `bwrap` Cargo Capture

## Summary

1. **`-Z unpretty=expanded` source cannot round-trip through `rustc` on real macro-heavy crates:** Exporting `google/zerocopy` (`491825bcdbd10e1357c10658819c148da26a9cdd`, `--features derive,alloc,std,simd`) via `rustc -Z unpretty=expanded` emits a `3.47 MB` Rust file that fails recompilation on `rustc 1.102.0-nightly` with `327` compiler errors across macro-hygienic unstable spans (`panic_internals`, `panic_fmt`, `#[structural_match]`, `derive_eq_internals`, `trivial_clone`, `core_intrinsics`, `coverage`) plus `unused_extern_crates`. A minimal 7-line crate using `#[derive(Debug, Clone, PartialEq)]` + `assert_eq!` fails immediately (`E0658: use of an internal attribute #[rustc_trivial_field_reads]`). Macro-expanded Rust source therefore cannot serve as a macro-free handoff certificate between an untrusted macro expander and an isolated `rustc` verifier.
2. **`rustc_span::source_map::FileLoader` misses `proc-macro` host reads and `tcx.crate_hash(LOCAL_CRATE)` panics in `after_analysis`:** Installing a custom `Config.file_loader` (`RecordingLoader`) inside a `#![feature(rustc_private)]` driver captures `src/lib.rs` and `OUT_DIR/generated.rs`, **but misses files read directly via `std::fs` inside procedural macros** (`side.txt` loaded by `pm::inject!`, even as `pm::inject!` executes inside the driver's OS PID and overwrites a host file before `Callbacks::after_analysis`). Moreover, calling `tcx.crate_hash(rustc_hir::def_id::LOCAL_CRATE)` inside `Callbacks::after_analysis` panics before metadata encoding (`crate_hash(LOCAL_CRATE) called before metadata encoding`).
3. **`-Z wasm-proc-macros` provides metadata lookup hooks without an in-compiler Wasm execution engine:** Standard `rustc` (`1.101.0-nightly` / `1.102.0-nightly`) emits `dropping unsupported crate type proc-macro for target wasm32-unknown-unknown` under `-Z wasm-proc-macros=yes`; inspecting `rustc-src` (`rustc_session/src/session.rs:1467`, `rustc_metadata/src/creader.rs:727`, `rustc_metadata/src/locator.rs:363`, `rustc_interface/src/passes.rs:280`) shows metadata search hooks for custom external drivers rather than a built-in Wasm sandbox in `rustc_expand`. Stock `rustc` runs proc-macros exclusively via host shared-library loading (`-Z proc-macro-execution-strategy={same-thread,cross-thread}` inside `rustc_expand/src/proc_macro.rs:18`), sharing the driver OS PID.
4. **Unmodified `google/zerocopy` (`build.rs` + `proc-macro2` + `zerocopy-derive` + `49` vendored crates) compiles inside `bwrap --ro-bind --unshare-net` in `7.1–8.3 s`:** Despite `zerocopy/build.rs` executing `$RUSTC --version` and reading `Cargo.toml`, and `proc-macro2` running nested build-probe compilation, binding the repository read-only (`--ro-bind`) under an empty network namespace (`--unshare-all`) with writable `CARGO_TARGET_DIR` and `CARGO_HOME` succeeds cleanly (`rc=0`).

## Applicability

- Observed on Linux `x86_64` with `rustc 1.102.0-nightly` (`3ef0c22cdb86ac42dc6b8f0f1ec36857daa6f2a1`), `rustc 1.101.0-nightly` (`5c543b0b8c73c7b72bc8284ced4fb22ead15734d` + `rustc-src`), and `bwrap 0.12.0` against unmodified `google/zerocopy` (`491825bcdbd10e1357c10658819c148da26a9cdd`) and clean synthetic test crates.
- Complements companion corpus findings on `.cargo/config.toml` precedence / `SourceMap` `ProcMacroSourceCode` capture (`cargo-env-force-warm-target-bypass-and-rustc-sourcemap-binding`) by isolating macro-expansion source export (`-Z unpretty=expanded`), `Config.file_loader` vs `SourceMap`, `-Z wasm-proc-macros` internals, and real `zerocopy` read-only `bwrap` builds.

## Findings

### 1. `-Z unpretty=expanded` Round-Trip Recompilation Failure

Basis: execution (`support/probe_unpretty_and_fileloader.py`, plus `google/zerocopy@491825bcdbd10e1357c10658819c148da26a9cdd`).

Expanding `google/zerocopy` with `cargo rustc --lib --features derive,alloc,std,simd -- -Z unpretty=expanded` emits `3.47 MB` of post-expansion Rust text because upstream internal macro implementations (`std::panic!`, `#[derive(PartialEq, Eq, Clone)]`, coverage instrumentation, `format_args!`) rely on compiler-injected `#[allow_internal_unstable]` hygiene spans (`rustc_attrs`, `panic_internals`, `core_intrinsics`, `derive_eq_internals`). Re-parsing that printed text strips hygiene spans, producing `327` `rustc 1.102.0-nightly` errors on `zerocopy` (`115×` `panic_internals`, `41×` `panic_fmt` const-fn, `34×` internal attributes, `27×` `derive_eq_internals`, `13×` `coverage`, `11×` `trivial_clone`, `8×` `core_intrinsics`, `1×` `unused_extern_crates`). On the minimal synthetic reproducer in `support/probe_unpretty_and_fileloader.py` (`#[derive(Debug, Clone, PartialEq)] struct Pair(u32, u32)` + `assert_eq!`), `-Z unpretty=expanded` (`1,347` bytes) fails recompilation with `E0658: use of an internal attribute #[rustc_trivial_field_reads]`.

### 2. `RecordingFileLoader` Blindness & `after_analysis` `LOCAL_CRATE` Hash Panic

Basis: source + execution (`support/probe_unpretty_and_fileloader.py`, `rustc 1.101.0-nightly` `5c543b0b8c`).

Hooking `rustc_interface::Config.file_loader` (`rustc_span::source_map::FileLoader`) inside a `rustc_private` `RUSTC_WRAPPER` driver compiling `sample_target` (with `build.rs` generating `OUT_DIR/generated.rs` and `pm::inject!` reading `side.txt` via `std::fs::read_to_string`):
- `RecordingLoader` captures **only** `["src/lib.rs", ".../out/generated.rs"]` — unlike post-expansion `SourceMap`, `Config.file_loader` records **zero** visibility of `side.txt` even though `side.txt` alters `side_val()` MIR (`MIR_BODIES=3`).
- Calling `tcx.crate_hash(rustc_hir::def_id::LOCAL_CRATE)` inside `Callbacks::after_analysis` with `Compilation::Stop` panics at `compiler/rustc_middle/src/hir/map.rs:1179:14: crate_hash(LOCAL_CRATE) called before metadata encoding`.

### 3. `-Z wasm-proc-macros` Scope vs. Host Dylib Proc-Macro Execution

Basis: source (`rustc-src @ 5c543b0b8c`) + execution (`support/probe_unpretty_and_fileloader.py`).

Inspecting `rustc_session/src/session.rs:1467-1476`, `rustc_interface/src/passes.rs:280-283`, `rustc_metadata/src/creader.rs:727-735`, and `rustc_metadata/src/locator.rs:363-369` shows `-Z wasm-proc-macros` solely suppresses `UnstableWasmProcMacro` and configures `wasm_proc_macro_filesearch` so custom external drivers can locate `.wasm` proc-macro metadata. No Wasm interpreter runs inside `rustc_expand`; compiling `--crate-type=proc-macro --target=wasm32-unknown-unknown -Z wasm-proc-macros=yes` emits `dropping unsupported crate type proc-macro for target wasm32-unknown-unknown`.

### 4. Unmodified `zerocopy` Read-Only `bwrap` Capture

Basis: execution (`support/probe_unpretty_and_fileloader.py --zerocopy-dir ...`).

Mounting `google/zerocopy@491825bcdb` (configured with `[source.crates-io] replace-with = "vendored-sources"` across `49` vendored crates, `$RUSTC --version` + `Cargo.toml` reads in `build.rs`, `proc-macro2` nested build probes, and `zerocopy-derive`) read-only (`--ro-bind`) under `bwrap --clearenv --unshare-all` with writable `CARGO_TARGET_DIR` and `CARGO_HOME` succeeded cleanly (`rc=0`, `7.1–8.3 s`).

## Boundaries

- **Stable `rustc` `-Z` flags (`known not to apply`):** `-Z unpretty=expanded`, `-Z wasm-proc-macros`, and `#![feature(rustc_private)]` require nightly toolchains.
- **Custom external Wasm proc-macro drivers (`not examined`):** Custom external `ProcMacro` server drivers hosting a Wasm runtime outside stock `rustc_expand` were not tested.
- **Standalone `--config` vs `.cargo/config.toml` (`examined in companion report`):** Covered in `cargo-env-force-warm-target-bypass-and-rustc-sourcemap-binding` (omitting `stable` from `REPORT.json` here once deduplicated).

## Evidence

- Reproducible probe suite: `support/probe_unpretty_and_fileloader.py` (tested `2026-12-10` on Linux `x86_64` against `rustc 1.102.0-nightly`, `rustc 1.101.0-nightly`, `bwrap 0.12.0`, and `google/zerocopy@491825bcdbd10e1357c10658819c148da26a9cdd`).
- Compiler source lines inspected (`rustc 1.101.0-nightly` `rustc-src @ 5c543b0b8c`): `compiler/rustc_metadata/src/{creader.rs:727-735, locator.rs:363-369}`, `compiler/rustc_interface/src/passes.rs:280-283`, `compiler/rustc_session/src/session.rs:1467-1476`, `compiler/rustc_expand/src/proc_macro.rs:18`, `compiler/rustc_middle/src/hir/map.rs:1179`.

## Revalidation

```bash
python3 -B reports/rustc-unpretty-expanded-fileloader-and-wasm-proc-macro-limits/support/probe_unpretty_and_fileloader.py
```
Optionally pass `--zerocopy-dir /path/to/zerocopy`. Expected: exits `0` with `[PASS]` on all checks.
