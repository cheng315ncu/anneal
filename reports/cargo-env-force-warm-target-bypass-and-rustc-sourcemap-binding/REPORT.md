# Cargo `[env]` Force-Overrides, Warm-Target Wrapper Bypasses, and `rustc_driver` `SourceMap` MIR Binding

## Summary

1. **`.cargo/config.toml` array concatenation and `[env] force = true` defeat naïve `--config` overrides:** Passing `--config 'build.rustflags=[]'` and `--config 'target.<triple>.rustflags=[]'` fails to clear repository `rustflags` because Cargo appends array values across configuration layers; setting `CARGO_ENCODED_RUSTFLAGS=""` in the process environment suppresses both `[build].rustflags` and `[target.<triple>].rustflags`. Even with `CARGO_ENCODED_RUSTFLAGS=""` and `--config build.rustc-wrapper=...` / `build.rustc-workspace-wrapper=""` / `build.rustc=...`, a repository `.cargo/config.toml` entry `[env] RUSTC_BOOTSTRAP = { value = "1", force = true }` still forces `RUSTC_BOOTSTRAP=1` into `rustc` (`1.100.0` stable accepts `#![feature(rustc_attrs)]`). Inline-table `--config 'env.RUSTC_BOOTSTRAP={...}'` is rejected by Cargo (`rc=101`); blocking it requires **dotted keys** (`--config 'env.RUSTC_BOOTSTRAP.value="0"' --config 'env.RUSTC_BOOTSTRAP.force=true'`) or scrubbing child environments inside the wrapper. Because `--config` cannot enumerate arbitrary unknown `[env]` keys invented by an untrusted workspace, wrapper-level environment scrubbing is strictly more general.
2. **Warm `CARGO_TARGET_DIR` caches bypass `RUSTC_WRAPPER` completely:** Repeating `cargo check` against an already-populated `CARGO_TARGET_DIR` issues **`0`** `RUSTC_WRAPPER` invocations, silently skipping wrapper-based MIR capture unless `CARGO_TARGET_DIR` is freshly isolated per verification run.
3. **Mid-build `build.rs` mutation breaks pre-build source hashing, while `rustc_driver` `SourceMap` binds post-expansion code to MIR:** Untrusted `build.rs` scripts can overwrite workspace `src/*.rs` files mid-build (`rc=0`), and both `build.rs` and in-process procedural macros inherit ambient parent environment variables while `cargo::rustc-env=...` from `build.rs` propagates into in-process proc-macro execution during target compilation. Reading `tcx.sess.source_map()` inside `Callbacks::after_analysis` (`rustc_driver::compiler_entrypoint`) records the actual post-mutation `src/lib.rs`, `$OUT_DIR/*.rs`, imported proc-macro paths, and expanded `ProcMacroSourceCode(...)` buffers with MD5 `src_hash` values alongside `tcx.sess.overflow_checks()`, `tcx.sess.opts.optimize`, and `tcx.optimized_mir` (even when proc-macros read ambient host files absent from `.d` dep-info), while emitted `.d` files separately record `include_bytes!` paths and `# env-dep:` entries.

## Applicability

- Observed on Linux `x86_64` (`x86_64-unknown-linux-gnu`) across:
  - Stable `cargo 1.100.0` (`3acc79c0c841844675bc53a605922dbfc441e750`) + `rustc 1.100.0` (`0ef1bc386059596dada8fb65b50425aab2ea637a`) for config array merging, `RUSTC_BOOTSTRAP` `force = true` bypasses, warm-`CARGO_TARGET_DIR` zero-call skips, and mid-build `build.rs` source mutation.
  - Nightly `cargo 1.102.0-nightly` (`ae8f06eb41b8c4a534d0f280f1b9d287f45ead73`) + `rustc 1.102.0-nightly` (`739adecd444342128b4ef32cbbd8352856cb1651`, with `rustc-dev`) for `#![feature(rustc_private)]` `rustc_driver::compiler_entrypoint` `SourceMap` + `optimized_mir` capture, `build.rs` `cargo::rustc-env` / `cargo::rustc-link-arg` propagation, `.d` `include_bytes!` / `env-dep` capture, and parent-env leakage into `build.rs` and `proc-macro`s.
- Companion context: complements prior corpus findings on Cargo wrapper precedence (`RUSTC`, `RUSTC_WORKSPACE_WRAPPER`, `CARGO_ENCODED_RUSTFLAGS`), same-PID proc-macro memory mutation, `--target` host/target classification, and `--unit-graph` unstable-options gating.

## Findings

### 1. Config Array Concatenation and `.cargo/config.toml` `[env]` `force = true` Neutralization

Basis: execution (`support/probe_env_force_warm_and_sourcemap.py`).

Testing a crate whose `#![feature(rustc_attrs)]` + `cfg(...) compile_error!` detects config leakage on `rustc 1.100.0` with `.cargo/config.toml` setting `[build] rustflags`, `[target.x86_64-unknown-linux-gnu] rustflags`, and `[env] RUSTC_BOOTSTRAP = { value = "1", force = true }`:

| Caller Neutralization Attempt | `[target.*].rustflags` Blocked? | `RUSTC_BOOTSTRAP = { force = true }` Blocked? | Exit Code / Outcome |
| --- | --- | --- | --- |
| `--config build.rustflags=[] --config target.x86_64-unknown-linux-gnu.rustflags=[]` (no `CARGO_ENCODED_RUSTFLAGS`) | **No** (arrays concatenate) | **No** | Fails (`rc=101`) hitting `compile_error!("HIT_EVIL_TARGET_RUSTFLAG")` |
| `CARGO_ENCODED_RUSTFLAGS=""` + `--config build.rustc*` overrides (no `[env]` override) | **Yes** | **No** (`RUSTC_BOOTSTRAP=1` injected) | **Succeeds (`rc=0`)** compiling `#![feature(rustc_attrs)]` on stable `rustc 1.100.0` |
| Above + `--config 'env.RUSTC_BOOTSTRAP={value="0",force=true}'` | N/A | Cargo CLI TOML parse error | Fails (`rc=101`) rejecting inline table syntax in `--config` |
| Above + `--config 'env.RUSTC_BOOTSTRAP.value="0"' --config 'env.RUSTC_BOOTSTRAP.force=true'` | **Yes** | **Yes** | Fails (`rc=101`) with `rustc` `E0554` (`#! [feature]` rejected on stable) |
| `CARGO_ENCODED_RUSTFLAGS=""` + wrapper scrubbing `RUSTC_BOOTSTRAP` before `exec(real_rustc)` | **Yes** | **Yes** | Fails (`rc=101`) with `rustc` `E0554` |

Note also that when invoking a specific Cargo binary (e.g., `stable` Cargo) while another toolchain (e.g., `nightly`) precedes it on `PATH`, omitting `--config build.rustc="<pinned_sysroot_rustc>"` allows `RUSTC=rustc` or ambient `PATH` resolution to invoke the mismatched `rustc` binary.

### 2. Warm `CARGO_TARGET_DIR` Zero-Call Bypass and `--target` `CARGO_PRIMARY_PACKAGE` Classification

Basis: execution (`cargo 1.100.0` / `cargo 1.102.0-nightly`).

- **Zero wrapper calls on warm target:** Running `cargo check` once cleanly into a target directory and running an identical `cargo check` a second time against that populated `CARGO_TARGET_DIR` produces **`0`** wrapper invocations (`total_calls: 0`, `non_vV_calls: 0`, `rc=0`). Verification drivers that rely on `RUSTC_WRAPPER` to inspect target crates silently observe nothing on warm caches unless they use a fresh, isolated `CARGO_TARGET_DIR` per capture.
- **`CARGO_PRIMARY_PACKAGE` across `--target <HOST>` units:** With `--target x86_64-unknown-linux-gnu` passed to `cargo check --tests -p app` over a mixed workspace (`dep_lib`, `pm` proc-macro, `app` lib/bin/unit-test/int-test):
  - `dep_lib` (`build_script_build`, `lib`) and `pm` (`proc-macro`) have `CARGO_PRIMARY_PACKAGE` unset (`None`).
  - `app`'s `build_script_build`, library unit (`--crate-type lib`), bin unit, unit test, and integration test all receive `CARGO_PRIMARY_PACKAGE="1"`.
  - Filtering target primary units therefore requires checking **both** `--target` presence (filtering out host `build_script_build` and `proc-macro`) **and** `CARGO_PRIMARY_PACKAGE == "1"` **and** excluding `CARGO_CRATE_NAME == "build_script_build"` / `--crate-type proc-macro`.

### 3. Mid-Build `build.rs` Source Mutation, Host Env Leakage, and `rustc_driver` `SourceMap` / `.d` Capture

Basis: execution (`support/probe_env_force_warm_and_sourcemap.py`, `rustc 1.102.0-nightly` `739adecd4`).

- **Mid-build `src/*.rs` TOCTOU:** A `build.rs` script executed during `cargo test` overwrote `src/lib.rs` in place from `pub fn val() -> u32 { 1 }` to `pub fn val() -> u32 { 999 }` before target `rustc` ran, finishing cleanly (`rc=0`). Pre-Cargo workspace hashing is invalidated if source trees remain writable during `cargo`.
- **Verifier environment inheritance & `cargo::rustc-env` flow into proc-macros:** When the parent process exports secret variables (`VERIFIER_IPC_TOKEN=secret_123`, `OPT_HOST_KEY=ambient_val`) and `app/build.rs` emits `cargo::rustc-env=BRS_RUSTC_ENV=from_build_script`, `cargo::rustc-cfg=from_build_rs`, and `cargo::rustc-link-arg=-Wl,--allow-multiple-definition`:
  - **Both** `app/build.rs` and `pm`'s `#[proc_macro]` read `VERIFIER_IPC_TOKEN = Some("secret_123")` directly via `std::env::var`. Passing IPC tokens, file output paths, or socket credentials through inherited Cargo environment variables exposes them to untrusted `build.rs` scripts and procedural macros.
  - When `pm` is itself compiled (`--crate-type proc-macro`), `BRS_RUSTC_ENV` is unset (`None`), yet when `app` compiles with `RUSTC` loading `libpm.so`, `pm::peek!()` executes inside `app`'s `rustc` process and observes `BRS_RUSTC_ENV = Some("from_build_script")`.
  - `app`'s wrapper receives `-C link-arg=-Wl,--allow-multiple-definition`, and `app`'s emitted `.d` file records source dependency `app/src/../data.bin` (from `include_bytes!`) alongside `# env-dep:BRS_RUSTC_ENV=from_build_script` and `# env-dep:OPT_HOST_KEY=ambient_val`.
- **Post-expansion `SourceMap` + `optimized_mir` binding (`rustc_driver::compiler_entrypoint`):** Using a `#![feature(rustc_private)]` wrapper that filters non-primary/host builds via `args` / env (`-vV`/`--print`, `build_script_build`, `--crate-type proc-macro`, `CARGO_PRIMARY_PACKAGE != "1"`) and inspects `tcx` in `Callbacks::after_analysis`:
  - When `pm::sneak!()` reads an ambient un-tracked host file via `std::fs::read_to_string` (invisible to `.d` dep-info), `tcx.sess.source_map().files()` records:
    1. `RealFileName` for `app/src/lib.rs` (`has_src: true, imported: false`, MD5 `src_hash`),
    2. `RealFileName` for `$OUT_DIR/gen.rs` (`has_src: true, imported: false`, MD5 `src_hash`),
    3. `RealFileName` for `pm/src/lib.rs` (`has_src: false, imported: true`, MD5 `src_hash`), and
    4. `ProcMacroSourceCode(<id>)` (`has_src: true, imported: false`, MD5 `src_hash`) holding the concrete expanded macro output (`424242_u32`).
  - Comparing debug (`cargo check`) vs `--release`: `tcx.sess.overflow_checks()` switches `"true"` -> `"false"`, `tcx.sess.opts.optimize` switches `"No"` -> `"Aggressive"`, and `tcx.optimized_mir` records checked `AddWithOverflow` + `assert!` vs unchecked `Add` incorporating concrete `424242_u32` (macro), `77_u32` (`OUT_DIR`), and `1_u32` (`cfg!(from_build_rs)`).

## Boundaries

- **Known not to apply:** `cargo::rustc-env` values emitted by a package's `build.rs` were not passed into independent sibling dependency crate `dep`'s `rustc` invocation, only into the owning package `app`'s `rustc` invocation (which hosts `pm` expansion in-process).
- **Not examined:**
  - `SourceMap` entries when `include_bytes!()` loads binary data vs `include!()` / `include_str!()` source buffers (`include_bytes!` appearance was inspected only in `.d` dep-info, not explicitly dumped from `SourceMap::files()`).
  - Non-MD5 `SourceFileHash` algorithms if overridden on newer `rustc` flags, or `-Z` nightly-only Cargo options (`-Z trim-paths`, `-Z profile-hint`).
  - Operating systems other than Linux `x86_64`.

## Evidence

- Standalone reproducible probe suite: `support/probe_env_force_warm_and_sourcemap.py`.
- Observed command/file evidence (`2026-12-10`):
  - `rustc 1.100.0` (`0ef1bc386`) + `cargo 1.100.0` (`3acc79c0c`): `cli_config_rustflags_empty_without_CARGO_ENCODED_RUSTFLAGS` failed `rc=101` (`HIT_EVIL_TARGET_RUSTFLAG`); `cli_config_wrappers_plus_CARGO_ENCODED_RUSTFLAGS_empty` compiled `#![feature(rustc_attrs)]` (`rc=0`, `RUSTC_BOOTSTRAP_seen: ["1", ...]`); inline table `--config` failed `rc=101`; dotted `--config 'env.RUSTC_BOOTSTRAP.value="0"'` + wrapper scrub both rejected (`rc=101`, `E0554`); warm `CARGO_TARGET_DIR` logged `0` wrapper invocations; `build.rs` mid-build write mutated `src/lib.rs` cleanly (`rc=0`).
  - `rustc 1.102.0-nightly` (`739adecd4`) + `cargo 1.102.0-nightly` (`ae8f06eb4`): `#![feature(rustc_private)]` `rustc_driver::compiler_entrypoint` driver compiled cleanly (`build_rc=0`), captured debug + release `SourceMap` `RealFileName` + `ProcMacroSourceCode` MD5 hashes and `tcx.optimized_mir`, recorded `VERIFIER_IPC_TOKEN` + `BRS_RUSTC_ENV` inside `pm` and `build.rs`, and verified `.d` `# env-dep:` + `data.bin`.

## Revalidation

Run on a host with `rustup` toolchains `1.100.0` and a `rustc-dev`-enabled nightly (`nightly-2026-11-25` or pass `--nightly-toolchain <tc> --stable-toolchain <tc>`):

```bash
python3 -B reports/cargo-env-force-warm-target-bypass-and-rustc-sourcemap-binding/support/probe_env_force_warm_and_sourcemap.py
```

Expected: exits `0`, asserting `.cargo/config.toml` array concatenation under `--config rustflags=[]`, `RUSTC_BOOTSTRAP force=true` bypass and dotted-key/scrub remediation, `0` wrapper calls on warm target, `build.rs` mutation TOCTOU, env leakage into `build.rs` + `proc-macro`, and `SourceMap` `ProcMacroSourceCode` + debug/release `optimized_mir` capture.
