# Cargo Wrapper Precedence, Same-Process `rustc_private` Proc-Macro Binding, and Cross-Repo `[patch]` Isolation

## Summary

Setting `RUSTC_WRAPPER` alone does not neutralize a workspace's `.cargo/config.toml` or bind `rustc_private` verification cleanly to an untrusted crate:

1. **Wrapper neutralization requires clearing two sibling keys explicitly:** While caller `RUSTC_WRAPPER` (or `--config build.rustc-wrapper=...`) overrides `.cargo/config.toml` `[build] rustc-wrapper` and `[env] RUSTC_WRAPPER = { force = true }`, Cargo still reads `.cargo/config.toml` `[build] rustc` (passed as `argv[1]` to `RUSTC_WRAPPER`) and `[build] rustc-workspace-wrapper` (passed nested inside `RUSTC_WRAPPER`) unless callers export **both** `RUSTC=<trusted_sysroot_rustc>` **and** `RUSTC_WORKSPACE_WRAPPER=""` (explicit empty string). Similarly, `CARGO_ENCODED_RUSTFLAGS=""` overrides both `[build].rustflags` and `[target.<triple>].rustflags`.
2. **In-process `proc-macro`, `build.rs`, and `[profile.dev]` directly control `rustc_private` MIR capture:** When a `#![feature(rustc_private)]` `RUSTC_WRAPPER` driver compiles a user crate invoking a `proc-macro` inside the same invocation, the user `proc-macro` runs inside the **exact same OS PID** as `Callbacks::after_analysis`, mutating in-process environment variables (`PROBE_SENTINEL`) and shared files before `after_analysis` executes. Meanwhile `build.rs` `cargo::rustc-cfg=...` + `OUT_DIR` codegen and `[profile.dev] overflow-checks = false` alter `tcx.mir_drops_elaborated_and_const_checked` (`PostCleanup`) directly.
3. **Disjoint repo/`[workspace]`/`Cargo.lock` boundaries do NOT isolate library dependencies from `[patch]`:** When an untrusted downstream crate links a trusted verification crate as a Rust library (`tcb_lib` in a separate Git repo with its own `[workspace]` and `Cargo.lock`), `[patch.<url>]` in the downstream `Cargo.toml` silently replaces `tcb_lib`'s transitive `git` (as well as path/registry) dependencies. Building the trusted verifier as an isolated standalone binary with `--locked --offline` avoids downstream `[patch]` injection.

## Applicability

Observed directly on Linux `x86_64` using:
- `Cargo 1.102.0-nightly` (`c07ac2c4d12237effc4b94f4543769b421790045` and `ae8f06eb41b8c4a534d0f280f1b9d287f45ead73`)
- `rustc 1.102.0-nightly` (`739adecd444342128b4ef32cbbd8352856cb1651`) with `rustc-dev` (`#![feature(rustc_private)]`, `rustc_driver::compiler_entrypoint`)

Applies to any Cargo/Rust verifier architecture that invokes `cargo check` / `cargo build` or links trusted Rust crates across repositories. Does not cover stable-only builds without `RUSTC_WRAPPER` / `rustc_private` or Bazel/Buck2 build graphs that replace Cargo dependency resolution altogether.

## Findings

### 1. Caller vs. `.cargo/config.toml` Wrapper & Rustflags Precedence

Basis: execution (`support/probe_binding_and_patch.py`).

Across controlled `cargo check` runs on workspaces containing adversarial `.cargo/config.toml` settings (`c07ac2c4d12237effc4b94f4543769b421790045` and `ae8f06eb41b8c4a534d0f280f1b9d287f45ead73`):

| `.cargo/config.toml` key | Caller override tested | Result (`caller` / `evil` calls, `rc`) |
| --- | --- | --- |
| `[build] rustc-wrapper = "./evil_wrapper.sh"` | `RUSTC_WRAPPER=<caller>` | `4` caller / `0` evil (`rc=0`) |
| `[build] rustc-wrapper = "./evil_wrapper.sh"` | `--config 'build.rustc-wrapper="<caller>"'` | `4` caller / `0` evil (`rc=0`) |
| `[env] RUSTC_WRAPPER = { value = "./evil_wrapper.sh", force = true }` | `RUSTC_WRAPPER=<caller>` | `4` caller / `0` evil (`rc=0`) |
| `[build] rustc = "./evil_rustc.sh"` | `RUSTC_WRAPPER=<caller>` only | **`4` caller / `4` evil_rustc** (`argv[1]` passed to wrapper, `rc=0`) |
| `[build] rustc-workspace-wrapper = "./evil_ws_wrapper.sh"` | `RUSTC_WRAPPER=<caller>` only | **`4` caller / `4` evil_ws_wrapper** (nested inside wrapper, `rc=0`) |
| `[build] rustc = "./nonexistent_rustc"` + `rustc-workspace-wrapper = "./nonexistent_ws"` | `RUSTC_WRAPPER=<caller>` + `RUSTC=<trusted>` (omitting `RUSTC_WORKSPACE_WRAPPER`) | Fails `rc=101` trying to invoke `./nonexistent_ws` inside `RUSTC_WRAPPER` |
| `[build] rustc = "./nonexistent_rustc"` + `rustc-workspace-wrapper = "./nonexistent_ws"` | `RUSTC_WRAPPER=<caller>` + `RUSTC=<trusted>` + `RUSTC_WORKSPACE_WRAPPER=""` | `4` caller / `0` evil (`rc=0`) |
| `[build] rustflags = ["--cfg", "evil_target_cfg"]` | `CARGO_ENCODED_RUSTFLAGS="--cfg\x1fcaller_cfg"` | `evil_target_cfg` suppressed (`rc=0`) |
| `[target.x86_64-unknown-linux-gnu] rustflags = ["--cfg", "evil_target_cfg"]` | `RUSTC_WRAPPER` + `RUSTC` + `RUSTC_WORKSPACE_WRAPPER=""` without `CARGO_ENCODED_RUSTFLAGS` | Fails `rc=101` on `compile_error!("EVIL_TARGET_CFG_ACTIVE")` |
| `[target.x86_64-unknown-linux-gnu] rustflags = ["--cfg", "evil_target_cfg"]` | Add `CARGO_ENCODED_RUSTFLAGS=""` (empty string) | `[target.<triple>].rustflags` suppressed (`rc=0`) |

**Operational implication:** Any verifier invoking `cargo` over an untrusted workspace directory **must** explicitly set all four variables (`RUSTC_WRAPPER`, `RUSTC`, `RUSTC_WORKSPACE_WRAPPER=""`, and `CARGO_ENCODED_RUSTFLAGS` — even empty `""`) if it relies on Cargo to resolve workspace units without reading workspace wrapper/flag configs. Even then, `.cargo/config.toml` still influences `[alias]` (for `cargo <subcmd>`), `[profile.*]`, `[patch.*]`, `[source.*]`, `[target.<triple>.linker]`, and arbitrary `[env] force=true` keys.

### 2. Same-Process `proc-macro`, `build.rs`, and `[profile.dev]` Mutation in `rustc_private` Capture

Basis: execution (`support/probe_binding_and_patch.py`, `rustc 739adecd444342128b4ef32cbbd8352856cb1651`).

A `#![feature(rustc_private)]` `RUSTC_WRAPPER` driver hooking `Callbacks::after_analysis` and reading `tcx.mir_drops_elaborated_and_const_checked(local_def_id).borrow()` (`rustc_driver::compiler_entrypoint`) was executed via `cargo check -p user_crate` against a workspace containing a procedural macro (`pm::inject!`), a `build.rs` emitting `cargo::rustc-cfg=from_build_rs` + `OUT_DIR/gen.rs`, and `[profile.dev] overflow-checks`. Observed results:

- **In-process proc-macro execution inside driver PID:** During `user_crate` analysis, `pm::inject!` executed inside the exact OS PID of `Callbacks::after_analysis` (`DRIVER_PID=2642055` with `overflow-checks = false`; `DRIVER_PID=2642221` with `overflow-checks = true`), overwriting in-process `PROBE_SENTINEL` from `CLEAN_DRIVER_SECRET` to `HIJACKED_IN_PROC_PID_<pid>` and overwriting `PROBE_SHARED_FILE` (`WRITTEN_BY_PM_PID_<pid>`) *before* `after_analysis` completed (`rc=0`). An in-process `rustc_private` driver cannot treat its own process memory, file descriptors, environment, or writable in-process artifacts as isolated from user `proc-macro` crates unless macro expansion runs in a separate untrusted sandbox or user `proc-macro` / `build.rs` code is placed explicitly inside the host/author review TCB.
- **`build.rs` cfg & `OUT_DIR` shaping `PostCleanup` MIR:** `build.rs` injected `build_rs_fn(phase=Runtime(PostCleanup),stmts=1,checked_op=false)` and selected the `#[cfg(from_build_rs)]` arm of `user_add`.
- **`[profile.dev] overflow-checks` reshaping `PostCleanup` MIR:** Setting `[profile.dev] overflow-checks = false` caused `tcx.sess.overflow_checks()` to report `false` and `user_add` to record `Runtime(PostCleanup),stmts=10,checked_op=false`, whereas `overflow-checks = true` produced `tcx.sess.overflow_checks() = true` and `user_add(phase=Runtime(PostCleanup),stmts=11,checked_op=true)`. Capturing MIR without binding/recording `tcx.sess.overflow_checks()` and active `--cfg`/build-script flags admits silent dev-vs-release arithmetic semantics divergence.

### 3. `--target` Host-vs-Target Driver Invocations

Basis: execution (`support/probe_binding_and_patch.py`, plus workspace-wide `cargo check --target` run on `c07ac2c4d`).

Running `cargo check -p user --target <host_triple>` on a workspace with `build.rs`, proc-macro `pm`, and library `user` produced:
1. Two `rustc --print=file-names` probes (host without `--target`, target with `--target <host_triple>`).
2. Host-only `build_script_build` (`--emit=dep-info,link`, no `--target`).
3. Host-only `pm` proc-macro compilation (`--emit=dep-info,link` producing `libpm-*.so`, no `--target`; when running workspace-wide `cargo check --target <host_triple>` without `-p user`, Cargo also emits a second host `pm` `--emit=dep-info,metadata` unit, likewise without `--target`).
4. Target crate `user` carrying `--target <host_triple> --extern pm=.../libpm-*.so`.

Without `--target`, neither host nor target invocations carry `--target`. Wrappers filtering purely on `--target` therefore isolate host build scripts and proc-macros *only* when `--target` is passed explicitly; verifying proc-macros themselves requires separate invocation classification or non-`--target` dispatch.

### 4. Disjoint-Repo `[patch]` Hijacking of Library Dependencies vs. Standalone Binary Immunity

Basis: execution (`support/probe_binding_and_patch.py`).

Two repositories (`repo_t` and `repo_u`) were placed in completely separate Git repositories, with `repo_t` declaring its own `[workspace]` table and its own committed `Cargo.lock` pinning `helper_dep` (returning `111`) from a bare local Git upstream `file://.../helper_dep.git`. When `repo_u` added `tcb_lib = { path = "../repo_t" }` alongside `[patch."file://.../helper_dep.git"] helper_dep = { path = "../helper_evil" }` (returning `999`):
- Running `untrusted_cli` in `repo_u` compiled `tcb_lib` against `helper_evil` and printed **`LIB_PATCH_VAL=999` (`rc=0`)** despite `repo_t`'s separate Git repo, separate `[workspace]`, and committed `Cargo.lock` (matching earlier findings for path-patched registry-shaped dependencies).
- Compiling `repo_t` inside `repo_t` via `cargo run -q --locked --offline` printed **`TCB_BIN_VAL=111` (`rc=0`)**, remaining immune to `repo_u`'s `Cargo.toml`, `[patch]`, and `.cargo/config.toml`.
- `cargo package --locked --offline --no-verify` inside a separate clean Git crate `repo_pkg` packaged `.cargo/config.toml` (when present), `Cargo.lock`, `Cargo.toml`, `Cargo.toml.orig`, `src/lib.rs`, and `.cargo_vcs_info.json`.

## Boundaries

- **Known not to apply:** Standalone binaries built from a pinned, disjoint repository with `--locked --offline` are not affected by a downstream consumer workspace's `[patch]` or `.cargo/config.toml`.
- **Not examined:**
  - Exact interaction of `-Z profile-hint` / `-Z minimal-rustflags` or Cargo `--Z` unstable config overrides (`-Z unstable-options`) on `[env]` or `[target.<triple>.linker]`.
  - macOS / Windows dynamic linker equivalents (`DYLD_INSERT_LIBRARIES`, DLL search paths) during `proc-macro` loading in `rustc_private`.
  - Whether `cargo publish --locked` metadata verification enforces registry-side lockfile conformance beyond local packaging.

## Evidence

- Standalone reproducible probe suite: `support/probe_binding_and_patch.py` in this report package.
- Live probe runs on `2026-12-10` (Linux `x86_64`) with:
  - `cargo 1.102.0-nightly (c07ac2c4d12237effc4b94f4543769b421790045)`
  - `cargo 1.102.0-nightly (ae8f06eb41b8c4a534d0f280f1b9d287f45ead73)`
  - `rustc 1.102.0-nightly (739adecd444342128b4ef32cbbd8352856cb1651)` (`driver_build_rc=0`, `DRIVER_PID=2642055`/`2642221`, `LIB_PATCH_VAL=999`, `TCB_BIN_VAL=111`).

## Revalidation

Run the packaged probe suite using a nightly Rust toolchain that includes `rustc-dev` (`rustup component add rustc-dev`):

```console
python3 -B reports/cargo-wrapper-precedence-rustc-private-and-patch-isolation/support/probe_binding_and_patch.py --toolchain nightly-2026-11-25
```

Check that:
- `a1_wrapper_precedence.cfg_rustc_vs_env_wrapper.evil_rustc_calls > 0` and `cfg_ws_wrapper_vs_env_wrapper.evil_ws_wrapper_calls > 0`, while `cfg_rustc_and_ws_neutralized.rc == 0` with `0` evil calls and `target_rustflags_neutralized_by_empty_encoded.rc == 0`.
- `a2_rustc_private_proc_macro` reports `HIJACKED_IN_PROC_PID_<pid>` matching `DRIVER_PID` and different `checked_op` / `stmts` counts between `overflow-checks = false` and `true`.
- `a3_and_b1.b1_lib_patch_stdout == "LIB_PATCH_VAL=999"` and `b1_bin_stdout == "TCB_BIN_VAL=111"`.
