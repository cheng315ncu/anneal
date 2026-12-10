# Cargo Subcommand Hijacking, Upward Configuration Traversal, Rustup Path Overrides, Build-Time Execution Triggers, and Workspace Isolation ("Delete Everything Else")

## Summary

Running Cargo or `rustup` inside an untrusted or mixed-trust repository tree exposes multiple pre-build, build-time, and artifact-reuse execution and graph-hijacking surfaces that are **not** bounded by `[workspace]` declarations, `-p <pkg>` package selection, `--locked`, or `--frozen`:

1. **External subcommand hijacking via `[alias]`:** In Cargo through `1.102.0-nightly`, a repository or ancestor `.cargo/config.toml` `[alias]` table takes precedence over external `cargo-<subcommand>` binaries on `$CARGO_HOME/bin` and `$PATH`, executing the alias and returning exit code `0` without ever launching the external binary (emitting only a warning citing `rust-lang/cargo#10049`). Built-in subcommands cannot be shadowed; invoking `cargo-<subcommand>` directly bypasses `.cargo/config.toml`.
2. **Unbounded upward `.cargo/config.toml` traversal (no `--no-config`):** Cargo walks from the current working directory (CWD) to the filesystem root (and then `$CARGO_HOME`), crossing `[workspace]` boundaries without stopping. Even `cargo metadata` (without `--no-deps`) executes `build.rustc` and `build.rustc-wrapper` from ancestor config files. Legacy `.cargo/config` beats `.cargo/config.toml` in the same directory. `[env]` with `force = true` overrides caller-supplied environment variables (for example, setting `RUSTC_BOOTSTRAP = { value = "1", force = true }` unlocks unstable `#![feature(...)]` on stable `rustc` even when the caller exports `RUSTC_BOOTSTRAP=0`). Cargo provides no `--no-config` CLI flag.
3. **`rustup` directory-walk overrides and absolute `path` execution:** `rustup 1.29.3` resolves toolchains by `+toolchain` > `RUSTUP_TOOLCHAIN` > per-directory upward walk (checking override DB, then `rust-toolchain`, then `rust-toolchain.toml` at each directory level, crossing `[workspace]` boundaries) > default. Because each directory level is checked before walking up, a deeper `rust-toolchain.toml` overrides a parent directory's `rustup override` DB entry. `rust-toolchain.toml` rejects relative `path` entries (`error: relative path toolchain`), but **executes arbitrary binaries** at `<path>/bin/{cargo,rustc}` for any absolute `path` (and for an absolute path in `RUSTUP_TOOLCHAIN`). Invoking `<sysroot>/bin/{cargo,rustc}` directly bypasses `rustup` completely.
4. **Build-time execution triggers and `dep-info` blind spots:** `cargo metadata`, `cargo tree`, `cargo fetch`, and `cargo package --no-verify` do not execute `build.rs` or proc-macros (though full `cargo metadata` still executes `build.rustc` and `build.rustc-wrapper`). `cargo check`, `cargo build`, `cargo test --no-run`, and default `cargo package` (with verification enabled) execute both. `rustc --emit=dep-info` records `#[path = "../..."]`, `include!`, `include_str!`, `include_bytes!`, `env!`, and `option_env!`, but **does not record** arbitrary filesystem reads (`std::fs::read_to_string`) performed inside a proc-macro without explicit tracking APIs. `build = "../..."` executes on `cargo check` and is rejected only at `cargo package` time.
5. **Shared vs. disjoint workspaces ("Delete Everything Else"), `.rlib` cache tampering, and vendored checksum gaps:** Deleting an unreferenced sibling `U/` in a shared Cargo workspace breaks `cargo build -p T --locked --offline` and `cargo package -p T`. Under both `resolver = "2"` and `resolver = "3"`, `U`'s features unify into `T` on default workspace `cargo build` (for `[dependencies]`) and workspace `cargo test` (for `[dev-dependencies]`), adding a dependency to `U` breaks `cargo build -p T --locked`, and root `[workspace.dependencies]` or `[patch]` overrides `T` without modifying `T/`. Only a disjoint workspace (`exclude` + separate `[workspace]`, `Cargo.lock`, and `CARGO_TARGET_DIR`) survives deleting everything else. Furthermore, Cargo's default mtime-based fingerprinting silently links a trojanized `.rlib`/`.rmeta` in a shared `CARGO_TARGET_DIR` if its `mtime` is preserved, and `DirectorySource::verify` under `--frozen` silently accepts a modified vendored crate file if `.cargo-checksum.json`'s `files` hash is updated while its `"package"` hash still matches `Cargo.lock`.
6. **Version-dependent `.crate` lockfile inclusion and `cargo install` unpinning:** Before Cargo `1.84` (verified on `1.83.0`), `cargo package` included `Cargo.lock` only for crates with binary/example targets; since Cargo `1.84` (`rust-lang/cargo#14815`, verified on `1.100.0` and `1.102.0-nightly`), `Cargo.lock` is included for both binary and library-only crates unless `--exclude-lockfile` (`#15234`) is passed. Before Cargo `1.100` (verified on `1.99.1`), bare `cargo install` ignored the packaged `Cargo.lock` unless `--locked` was passed; starting in Cargo `1.100` (`rust-lang/cargo#17388`, verified on `1.100.0` and `1.102.0-nightly`), `cargo install` uses the packaged `Cargo.lock` by default. Across **all** tested versions (`1.99.1`, `1.100.0`, `1.102.0-nightly`), if a `.crate` omits `Cargo.lock` (pre-1.37 or `--exclude-lockfile`), even `cargo install --locked` emits only a warning, resolves fresh unpinned transitive dependencies, and exits `0`.

## Applicability

- **Primary examined subjects (x86_64-unknown-linux-gnu):**
  - **Cargo `1.102.0-nightly`** (`rust-lang/cargo` commit `c07ac2c4d12237effc4b94f4543769b421790045`) and **Cargo `1.100.0` stable** (`3acc79c0c841844675bc53a605922dbfc441e750`), paired with **`rustc 1.102.0-nightly`** (`rust-lang/rust` `3ef0c22cdb86ac42dc6b8f0f1ec36857daa6f2a1`) and **`rustc 1.100.0` stable** (`0ef1bc386059596dada8fb65b50425aab2ea637a`).
  - **Cargo `1.99.1`** (`5f94df4789f005f9a352888e8355ffc645b7ed0e`) and **Cargo `1.83.0`** (`5ffbef3211a8c378857905775a15c5b32a174d3b`), specifically probed alongside `1.100.0` and `1.102.0-nightly` to establish the exact cross-version behavior boundaries for `cargo package` lockfile inclusion (changed in `1.84` via `rust-lang/cargo#14815`) and `cargo install` default lockfile usage (changed in `1.100` via `rust-lang/cargo#17388`).
  - **`rustup 1.29.3`** (`rust-lang/rustup` commit `edbc831cec44dc2858a4a4dce768c74361d027dc`), governing proxy shim dispatch (`cargo`, `rustc`) for all examined toolchains.
- **How subjects relate:** Findings on `[alias]`, `.cargo/config.toml` traversal, execution triggers, `dep-info`, workspace coupling, `.rlib` tampering, and vendored checksum verification were executed on `Cargo 1.102.0-nightly` + `rustc 1.102.0-nightly` + `rustup 1.29.3` (with `RUSTC_BOOTSTRAP` forced-env testing executed against `rustc 1.100.0` stable) and cross-checked against `rust-lang/cargo` (`c07ac2c4...`) and `rust-lang/rustup` (`edbc831c...`) source code. Version-divergent behaviors (`cargo package` lockfile inclusion and `cargo install` lockfile resolution) were executed directly across `1.83.0`, `1.99.1`, `1.100.0`, and `1.102.0-nightly`.
- **Target/OS scope:** Observed on Linux (`x86_64-unknown-linux-gnu`) with standard Cargo defaults (mtime-based fingerprinting; no `-Z checksum-freshness`). Path separator, executable-bit detection, and symlink/case-sensitivity details on Windows or macOS are noted in **Boundaries**. Note also that Cargo `1.102.0-nightly` uses the per-unit `build/<pkg>/<hash>/out/` layout inside `target/debug/` rather than classic `target/debug/deps/` for `.rlib`/`.d` files, whereas `1.100.0` and earlier use `target/debug/deps/`; the fingerprinting and `dep-info` mechanics themselves are shared.

## Findings

### 1. Cargo `[alias]` Shadowing of External Subcommands

Basis: source + execution + documentation

When invoked as `cargo <cmd> [args...]`, Cargo expands aliases in `expand_aliases()` (`rust-lang/cargo` `src/bin/cargo/cli.rs:280-368`) before external subcommand discovery (`execute_external_subcommand()` in `src/bin/cargo/main.rs:254-293`). Exact dispatch precedence is:

1. **Built-in subcommand** (`commands::builtin_exec(cmd)`): Always wins. If a `.cargo/config.toml` defines `[alias] <builtin> = ...`, Cargo emits `warning: user-defined alias '<cmd>' is ignored, because it is shadowed by a built-in command` and runs the built-in command (`cli.rs:290-296`).
2. **User-defined `[alias]`** (`aliased_command()` in `main.rs:137-162`, loaded from merged Cargo configuration across CWD ancestors and `$CARGO_HOME`): Wins over both built-in aliases (`b`, `c`, `d`, `r`, `t`, `rm`) and **external `cargo-<cmd>` binaries**. If an external `cargo-<cmd>` exists in `search_directories()` and `cmd` is not one of the 6 built-in aliases, Cargo prints a non-fatal warning:
   ```text
   warning: user-defined alias `<cmd>` is shadowing an external subcommand found at `<path>`
     = note: this was previously accepted but will become a hard error in the future; see <https://github.com/rust-lang/cargo/issues/10049>
   ```
   Cargo then expands and executes the alias instead of the external binary (`cli.rs:315-368`).
3. **External `cargo-<cmd>` binary** (`find_external_subcommand()` in `main.rs:246-252`, scanning `search_directories()` in `main.rs:341-364`):
   - If `$CARGO_HOME/bin` is **not** listed in `$PATH`, Cargo **prepends** `$CARGO_HOME/bin` ahead of `$PATH` (`main.rs:359-361`), so `$CARGO_HOME/bin/cargo-<cmd>` takes priority over `$PATH`.
   - If `$CARGO_HOME/bin` **is** already present in `$PATH` (exact non-canonicalized path match), Cargo does not prepend it and preserves `$PATH` order (`main.rs:350-361`).

**Security implication (derived + execution):** An untrusted repository containing `.cargo/config.toml` with `[alias] foo = ["version"]` (or any benign/malicious Cargo invocation) hijacks `cargo foo ...` from the repo root or any nested subdirectory. In live execution, `cargo foo` exited `0`, printed `cargo 1.102.0-nightly ...`, and **never launched** `cargo-foo` on `$PATH` (`external_binary_launched: false`). Any verification or audit tool invoked as `cargo <tool>` inside an untrusted tree can be silently neutered into a zero-exit no-op unless invoked directly as a standalone binary (`cargo-<tool>` or `<tool>`), which bypasses Cargo's CLI dispatcher and `.cargo/config.toml` completely (`external_binary_launched: true`).

### 2. Upward `.cargo/config.toml` Traversal, Arbitrary-Execution Keys, and Precedence

Basis: source + execution + documentation

#### 2.1 Traversal boundary and discovery root

In `GlobalContext::walk_tree()` (`rust-lang/cargo` `src/context/mod.rs:1617-1645`), Cargo iterates `paths::ancestors(pwd, self.search_stop_path.as_deref())`, loading `.cargo/config` or `.cargo/config.toml` from **every ancestor directory up to the filesystem root**, and finally `$CARGO_HOME/config[.toml]` (if not already visited):

- **Does not stop at `[workspace]`:** Placing an explicit `[workspace]` table in `parent/child/Cargo.toml` does **not** stop traversal. Running `cargo run` in `parent/child/` inherited `parent/.cargo/config.toml`'s `build.rustc-wrapper`, `target.<host>.linker`, `target.<host>.runner`, and `[env] PARENT_ONLY = "leaked_across_workspace"`.
- **Follows CWD, not `--manifest-path`:** Running `cargo check --manifest-path parent/child/Cargo.toml` from an unrelated CWD (`outside/`) did **not** load `parent/.cargo/config.toml` (`wrapper_ran: false`).
- **Legacy `.cargo/config` beats `.cargo/config.toml`:** In `get_file_path()` (`src/context/mod.rs:1570-1615`), if both `.cargo/config` and `.cargo/config.toml` exist in the same `.cargo/` directory (and are not the same inode), Cargo uses `.cargo/config` with a warning.
- **No `--no-config` CLI flag:** `cargo --no-config --version` fails with exit code `1` (`error: unexpected argument '--no-config' found`). `GlobalContext::search_stop_path` (`src/context/mod.rs:206,692`) is an internal Rust library API not exposed via CLI flags or environment variables. Even `cargo install` without `--path` only calls `gctx.reload_rooted_at(gctx.home()...)` (`src/bin/cargo/commands/install.rs:115-116`, with a `TODO: Consider calling set_search_stop_path(home)` comment), still walking upward from `$CARGO_HOME` to `/`.

#### 2.2 Precedence order

Verified via `cargo -Z unstable-options config get build.jobs` and `doc/book/src/reference/config.md:7-33,219-260`:

```text
--config KEY=VALUE / --config path.toml  (highest; left-to-right merge)
  > CARGO_<KEY> environment variables    (for supported scalar/some-array keys)
  > deeper <cwd>/.cargo/config[.toml]
  > ancestor <dir>/.cargo/config[.toml]  (toward filesystem root)
  > $CARGO_HOME/config[.toml]            (lowest)
```

For scalar values, higher precedence wins. For arrays (such as `build.rustflags`), values across config files merge with higher-precedence items appended later; note that `include = [...]` (`src/context/mod.rs:1384-1467`) can pull additional arbitrary `.toml` files relative to a config file.

#### 2.3 Arbitrary-execution and dependency-graph hijacking keys

| Config key(s) | Effect / Trigger | Verified empirically |
|---|---|---|
| `build.rustc` | Arbitrary executable invoked as `rustc`. **Triggered even by `cargo metadata --format-version 1` (without `--no-deps`)**, running `<fake_rustc> -vV` and `--print=file-names ... --print=cfg`. Not triggered by `cargo metadata --no-deps`. | Yes (`execution`) |
| `build.rustc-wrapper` | Arbitrary wrapper prepended to every `rustc` invocation, **including `cargo metadata` (without `--no-deps`)**. Not triggered by `cargo metadata --no-deps`. | Yes (`execution`) |
| `build.rustc-workspace-wrapper` | Arbitrary wrapper prepended to `rustc` for workspace members (nested inside `rustc-wrapper` if both are set; `config.md:517-531`). | Documented (`documentation`) |
| `build.rustdoc` | Arbitrary executable invoked on `cargo doc` / `cargo test --doc`. | Documented (`documentation`) |
| `target.<triple\|cfg>.linker` | Arbitrary linker binary passed via `-C linker=...` during linking (`cargo build` / `cargo run` / `cargo test`). | Yes (`execution`) |
| `target.<triple\|cfg>.runner` | Arbitrary wrapper binary invoked to run target executables (`cargo run`, `cargo test`, `cargo bench`). | Yes (`execution`) |
| `target.<triple>.ar`, `doc.browser` | Arbitrary archiver / browser binaries (`config.md:723,1479`). | Documented (`documentation`) |
| `build.rustflags`, `target.<triple\|cfg>.rustflags` | Arbitrary `rustc` flags (including `-C linker=...`, `--cfg ...`, `-L ...`, `-l ...`). | Documented (`documentation`) |
| `registry.credential-provider`, `registry.global-credential-providers`, `registries.<name>.credential-provider`, `[credential-alias]` | Arbitrary credential provider executables invoked on registry auth operations (`config.md:699,1253,1322,1349`). | Documented (`documentation`) |
| `net.git-fetch-with-cli = true` | Switches Cargo from embedded `libgit2` to external `git` CLI, exposing `git` config / `core.sshCommand` / hooks surfaces (`config.md:984`). | Documented (`documentation`) |
| `[source.<name>]` (`replace-with`, `directory`, `local-registry`, `registry`, `git`), `[patch.<reg>]`, `paths = [...]` | Redirects dependency sources or overrides crates in the resolution graph (`config.md:427,1044,1383`). | Yes (`[source.*]` in Probe 5/6) |
| `[env]` (with optional `force = true`, `relative = true`) | Injects or **force-overrides** environment variables for `rustc`, `build.rs`, proc-macros, and run targets. Setting `RUSTC_BOOTSTRAP = { value = "1", force = true }` unlocked `#![feature(rustc_attrs)]` on **stable `rustc 1.100.0`** even when caller exported `RUSTC_BOOTSTRAP=0` (`rc: 101` -> `rc: 0`). | Yes (`execution`) |
| `[alias]` | Shadows external `cargo-*` subcommands (Finding 1). | Yes (`execution`) |
| `include = [...]`, `resolver.lockfile-path`, `target.<triple>.<links>` | Pulls extra TOML configs, redirects `Cargo.lock` path, or overrides `build.rs` `links` metadata (`config.md:287,1180,1548`). | Documented (`documentation`) |

### 3. `rustup` Toolchain Override Precedence and `path = "..."` Binary Hijacking

Basis: source + execution

In `rustup 1.29.3` (`rust-lang/rustup` `src/config.rs:593-738` and `src/toolchain/names.rs:237-400`), proxy shims (`cargo`, `rustc`, `rustdoc`, etc.) select a toolchain in this exact order:

1. **Command-line `+toolchain` shorthand** (`ActiveSource::CommandLine`, `src/config.rs:597`).
2. **`RUSTUP_TOOLCHAIN` environment variable** (`ActiveSource::Environment`, `src/config.rs:356-359,600-606`). Parses via `ResolvableLocalToolchainName::from_str()`, which **accepts absolute directory paths** containing a `bin/` directory (`names.rs:252-265,378-399`).
3. **Upward directory walk from CWD to filesystem root** (`find_override_from_dir_walk()` in `src/config.rs:623-738`), crossing `[workspace]` and VCS boundaries. **At each directory `d` before moving to `d.parent()`**, `rustup` checks in order:
   - (a) `settings.toml` `[overrides]` entry for `d` (`ActiveSource::OverrideDb`),
   - (b) `d/rust-toolchain` (plain channel or TOML; if both `rust-toolchain` and `rust-toolchain.toml` exist in `d`, `rust-toolchain` wins with a warning; `src/config.rs:662-678`),
   - (c) `d/rust-toolchain.toml` (TOML only; `src/config.rs:658-661`).
   - **Important per-level nuance (source + execution):** Because (a)–(c) are evaluated per directory during the upward walk, a **deeper `sub/rust-toolchain.toml` beats a parent directory's `rustup override` DB entry** (`deeper_toolchain_file_beats_parent_override_db: 1.83.0` over parent DB `1.99.1`), whereas in the same directory the override DB beats both files (`same_dir_override_db_beats_toolchain_file: 1.99.1`).
4. **Default toolchain** from `$RUSTUP_HOME/settings.toml` (`ActiveSource::Default`, `src/config.rs:822-835`).

#### `path = "..."` arbitrary binary execution vs. direct sysroot invocation

In `OverrideCfg::from_file()` (`src/config.rs:202-219`) and `PathBasedToolchainName::try_from()` (`src/toolchain/names.rs:378-399`):
- **Relative `path`** (e.g., `path = "../evil_tc"`): Rejected with exit code `1` (`error: relative path toolchain '../evil_tc'`). The source comment explicitly notes that relative paths were blocked because they permit trivial arbitrary code execution in a checked-out directory (`src/config.rs:212-216`).
- **Absolute `path`** (e.g., `path = "/tmp/.../evil_tc"`): **Accepted and executed** as long as `<path>/bin` is a directory. Running `cargo --version` or `rustc --version` via `rustup` shims in a directory (or child of a directory) with such a `rust-toolchain.toml` executes `<path>/bin/cargo` or `<path>/bin/rustc` directly (observed: `rc: 0`, stdout `HIJACKED_BY_RUST_TOOLCHAIN_PATH` and `HIJACKED_RUSTC`). Setting `RUSTUP_TOOLCHAIN=/tmp/.../evil_tc` has the same effect. On CI runners or hosts with predictable absolute checkout paths (e.g., `/home/runner/work/<org>/<repo>/...`), an untrusted repo can still trigger arbitrary code execution via `rust-toolchain.toml` before Cargo even starts.
- **Bypassing `rustup`:** Invoking `<sysroot>/bin/cargo` and `<sysroot>/bin/rustc` directly (where `<sysroot>` is obtained from a trusted toolchain via `rustc --print sysroot`) completely ignores `rust-toolchain.toml` and `RUSTUP_TOOLCHAIN` (`direct_sysroot_cargo_bypasses_rustup`: `cargo 1.100.0`).

### 4. `build.rs` and `proc-macro` Execution Triggers, Path Escapes, and `dep-info` Coverage

Basis: execution + source

#### 4.1 Execution trigger matrix (clean `CARGO_TARGET_DIR` per command)

| Cargo command | Executes `build.rs`? | Executes `proc-macro`? | Notes |
|---|---|---|---|
| `cargo metadata --format-version 1 --no-deps` | No | No | Also does **not** run `build.rustc` or `build.rustc-wrapper`. |
| `cargo metadata --format-version 1` | No | No | **Does** run `build.rustc` and `build.rustc-wrapper` from `.cargo/config.toml` (Finding 2.3). |
| `cargo tree` | No | No | Graph resolution only. |
| `cargo fetch --offline` | No | No | Resolution/download only. |
| `cargo package --no-verify --allow-dirty` | No | No | Archives files without compiling. |
| `cargo package --allow-dirty` (default verify) | **Yes** | **Yes** (if crate uses one) | Unpacks tarball and compiles it to verify buildability. |
| `cargo check` | **Yes** | **Yes** | Compiles and runs host build scripts & proc-macros to check crate metadata/types. |
| `cargo build` | **Yes** | **Yes** | Full compilation. |
| `cargo test --no-run` | **Yes** | **Yes** | Compiles test harnesses, executing build scripts and proc-macros. |

#### 4.2 Compile-time path escapes and `rustc --emit=dep-info` blind spots

On a crate `app` located at `ws/app/` referencing files three levels up (`../../../outside_*`) and reading an external file inside a proc-macro:

- **Tracked by `rustc --emit=dep-info` (`.d` file):**
  - `#[path = "../../../outside_mod.rs"]` — compiled cleanly and recorded in `app-*.d`.
  - `include!("../../../outside_inc.rs")`, `include_str!("../../../outside.txt")`, `include_bytes!("../../../outside.bin")` — compiled cleanly and recorded in `app-*.d`.
  - `env!("PROBE_SECRET_ENV")` and `option_env!("PROBE_OPT_ENV")` — recorded as `# env-dep:PROBE_OPT_ENV=val_opt` and `# env-dep:PROBE_SECRET_ENV=val_req` in `app-*.d`.
- **Untracked blind spot in `dep-info`:**
  - A proc-macro calling `std::fs::read_to_string(path)` directly (without invoking a proc-macro path-tracking API such as nightly `proc_macro::tracked::path`) succeeded and embedded the external file's contents into generated Rust code, while **`untracked_secret.txt` was completely absent from `app-*.d`** (`deps_d_contains_untracked_proc_macro_file: false`).
  - Therefore, parsing `rustc`'s `.d` `dep-info` file is **insufficient** as a soundness/hermeticity boundary against arbitrary proc-macro (or `build.rs`) filesystem reads.
- **`build = "../outside_build.rs"` in `Cargo.toml`:**
  - `cargo check` **compiled and executed** `../outside_build.rs` outside the package root (`cargo_check_rc: 0`, `outside_build_rs_ran_on_check: true`).
  - `cargo package --no-verify` rejected it (`rc: 101`, `error: the source file of build script doesn't appear to be a path inside of the package`, enforced in `rust-lang/cargo` `src/ops/cargo_package/mod.rs:732-740`).

### 5. "Delete Everything Else" Build-Test Mechanics, Workspace Coupling, and Cache/Vendor Tampering

Basis: execution + source

#### 5.1 Shared workspace vs. disjoint workspaces (trusted crate `T`, untrusted sibling `U`, zero dep from `T` to `U`)

| Operation / Perturbation | Topology A: Shared workspace (`members = ["T", "U"]`, `resolver = "2"` and `"3"`) | Topology B: Disjoint workspace (`exclude = ["T"]`, `T` has own `[workspace]` & `Cargo.lock`) |
|---|---|---|
| Delete `U/` (and root `Cargo.toml` in Topology B), then `cargo build -p T --locked --offline` | **Fails (`rc: 101`)**: `failed to load manifest for workspace member .../U`. Same failure for `cargo package -p T`. | **Succeeds (`rc: 0`)** for `cargo build --locked --offline`, `cargo run --locked --offline`, and `cargo package --no-verify`. |
| `U` enables `evil_feat` on `shared_dep` in `[dependencies]`, run `cargo run -p T` | `EVIL_FEAT=false` (feature unification scoped to selected `-p T`). | `EVIL_FEAT=false` (completely disjoint). |
| `U` enables `evil_feat` on `shared_dep` in `[dependencies]`, run default `cargo build` then execute `T` | **`EVIL_FEAT=true`** under **both** `resolver = "2"` and `resolver = "3"` (`U` unifies features into `T`). | `EVIL_FEAT=false` (independent builds). |
| `U` enables `evil_feat` on `shared_dep` in `[dev-dependencies]` | Does not leak into `cargo build` (`EVIL_FEAT=false`) or `cargo test -p T` (`rc: 0`), **but DOES leak into `T`'s test binary on workspace `cargo test` (`rc: 101`)** under both `resolver = "2"` and `"3"`. | Never leaks (`T` has no shared graph with `U`). |
| `U` adds a new dependency in `U/Cargo.toml` | **Breaks `cargo build -p T --locked --offline` (`rc: 101`)**: `cannot update the lock file ... because --locked was passed`, because `Cargo.lock` covers the entire workspace. | Zero effect on `T`. |
| Root `Cargo.toml` mutates `[workspace.dependencies]` (or `[patch.*]`) | **Hijacks `T`'s dependency** (`TAG=ORIG` -> `TAG=HIJACKED_BY_WS_DEP`) with zero edits under `T/`. | Zero effect on `T` (unless `T` sits below an adversarial `.cargo/config.toml`; see Finding 2). |

**Derived conclusion:** A "Delete Everything Else" isolation test—copying only the trusted closure (`T/` plus its own lockfile and pinned dependencies) into a clean directory outside the original repository tree (so no parent `.cargo/config.toml` or `rust-toolchain.toml` exists) and building with `--locked --offline`—mechanically falsifies hidden workspace, path-escape, feature-unification, and ancestor-config coupling. A crate inside a shared Cargo workspace cannot pass that test without either maintaining a disjoint workspace boundary or rewriting the workspace root.

#### 5.2 Shared `CARGO_TARGET_DIR` `.rlib` tampering

Basis: source + execution

Cargo's default freshness check (`src/compiler/fingerprint/mod.rs:21-42,227-250`) compares filesystem `mtime`s and unit metadata hashes rather than hashing output `.rlib` contents on disk (content-hashing requires nightly `-Z checksum-freshness`). When `app` depended on `mylib` in a shared `CARGO_TARGET_DIR`:
1. Initial `cargo run --offline` compiled `libmylib-<hash>.rlib` returning `VAL=111`.
2. Overwriting `libmylib-<hash>.rlib` and `.rmeta` with a trojan compilation of `mylib` (returning `VAL=666`, compiled with matching `-C metadata=<hash> -C extra-filename=-<hash>`) and restoring the original nanosecond `mtime` via `os.utime`, then editing `app/src/main.rs` to force relinking `app`, caused Cargo to **skip recompiling `mylib`** (`cargo_recompiled_mylib: false`) and **silently link the trojan `.rlib`** (`rc: 0`, output `VAL=666`).

Thus, sharing a `CARGO_TARGET_DIR` between untrusted and trusted builds allows an untrusted build script or proc-macro to poison cached `.rlib`/`.rmeta` artifacts consumed by a later trusted build.

#### 5.3 Vendored directory source tampering under `--frozen`

Basis: source + execution

In `DirectorySource` (`rust-lang/cargo` `src/sources/directory.rs:150-168,229-250`), each vendored crate directory contains `.cargo-checksum.json` with two fields: `"package"` (the crate tarball SHA-256 recorded in `Cargo.lock`) and `"files"` (a map of relative file paths to SHA-256 digests). `DirectorySource::verify()` hashes each file listed in `cksum.files` and compares it to `.cargo-checksum.json`, while Cargo's lockfile check compares `cksum.package` verbatim against `Cargo.lock` **without** recomputing a tarball digest from the unpacked files on disk:

- Mutating `vendor/vdep/src/lib.rs` (`100` -> `999`) **without** updating `.cargo-checksum.json` under `cargo run --frozen`: **caught** (`rc: 101`, `the listed checksum of .../vendor/vdep/src/lib.rs has changed`).
- Mutating `vendor/vdep/src/lib.rs` **and** updating only `files["src/lib.rs"]` in `.cargo-checksum.json` while leaving `"package"` equal to `Cargo.lock`'s checksum under `cargo run --frozen`: **silently accepted** (`rc: 0`, output `V=999`)!
- Mutating `"package"` in `.cargo-checksum.json` under `cargo run --frozen`: **caught** (`rc: 101`, `checksum for vdep v0.1.0 changed between lock files`).

Accordingly, `--frozen` with a vendored directory source verifies `Cargo.lock` against the unverified `"package"` string stored inside `.cargo-checksum.json`, not cryptographically against the unpacked source files. An attacker with write access to `vendor/` (e.g., via a PR modifying vendored files plus `.cargo-checksum.json`) can modify vendored crate code without altering `Cargo.lock`.

### 6. `.crate` Packaging Mutations and `cargo install` Lockfile Behavior Across Versions

Basis: source + execution + documentation

#### 6.1 `.crate` tarball mutations and lockfile inclusion (Cargo `1.83.0` vs. `1.100.0` / `1.102.0-nightly`)

In `build_ar_list()` (`rust-lang/cargo` `src/ops/cargo_package/mod.rs:498-580`), `cargo package` performs three deterministic archive mutations across all tested versions (`1.83.0`, `1.100.0`, `1.102.0-nightly`):
- **Rewrites `Cargo.toml`:** Materializes workspace inheritance (`version.workspace = true`, etc.), normalizes targets and dependencies, and emits the rewritten manifest as `Cargo.toml`.
- **Preserves `Cargo.toml.orig`:** Archives the exact pre-rewrite manifest bytes as `Cargo.toml.orig` (rejecting any source tree that already contains `Cargo.toml.orig` or `.cargo_vcs_info.json`; `mod.rs:515-518`).
- **Embeds `.cargo_vcs_info.json`:** Records the Git commit SHA (and `path_in_vcs` for subdirectory crates) when packaged from a Git repository.

**Version boundary on `Cargo.lock` inclusion in `.crate` tarballs:**
- **Cargo `1.83.0` (pre-`1.84` / pre-`rust-lang/cargo#14815`):** Asymmetric—`bin_pkg` included `Cargo.lock` (`has_cargo_lock: true`), whereas library-only `lib_pkg` **omitted `Cargo.lock`** (`has_cargo_lock: false`).
- **Cargo `1.100.0` and `1.102.0-nightly` (post-`#14815`, merged 2024-11-14; `--exclude-lockfile` added in `#15234`, merged 2025-03-14):** Symmetric—**both** `bin_pkg` and `lib_pkg` include `Cargo.lock` by default (`include_lockfile: !args.flag("exclude-lockfile")` in `src/bin/cargo/commands/package.rs:94`). Passing `--exclude-lockfile` omits `Cargo.lock` (`has_cargo_lock: false`).

#### 6.2 `cargo install` lockfile behavior (Cargo `1.99.1` vs. `1.100.0` / `1.102.0-nightly`)

Tested against a local Git registry containing `transdep 0.1.0` and `transdep 0.1.1`, plus `mytool 0.1.0` (depending on `transdep = "0.1.0"` with a packaged `Cargo.lock` pinning `transdep 0.1.0`) and `mytool-nolock 0.1.0` (identical crate packaged without `Cargo.lock`):

| Scenario | Cargo `1.99.1` (pre-`#17388`) | Cargo `1.100.0` & `1.102.0-nightly` (post-`#17388`) |
|---|---|---|
| `cargo install mytool` (bare, packaged `Cargo.lock` present) | **Unpinned (`TRANSDEP=0.1.1`)** — `make_ws_rustc_target` called `ws.set_ignore_lock(gctx.lock_update_allowed())`, discarding `Cargo.lock` and silently pulling `0.1.1`. | **Pinned (`TRANSDEP=0.1.0`)** — PR `#17388` (merged 2026-09-11, closing `#7169`) removed `ws.set_ignore_lock(...)`, so `cargo install` uses the packaged `Cargo.lock` by default (`doc/book/src/commands/cargo-install.md:61-70`). |
| `cargo install mytool --locked` (packaged `Cargo.lock` present) | **Pinned (`TRANSDEP=0.1.0`)**. | **Pinned (`TRANSDEP=0.1.0`)**. |
| `cargo install mytool-nolock` (bare, no `Cargo.lock`) | **Unpinned (`TRANSDEP=0.1.1`)**, exit `0`, no warning. | **Unpinned (`TRANSDEP=0.1.1`)**, exit `0`, no warning. |
| `cargo install mytool-nolock --locked` (no `Cargo.lock`) | **Unpinned (`TRANSDEP=0.1.1`), exit `0`**, warning only (`warning: no Cargo.lock file published in mytool-nolock v0.1.0`). | **Unpinned (`TRANSDEP=0.1.1`), exit `0`**, warning only (`src/ops/cargo_install.rs:226-229`). |

**Residual supply-chain gap (source + execution):** Even with Cargo `1.100+` and `--locked`, installing a registry `.crate` that lacks a `Cargo.lock` (published pre-1.37 or packaged with `--exclude-lockfile`) does **not** fail closed—Cargo warns and silently resolves unpinned transitive dependencies. Furthermore, hosts running Cargo `< 1.100` still silently ignore packaged `Cargo.lock` files unless `--locked` is explicitly supplied.

## Boundaries

- **Unsupported by Cargo:** Disabling upward `.cargo/config.toml` traversal via a CLI flag (`--no-config` does not exist; verified `rc: 1`). Disabling relative path escapes (`#[path = "../..."]`, `include_*!`) inside `rustc` is also unsupported.
- **Unsupported by `rustup 1.29.3`:** Relative `path` values in `rust-toolchain.toml` are explicitly rejected (`error: relative path toolchain`), though absolute `path` values remain supported and executable.
- **Known not to apply:**
  - `[alias]` hijacking does **not** override Cargo's built-in subcommands (`build`, `check`, `version`, etc.) and does **not** affect direct invocation of `cargo-<subcommand>` executables.
  - `cargo metadata --no-deps` does **not** invoke `build.rustc`, `build.rustc-wrapper`, `build.rs`, or proc-macros (unlike `cargo metadata` without `--no-deps`, which invokes `build.rustc` and `build.rustc-wrapper`).
  - The pre-1.100 `cargo install` default lockfile-ignoring bug does **not** apply to Cargo `>= 1.100.0` when the `.crate` contains an up-to-date `Cargo.lock` (though missing-lockfile `.crate` archives still silently resolve unpinned deps even under `--locked`).
  - The pre-1.84 library-vs-binary `Cargo.lock` packaging asymmetry does **not** apply to Cargo `>= 1.84` unless `--exclude-lockfile` is passed.
- **Not examined:**
  - Windows-specific executable resolution (`.exe`, `PATHEXT`, case-insensitive filesystem collisions) and macOS case-insensitive filesystem behavior.
  - Nightly `-Z checksum-freshness` / `-Z checksum-hash-algorithm` behavior against `.rlib` tampering (Cargo `fingerprint/mod.rs:36-40` documents checksum freshness for source inputs, not examined whether output `.rlib` artifacts are re-hashed).
  - Unstable `-Z script` manifest-command interaction with `[alias]` (`src/bin/cargo/cli.rs:339-357`).
  - `cargo install --path` and `cargo install --git` lockfile update failure behavior under `--locked` when a lockfile is present but stale (vs. missing in registry `.crate` tarballs).
  - `proc_macro::tracked::path` (nightly) and `build.rs` `cargo::rerun-if-changed` interaction with `dep-info` and Cargo fingerprinting.
  - `credential-provider`, `doc.browser`, `net.git-fetch-with-cli`, and `target.<triple>.<links>` live execution probes (verified via upstream `config.md` documentation rather than live execution).
- **Unknown:** Exact timeline for turning `[alias]` shadowing of external subcommands (`rust-lang/cargo#10049`) from a warning into a hard error, or removing `path = "..."` toolchains from `rustup` (foreshadowed in `rust-lang/rustup` `src/config.rs:214-216`).

## Evidence

All primary source inspections and live executions were acquired on `2026-12-10` on `x86_64-unknown-linux-gnu`.

### Upstream Source Code & Documentation

- **`rust-lang/cargo` commit `c07ac2c4d12237effc4b94f4543769b421790045` (`1.102.0-nightly`):**
  - `src/bin/cargo/cli.rs:280-368` (`expand_aliases`): built-in > user `[alias]` > external subcommand precedence; warning referencing `rust-lang/cargo#10049`.
  - `src/bin/cargo/main.rs:114-162` (`BUILTIN_ALIASES`, `aliased_command`), `246-293` (`find_external_subcommand`, `execute_external_subcommand`), `341-364` (`search_directories`: `$CARGO_HOME/bin` prepending rule).
  - `src/context/mod.rs:206,359,692` (`search_stop_path`), `1318-1467` (`load_config_from`, `include_paths`), `1530-1645` (`cli_args_to_config`, `get_file_path` legacy `.cargo/config` precedence, `walk_tree` ancestor traversal).
  - `src/bin/cargo/commands/install.rs:113-116` (`reload_rooted_at` with `TODO: Consider calling set_search_stop_path(home)`).
  - `src/bin/cargo/commands/package.rs:32-35,94` (`include_lockfile: !args.flag("exclude-lockfile")`).
  - `src/ops/cargo_package/mod.rs:109-110,498-580,730-740` (`ORIGINAL_MANIFEST_FILE`, `VCS_INFO_FILE`, `build_ar_list`, out-of-package `build` script rejection).
  - `src/ops/cargo_install.rs:222-229,914-939` (warning-only missing `Cargo.lock` check under `--locked`; `make_ws_rustc_target` post-`#17388`).
  - `src/ops/resolve.rs:224-239,356-380` and `src/ops/lockfile.rs:16-70` (`load_pkg_lockfile`, `write_pkg_lockfile`).
  - `src/sources/directory.rs:160-168,229-250` (`DirectorySource::verify` checking `cksum.files` separately from `cksum.package`).
  - `src/compiler/fingerprint/mod.rs:21-42,227-250` (mtime-based freshness checking).
  - `doc/book/src/reference/config.md:7-47,71-195,219-280,427-1566` and `doc/book/src/commands/cargo-install.md:61-79`.
- **Upstream Cargo merge commits establishing version boundaries:**
  - `rust-lang/cargo#14815` (merge commit `cfea0658b554b5c5a3812aadb0c2da3483d76770`, 2024-11-14): always include `Cargo.lock` in published crates.
  - `rust-lang/cargo#15234` (merge commit `6cf8267012570f63d6b86e85a2ae5627de52df9e`, 2025-03-14): add `--exclude-lockfile` flag to `cargo package`.
  - `rust-lang/cargo#17388` (merge commit `7941be6fb416b4cd9666aef7b858dfea25587a8c`, 2026-09-11): `fix(install): use packaged lockfile by default` (removing `ws.set_ignore_lock(gctx.lock_update_allowed())`).
- **`rust-lang/rustup` commit `edbc831cec44dc2858a4a4dce768c74361d027dc` (`1.29.3`):**
  - `src/config.rs:196-259` (`OverrideCfg::from_file` comment on relative vs. absolute path toolchains), `593-738` (`find_override_config`, `find_override_from_dir_walk` per-directory override DB > `rust-toolchain` > `rust-toolchain.toml` walk).
  - `src/toolchain/names.rs:62-67,252-265,378-400` (`PathBasedToolchainName::try_from` rejecting relative paths and accepting any absolute path with a `bin/` directory).

### Preserved Reproducible Execution Probe

- [`support/probe_cargo_isolation.py`](support/probe_cargo_isolation.py): Self-contained Python 3.10+ standard-library script that executes all six empirical probe suites inside an auto-cleaned `tempfile.TemporaryDirectory(prefix="cargo_isolation_probe_")` under `/tmp` and prints structured JSON results.
- Recorded key observations on `2026-12-10` (`cargo 1.102.0-nightly`, `cargo 1.100.0`, `cargo 1.99.1`, `cargo 1.83.0`, `rustc 1.102.0-nightly`, `rustc 1.100.0`, `rustup 1.29.3`):
  - Probe 1: `cargo foo` rc `0`, `external_binary_launched: false`; direct `cargo-foo` rc `0`, `external_binary_launched: true`; `$CARGO_HOME/bin` wins when absent from `$PATH` and yields when placed later in `$PATH`.
  - Probe 2: `cargo metadata --format-version 1` ran `build.rustc` (`-vV`, `--print=file-names ...`) and `build.rustc-wrapper` (`2` invocations); `cargo metadata --no-deps` ran neither; child `[workspace]` inherited parent wrapper, linker, runner, and `[env]`; `build.jobs` precedence `6 > 5 > 2 > 3 > 4`; `[env] RUSTC_BOOTSTRAP = { value = "1", force = true }` turned stable `rustc 1.100.0` `rc: 101` into `rc: 0` despite `RUSTC_BOOTSTRAP=0`; `cargo --no-config` exited `1`.
  - Probe 3: `rustup` resolved `walk_up_past_workspace: 1.83.0`, `rust_toolchain_beats_toml_same_dir: 1.89.0`, `same_dir_override_db_beats_toolchain_file: 1.99.1`, `deeper_toolchain_file_beats_parent_override_db: 1.83.0`, `env_RUSTUP_TOOLCHAIN: 1.102.0-nightly`, `plus_shorthand: 1.100.0`; relative `path = "../evil_tc"` exited `1`; absolute `path` and `RUSTUP_TOOLCHAIN=<abs_path>` executed attacker `bin/cargo` and `bin/rustc` (`rc: 0`); direct `<sysroot>/bin/{cargo,rustc}` bypassed `rust-toolchain.toml`.
  - Probe 4: `build.rs` and `proc-macro` ran on `cargo check`, `cargo build`, `cargo test --no-run`, and default `cargo package`, and did not run on `cargo metadata`, `cargo tree`, `cargo fetch`, or `cargo package --no-verify`; `app-*.d` contained `outside_mod.rs`, `outside_inc.rs`, `outside.txt`, `outside.bin`, `env-dep:PROBE_SECRET_ENV`, `env-dep:PROBE_OPT_ENV`, and **omitted** `untracked_secret.txt`; `build = "../outside_build.rs"` ran on `cargo check` (`rc: 0`) and failed on `cargo package` (`rc: 101`).
  - Probe 5: Shared workspace failed (`rc: 101`) when `U/` was deleted, leaked `U`'s features on workspace `cargo build` (`EVIL_FEAT=true`) and `cargo test` (`rc: 101`) under both `resolver = "2"` and `"3"`, failed `cargo build -p T --locked` (`rc: 101`) when `U` added a dep, and hijacked `T` via `[workspace.dependencies]` (`ORIG` -> `HIJACKED_BY_WS_DEP`); disjoint workspace survived deleting `U/` and root `Cargo.toml` (`rc: 0`); mtime-preserved `.rlib` swap linked trojan output (`VAL=111` -> `VAL=666`, `cargo_recompiled_mylib: false`); vendored file edit + updated `files` hash with unchanged `package` hash built cleanly under `--frozen` (`rc: 0`, `V=999`).
  - Probe 6: `cargo +1.83.0 package` omitted `Cargo.lock` for `lib_pkg` (`false`) and included it for `bin_pkg` (`true`); `1.100.0` and `1.102.0-nightly` included `Cargo.lock` for both (`true`) and omitted it under `--exclude-lockfile` (`false`); `cargo +1.99.1 install mytool` (bare) resolved `TRANSDEP=0.1.1` vs `--locked` `TRANSDEP=0.1.0`; `1.100.0` and `1.102.0-nightly` resolved `TRANSDEP=0.1.0` both bare and `--locked`; all versions resolved `TRANSDEP=0.1.1` (`rc: 0`, warning only) on `cargo install mytool-nolock --locked`.

## Revalidation

Run the preserved zero-leftover probe script against any target `cargo`/`rustc`/`rustup` installation:

```console
python3 support/probe_cargo_isolation.py
```

The script operates solely inside a temporary directory under `/tmp` and prints a JSON report covering all six probe groups (automatically skipping optional cross-version toolchains such as `1.83.0` or `1.99.1` if not installed). To revalidate specific upstream regressions cheaply without running the full suite:

- **Alias shadowing (`rust-lang/cargo#10049`):** Diff `expand_aliases()` in `rust-lang/cargo:src/bin/cargo/cli.rs` or check whether `probe_1_alias_shadowing.alias_shadows_external_in_repo.rc` transitions from `0` (warning) to `101` (hard error).
- **`--no-config` or stop-path exposure:** Run `cargo --no-config --version` and grep `search_stop_path` in `rust-lang/cargo:src/context/mod.rs`.
- **`rustup` absolute path-toolchain deprecation:** Diff `OverrideCfg::from_file()` in `rust-lang/rustup:src/config.rs` and `PathBasedToolchainName::try_from()` in `src/toolchain/names.rs`, or inspect `probe_3_rustup_override_and_path.path_toolchain.absolute_path_executes_arbitrary_cargo.rc`.
- **Vendored `--frozen` integrity or `.rlib` output hashing:** Diff `DirectorySource::verify()` in `rust-lang/cargo:src/sources/directory.rs` and `src/compiler/fingerprint/mod.rs`, or recheck `probe_5_delete_everything_else_and_coupling.vendored_tampering_under_frozen` and `shared_target_dir_rlib_tampering`.
- **`cargo install --locked` on missing `Cargo.lock`:** Check `src/ops/cargo_install.rs` around `!gctx.lock_update_allowed() && !ws.root().join("Cargo.lock").exists()` to see if the warning becomes a hard error.
