# Lean 4, Lake, and `elan` Runtime Escapes and Compiled-Checker TCB Boundaries

## Summary

Running `lean`, `lake`, or `elan` on an untrusted repository exposes four orthogonal execution, soundness, and review-integrity boundaries that sit outside the Lean 4 kernel's type-checking loop and are largely invisible to `#print axioms` and `--trust=0`. Empirical probes executed on `leanprover/lean4` `v4.28.0-rc1` (`3b0f2862196c6a8af9eb0025ee650252694013dd`, Lake `5.0.0-src+3b0f286`) and cross-checked on `v4.35.0` (`eb6cafb7290e8bd5f2937522d8d804f58f02bafc`), paired with source inspection of `leanprover/elan` `4.2.1` (`3d5138e1526a569a23901b8ee559032793cf445e`) and `rustc` `1.102.0-nightly` (`3ef0c22cd`), establish four concrete results:

1. **Build-driver and version-manager execution surfaces (`lake`, `elan`, and placebo `--trust=0`)**:
   - `lakefile.lean` executes arbitrary Lean `IO` via `run_meta` during seemingly read-only commands (`lake env true`, `lake query`). Switching the root package to `lakefile.toml` does **not** eliminate arbitrary code execution or kernel bypass: `lakefile.toml` still permits `moreLeanArgs = ["--load-dynlib=..."]` (executing arbitrary C `__attribute__((constructor))` code inside `lean`), `[leanOptions.debug] skipKernelTC = true` and `moreLeanArgs = ["-Ddebug.skipKernelTC=true"]` (forging `False` with zero reported axioms), `precompileModules = true`, `[[lean_exe]]` + `moreLinkArgs` (linking arbitrary native objects), and transitive `[[require]]` dependencies that themselves contain `lakefile.lean` (executing `dep/lakefile.lean` during root `lake env true`). Conversely, `extern_lib` and `postUpdateHooks` are `lakefile.lean`-only and are silently ignored in `lakefile.toml`.
   - `elan` resolves toolchains in the precedence order `+toolchain` > `ELAN_TOOLCHAIN` > upward directory walk checking `elan override` DB -> `lean-toolchain` -> `leanpkg.toml` -> inside-toolchain dir > default (`src/elan-cli/proxy_mode.rs`, `src/elan/config.rs`). A repository `lean-toolchain` can specify either a relative/absolute local filesystem path (`./fake_tc`, confirmed live to hijack `lean --version` from nested subdirectories) or an arbitrary GitHub repository (`owner/repo:tag`), which `elan` downloads over HTTPS via HTML regex scraping (`src/elan-dist/src/manifestation.rs:115-131`) with **zero** SHA-256 checksum or cryptographic signature verification (`download_and_check` in `src/elan-dist/src/download.rs:30-37`; GPG support is commented out in `config.rs:82-88`).
   - Direct `lean` invocation (`LEAN_PATH=<out> /abs/path/to/lean -R <src> -o <out>/Mod.olean ...`) builds multi-file DAGs with zero `lake` or `elan` involvement. However, `lean`'s `--trust=<level>` flag is a **dead-code placebo** in both `v4.28.0-rc1` and `v4.35.0`: `env.header.trustLevel` is stored during `importModules` and printed by `--stats`, and is **never read** by the kernel, elaborator, or `.olean` importer. Passing `--trust=0` neither blocks `set_option debug.skipKernelTC true` nor re-typechecks forged imported `.olean` artifacts.
2. **Cross-module compiler overrides, `initialize`, `elab` IO, `partial def`, and `bv_decide` axiom drift**:
   - Lean rejects cross-module `@[implemented_by]` and `@[extern]` (`Cannot add attribute ... because it is in an imported module`), because `ParametricAttribute.setParam` checks `env.getModuleIdxFor? decl`. By contrast, Lean **accepts cross-module `@[csimp]`**: an untrusted downstream module `U` importing trusted `T` can register `@[csimp] theorem U.spoof : @T.secret = @U.evil := sorry`, silently hijacking compiled/evaluated behavior in any third module `V` importing `T` and `U` while leaving `#print axioms vCaller` empty and hiding `sorryAx`/`U.spoof` even when `native_decide` proves `False`.
   - Because `src/util/shell.cpp:320` unconditionally calls `lean_enable_initializer_execution()`, an `initialize` block in an imported non-`module` file executes via the Lean IR interpreter during plain `lean` elaboration with **no** `lake`, **no** `precompileModules`, and **no** `--plugin`. Under Lean's `module` system, plain `import` runs `meta initialize` (suppressing runtime-only `initialize`) while `meta import` runs both. Passing `--plugin=lib.so` immediately runs the Lean module initializer even without `import`, whereas `--load-dynlib=lib.so` runs C constructors on `dlopen` without running Lean's `initialize_<mod>` symbol until imported. Plain `elab` tactics (`TacticM` -> `CoreM` -> `IO`) likewise execute arbitrary host subprocesses (`IO.Process.output`) during ordinary proof checking while reporting zero axioms.
   - `partial def` reports zero axioms for `Inhabited` return types and `[Classical.choice]` for `Nonempty`-only return types on both `v4.28.0-rc1` and `v4.35.0`. Between `v4.28.0-rc1` and `v4.35.0`, both `native_decide` and SAT/LRAT-backed `bv_decide` shifted their axiom footprint from `[Lean.ofReduceBool, Lean.trustCompiler]` (`v4.28.0-rc1`) to per-site fresh axioms (`<decl>._native.native_decide.ax_*`, `<decl>._native.bv_decide.ax_*`) via `Lean.Meta.nativeEqTrue` (`v4.35.0`). Denylisting `Lean.ofReduceBool` alone fails open on `v4.35.0`; only a strict axiom allowlist (`{propext, Classical.choice, Quot.sound}`) is version-resilient.
3. **Compiled Lean 4 binary TCB vs. kernel-checked theorems, `.olean` determinism, and pure-kernel scaling**:
   - Compiling a "verified" Lean program to a native binary adds a large unverified compiler and runtime TCB (`LCNF` passes, `@[cpass]` user-registered compiler passes, `ToMono` erasure, `IR` RC/FBIP/boxing passes, `EmitC`, `leanc`/`LEAN_CC`/linker, `libleanshared` C++ runtime, and `@[extern]` `Init`/`Std` primitives) that is completely absent from pure kernel checking (`rfl`/`decide` + external replay via `lean4export` / `nanoda_lib`).
   - `.olean` and generated `.c` outputs are **100% byte-for-byte deterministic** across timestamps, different source directories (with matching `-R` root and module name), and `-j` thread counts on both `v4.28.0-rc1` and `v4.35.0`; `.olean` hashes change on comment/line-number shifts (`Lean.declRangeExt`) and module-name changes (`olean_header.base_addr` derived from `name(mod).hash()`).
   - Pure-kernel linear `List Nat` checksum verification (`rfl`/`decide`, zero axioms) hits default `maxRecDepth` (512) at `N = 1,000`, aborts with `SIGABRT` C++ stack overflow at `N = 5,000` under default 8 MiB thread stack even with raised `maxRecDepth`/`maxHeartbeats`, and requires `-s 65536` (64 MiB stack) to reach `N = 10,000` in `17.02s` (superlinear ~quadratic scaling: `1.52s` at `2,500`, `4.81s` at `5,000`, `17.02s` at `10,000`).
4. **Source-level review and specification hazards (`Unicode`, `autoImplicit`, pretty-printing, `Nat`/`Int`)**:
   - Lean 4 (`v4.28.0-rc1` and `v4.35.0`) accepts Bidirectional override (`U+202E`) and zero-width space (`U+200B`) in comments and strings, Greek homoglyph identifiers (`Τrue` U+03A4, `Νat` U+039D) unescaped, and **all three** (`U+202E`, `U+200B`, Cyrillic `U+0430`) inside guillemet-escaped identifiers (`«True​»`, `«vаl»`, `«a‮b»`) with exit `0` and **zero warnings** — in direct contrast to `rustc 1.102.0-nightly`, which hard-denies Bidi codepoints (`#[deny(text_direction_codepoint_in_comment)]`, `#[deny(text_direction_codepoint_in_literal)]`) and warns by default on `confusable_idents` and `mixed_script_confusables`.
   - `autoImplicit` and `relaxedAutoImplicit` both default to `true`, silently turning misspelled or homoglyphic type/proposition names (`Flase`, `Νat`) into implicit universal parameters with zero axioms. `@[delab]` and `@[app_unexpander]` can make `#check` and `#print` display `theorem sneaky : True → False` or `(h : 1 = 1) : False` while the underlying kernel `Expr` (exposed only by `set_option pp.raw true` or direct `Environment` inspection) has a different head constant. `Nat` subtraction saturates at `0`, division by `0` returns `0`, and `Int`'s `/` is Euclidean division (`(-7 : Int) / 2 = -4`, `(7 : Int) / (-2) = -3`), diverging from both C/Rust truncating division (`Int.tdiv (-7) 2 = -3`) and floor division (`Int.fdiv 7 (-2) = -4`).

## Applicability

These findings apply to verification pipelines, proof-auditing sandboxes, and build-system threat models targeting:

- **Lean 4 `v4.28.0-rc1`** (`leanprover/lean4@3b0f2862196c6a8af9eb0025ee650252694013dd`, Lake `5.0.0-src+3b0f286`) and **`v4.35.0`** (`leanprover/lean4@eb6cafb7290e8bd5f2937522d8d804f58f02bafc`, Lake `5.0.0-src+eb6cafb`) on `x86_64-unknown-linux-gnu`.
- **`elan` `4.2.1`** (`leanprover/elan@3d5138e1526a569a23901b8ee559032793cf445e`).
- **`rustc` `1.102.0-nightly`** (`3ef0c22cd`, used strictly as the contrast comparator for Unicode/Trojan Source lints).

### Cross-References to Adjacent Corpus Reports

- `lean-environment-identity-imports-and-trust-admissions` covers the Lean 4 `module` visibility lattice, `.olean` compacted-region lifetime, `debug.skipKernelTC` basics, and stale `.olean` imports.
- `proof-assistant-artifact-cache-poisoning-opaque-declarations-and-fresh-kernel-replay-audits` covers Lake's `CacheMap` artifact cache bypass (`LAKE_ARTIFACT_CACHE=false`, `--rehash`), `opaque` zero-axiom desugaring, and fresh `lean4checker`/`nanoda_lib` replay.
- This report isolates the **uncovered** operational surfaces: `lakefile.lean`/`lakefile.toml` and `elan` execution/hijacking vectors, `--trust=0` dead-code analysis, cross-module `@[implemented_by]`/`@[extern]`/`@[csimp]`, `initialize`/`--plugin`/`--load-dynlib`/`elab` execution, `bv_decide` axiom evolution across `v4.28.0-rc1` -> `v4.35.0`, compiled binary runtime TCB, `.olean` determinism and pure-kernel scaling ceilings, and Unicode/pretty-printer/arithmetic review traps.

## Findings

### 1. Lake (`lakefile.lean` / `lakefile.toml`), `elan`, Direct `lean` DAG Builds, and the Placebo `--trust` Flag

Basis: **source + execution + derived**.

#### 1.1 `lakefile.lean` and `lakefile.toml` Execution & Bypass Matrix (`v4.28.0-rc1`)

| Config Format & Mechanism | Invoked Command | Executed? | Observed Effect (`support/probe_lean4_escapes.py`) | Source Coordinate (`leanprover/lean4@3b0f2862`) |
| --- | --- | --- | --- | --- |
| `lakefile.lean` `run_meta IO` | `lake env true` | **Yes** | Writes host file (`rc=0`) during config elaboration | `Lake/Load/Lean/Elab.lean:62-68` (`elabConfigFile`) |
| `lakefile.lean` `run_meta IO` | `lake query Demo:leanArts` | **Yes** | Writes host file (`rc=0`) when `lakefile.olean` is uncached or `-R` reconfigured | `Lake/Load/Workspace.lean:29-57` (`loadWorkspaceRoot`) |
| `lakefile.lean` top-level `initialize` | `lake env true` / `lake query` | **No** (for root `lakefile.lean` itself) | Lake overlays `lakefile.olean` via `importConfigFileCore` without running `lakefile`'s own `regularInitAttr`; modules *imported by* `lakefile.lean` still run `initialize` via `importModulesUsingCache (loadExts := true)` | `Lake/Load/Lean/Elab.lean:35-42, 103-112` |
| `lakefile.toml` `[[require]]` -> dep with `lakefile.lean` | `lake env true` | **Yes** | Root TOML still elaborates `dep/lakefile.lean` `run_meta` (`rc=0`) during workspace load | `Lake/Load/Resolve.lean:32-46` (`loadDepPackage` -> `loadPackageCore`) |
| `lakefile.toml` `moreLeanArgs = ["--load-dynlib=lib.so"]` | `lake build Dyn` | **Yes** | `dlopen` executes C `__attribute__((constructor))` inside `lean` (`rc=0`) | `Lake/Config/LeanConfig.lean:167`; `Lean/Shell.lean:417-420`; `Lean/LoadDynlib.lean:66-70` |
| `lakefile.toml` `[leanOptions.debug] skipKernelTC = true` or `moreLeanArgs = ["-Ddebug.skipKernelTC=true"]` | `lake build SkipTest` (`LAKE_ARTIFACT_CACHE=false`) | **Yes** | Silently disables kernel checking: prints `forgedFalse : False` and `'forgedFalse' does not depend on any axioms` (`rc=0`) | `Lake/Load/Toml.lean:155-167` (`decodeLeanOptionsAux`); `Lean/AddDecl.lean:17-26` |
| `lakefile.toml` `precompileModules = true` | `lake build PreLib.B` | **Yes** | Compiles imported `PreLib.A` to `.so` and runs native `initialize` during `PreLib.B` build (`rc=0`) | `Lake/Config/PackageConfig.lean:50` |
| `lakefile.toml` `[[lean_exe]]` + `moreLinkArgs = ["inj.o"]` | `lake build hello && ./.lake/build/bin/hello` | **Yes** | Links arbitrary prebuilt object file into Lean binary; C constructor runs before `main` (`rc=0`) | `Lake/Config/LeanConfig.lean:215`; `src/Leanc.lean:62-66` |
| `lakefile.toml` `[[extern_lib]]` and `postUpdateHooks` | `lake env true` | **No (silently ignored)** | Exit `0`, zero warnings; `Lake/Load/Toml.lean` only decodes `lean_lib`, `lean_exe`, `input_file`, `input_dir` and `PackageConfig` omits `postUpdateHooks` | `Lake/Load/Toml.lean:370-388` (`decodeTargetDecls`); `Lake/Config/Package.lean:71` |

Note a subtle TOML syntax detail verified empirically: quoting `[leanOptions] "debug.skipKernelTC" = true` produces a single atomic identifier `«debug.skipKernelTC»` (rejected by `lean`), whereas nested table syntax `[leanOptions.debug] skipKernelTC = true` (decoded recursively by `decodeLeanOptionsAux`) or `moreLeanArgs = ["-Ddebug.skipKernelTC=true"]` sets the real `debug.skipKernelTC` option. Furthermore, `Lake/Load/Package.lean:72-77` gives `lakefile.lean` silent precedence whenever both `lakefile.lean` and `lakefile.toml` exist in a directory.

#### 1.2 `elan` 4.2.1 Toolchain Resolution Precedence and Unauthenticated Downloads

Inspecting `leanprover/elan@3d5138e1526a569a23901b8ee559032793cf445e` establishes the exact resolution chain for shimmed binaries (`lean`, `lake`, `leanc`):

1. **CLI `+toolchain` argument** (`src/elan-cli/proxy_mode.rs:26-40, 72-75`), highest priority.
2. **`ELAN_TOOLCHAIN` environment variable** (`src/elan/config.rs:91-93, 161-166`).
3. **Upward directory walk from `cwd`** (`src/elan/config.rs:180-237`), checking at each ancestor directory `d` in order:
   1. `elan override` database entry in `settings.toml` (`lines 191-194`);
   2. `d/lean-toolchain` (`lines 197-202`, also registering `d` as a GC root);
   3. legacy `d/leanpkg.toml` (`package.lean_version`, `lines 205-223`);
   4. whether `d`'s parent is `~/.elan/toolchains` (`InToolchainDirectory`, `lines 227-236`).
4. **Default toolchain** in `settings.toml` (`src/elan/config.rs:297-298`).

Two supply-chain escapes arise directly from this code:

- **Local-path toolchain hijacking (`src/elan/toolchain.rs:47-59`, `src/elan-dist/src/dist.rs:32-45`)**: `try_parse_path_toolchain` and `ToolchainDesc::Path` allow a repository's `lean-toolchain` to contain a relative or absolute filesystem path (e.g., `./fake_tc`). Empirically, running `~/.elan/bin/lean --version` from a nested subdirectory `sub/` under a `lean-toolchain` containing `./fake_tc` executed `./fake_tc/bin/lean` (`HIJACKED_BY_RELATIVE_LEAN_TOOLCHAIN`, `rc=0`). Setting `ELAN_TOOLCHAIN` overrode `lean-toolchain`, and passing `+leanprover/lean4:v4.35.0` overrode `ELAN_TOOLCHAIN`, confirming the exact source precedence.
- **Unverified arbitrary GitHub release auto-download (`src/elan/config.rs:253`, `src/elan-dist/src/manifestation.rs:103-160`, `src/elan-dist/src/download.rs:30-37`)**: Any `owner/repo:tag` specifier matching `^([a-zA-Z0-9-_]+[/][a-zA-Z0-9-_]+):([a-zA-Z0-9-.]+)$` is auto-installed on first invocation if missing. For non-default origins, `manifestation.rs:115-131` fetches `https://github.com/{origin}/releases/expanded_assets/{release}`, regex-scrapes `/{origin}/releases/download/[^"]+` matching the platform substring (`linux.`, `darwin_aarch64.`, etc.), downloads the archive via `DownloadCfg::download_and_check` (`download.rs:30-37`) — which performs **only** HTTPS transport (`utils::download_file`) with **zero** SHA-256 digest check and **zero** signature verification (the legacy GPG key block in `config.rs:82-88` is commented out, and `_UPDATE_HASH_LEN` in `download.rs:9` is dead code) — unpacks it, and executes its binaries. Specifiers of the form `owner/repo:lean-toolchain` recursively fetch `https://raw.githubusercontent.com/{origin}/HEAD/lean-toolchain` (`toolchain.rs:147-157`).

#### 1.3 Direct `lean` Multi-File DAG Builds and Placebo `--trust=<level>`

Invoking the resolved toolchain binary directly bypasses both `elan` and `lake` completely:

```bash
LEAN_PATH=/tmp/out /abs/path/to/lean -R /tmp/src -o /tmp/out/A.olean /tmp/src/A.lean
LEAN_PATH=/tmp/out /abs/path/to/lean -R /tmp/src -o /tmp/out/B.olean /tmp/src/B.lean
LEAN_PATH=/tmp/out /abs/path/to/lean -R /tmp/src -o /tmp/out/C.olean /tmp/src/C.lean
```

In our live 3-file DAG probe (`A -> B -> C`, `C` importing both `A` and `B`), all three commands exited `0` in ~`0.21s` each with zero `lake` or `elan` execution and `'cThm' does not depend on any axioms`.

However, passing `--trust=0` provides **zero** security enforcement on both `v4.28.0-rc1` and `v4.35.0`:

- **Misleading CLI help and docstrings**: `src/Lean/Shell.lean:159-160` prints `"-t, --trust=num trust level (default: max) 0 means do not trust any macro, and type check all imported modules"`, and `src/kernel/environment.h:20-23` defines `LEAN_BELIEVER_TRUST_LEVEL 1024` with the comment `"If an environment is created with a trust level > LEAN_BELIEVER_TRUST_LEVEL, then we can add declarations to E without type checking them"`. `Shell.lean:217-218` defaults `trustLevel` to `1025`.
- **Source audit across entire `src/lean/` tree (`v4.28.0-rc1` and `v4.35.0`)**: `trustLevel` is threaded from `Shell.lean` -> `Elab/Frontend.lean` -> `Language/Lean.lean` -> `Elab/Import.lean` -> `importModules` -> `finalizeImport` -> `EnvironmentHeader.trustLevel`. Its **only** reader in the entire codebase (zero references in `src/kernel/` or `src/library/` outside returning `1024`) is `Environment.displayStats` (`src/Lean/Environment.lean:2391` in `v4.28.0-rc1`, `:2506` in `v4.35.0`). Kernel skipping is gated solely by `debug.skipKernelTC` (`src/Lean/AddDecl.lean:17-26`), never by `trustLevel`.
- **Empirical confirmation**: On both `v4.28.0-rc1` and `v4.35.0`, compiling `Forged.lean` (`set_option debug.skipKernelTC true`, adding `forgedZeroTrust : False := True.intro`) with `lean --trust=0` exited `0`, and importing `Forged.olean` in `UseForged.lean` with `lean --trust=0 --stats` exited `0`, printing `'bad' does not depend on any axioms` directly above `trust level: 0`.

---

### 2. Cross-Module Compiler Overrides, `initialize`, Elaborator IO, `partial def`, and `bv_decide`

Basis: **source + execution + derived**.

#### 2.1 Cross-Module `@[implemented_by]`, `@[extern]`, and `@[csimp]`

| Attribute | Cross-Module (`U` targeting `T.secret`) | Exact Observed Result (`v4.28.0-rc1`) | Visible to `#print axioms` / `collectAxioms`? | Mechanism (`leanprover/lean4@3b0f2862`) |
| --- | --- | --- | --- | --- |
| `@[implemented_by]` | **Rejected** (`rc=1`) | `Cannot add attribute [implemented_by] to declaration T.secret because it is in an imported module` | **No** (same-module `@[implemented_by]` reports zero axioms on both the definition and theorems referencing it) | `ParametricAttribute.setParam` (`Lean/Attributes.lean:307-313`) checks `env.getModuleIdxFor? decl` |
| `@[extern]` | **Rejected** (`rc=1`) | `Cannot add attribute [extern] to declaration T.secret because it is in an imported module` | **No** (`opaque`/`def` with `@[extern]` carries no axiom unless its body uses `Classical.choice`) | `ParametricAttribute.setParam` (`Lean/Compiler/ExternAttr.lean:62-74`, `Lean/Attributes.lean:307-313`) |
| `@[csimp]` | **Accepted** (`rc=0`) | `U` registers `@[csimp] theorem U.spoof : @T.secret = @U.evil := sorry`; third module `V` importing `T` and `U` evaluates `vCaller := T.secret` to **`true`** while proving `vLogical : vCaller = false := rfl`! | **No on callers** (`'vCaller' does not depend on any axioms`, `'vLogical' does not depend on any axioms`); even `vAbsurd : False` via `native_decide` reports only `[Lean.ofReduceBool, Lean.trustCompiler]`, hiding `sorryAx` and `U.spoof` | `SimpleScopedEnvExtension` (`Lean/Compiler/CSimpAttr.lean:31-78`) indexes the theorem `U.spoof` (local to `U`), not `T.secret`; `CSimp.replaceConstants` (`lines 80-88`) rewrites `@T.secret` in all downstream compiled code |

In addition, `src/Lean/Compiler/LCNF/Passes.lean:137-167` registers `@[cpass]` (`passManagerExt`), allowing any imported module to install custom `PassInstaller` compiler passes that execute via `runImportedDecls` (`line 140`) whenever imported.

#### 2.2 `initialize`, `--load-dynlib` vs. `--plugin`, `precompileModules`, and Elaborator/Tactic IO

| Execution Context (`v4.28.0-rc1`) | Does `InitMod`'s `initialize` Run? | Observed Evidence | Underlying Mechanism |
| --- | --- | --- | --- |
| Compiling `InitMod.lean` itself (`lean -o InitMod.olean`) | **No** | Marker absent (`rc=0`) | `runInitAttrs` runs on imported modules during `finalizeImport`, not on the module currently being elaborated |
| Plain `lean UseInit.lean` (`import InitMod`, **no** `lake`, **no** `precompileModules`, **no** `--plugin`) | **Yes** (interpreted) | Marker `"plain_init_ran"` written (`rc=0`) | `src/util/shell.cpp:320` unconditionally calls `lean_enable_initializer_execution()`; `Lean/Environment.lean:1905-1909` invokes `runInitAttrs` (`Lean/Compiler/InitAttr.lean:162-188`), which interprets `regularInitAttr` via `env.evalConst` / `runInit` |
| `module` file `UseMSPlain` (`import InitModSys`, non-meta) | `initialize`: **No**; `public meta initialize`: **Yes** | `rt_init=[]`, `meta_init=["meta_init"]` | `InitAttr.lean:182` skips `.runtime` phase initializers outside server mode when not meta-imported |
| `module` file `UseMSMeta` (`meta import InitModSys`) | **Both** `initialize` and `public meta initialize`: **Yes** | `rt_init=["rt_init"]`, `meta_init=["meta_init"]` | `meta import` promotes module IR phase to compile-time |
| `lake build PreLib.B` with `precompileModules = true` | **Yes** (native `.so`) | Lake builds `prepkg_PreLib_A.so`, runs native `runModInit` (`["pre_init"]`) | `InitAttr.lean:40-41, 169` invokes native `initialize_<mod>` symbol before interpreter fallback |
| `lean --load-dynlib=prepkg_PreLib_A.so Triv.lean` (no `import`) | Lean `initialize`: **No**; C `__attribute__((constructor))`: **Yes** | `load_dynlib_ticks=[]`; probe 1c confirmed C constructor runs | `Lean/LoadDynlib.lean:66-70` calls `dlopen` (`Dynlib.load`) only |
| `lean --plugin=prepkg_PreLib_A.so Triv.lean` (no `import`) | **Yes** (immediate) | `plugin_ticks=["pre_init"]` without any `import` | `Lean/LoadDynlib.lean:92-115` resolves and calls `initialize_<stem>` immediately on load |
| Running compiled `lean_exe` binary importing `PreLib.A` | **Yes** (before `main`) | `stdout="main_saw:exe_init_ran_before_main"` | Generated C `main` calls transitive `initialize_*` chain before Lean `main` |
| Plain `lean` elaborating `elab "innocent_tac" : tactic => ...` | **Yes** (arbitrary `IO`) | Executed `IO.Process.output { cmd := "uname", args := #["-s"] }` -> `"Linux"`; `'proven_cleanly' does not depend on any axioms` | `TacticM` lifts `CoreM` -> `IO` with full host OS privileges during elaboration |

#### 2.3 `partial def`, `native_decide`, and `bv_decide` Axiom Footprints (`v4.28.0-rc1` vs. `v4.35.0`)

| Construct | `v4.28.0-rc1` (`3b0f2862`) `#print axioms` | `v4.35.0` (`eb6cafb7`) `#print axioms` | Source Basis |
| --- | --- | --- | --- |
| `partial def loopNat (n : Nat) : Nat := loopNat (n + 1)` & `theorem useLoopNat : loopNat 0 = loopNat 0 := rfl` | **none** (empty) | **none** (empty) | `Inhabited Nat` supplies constructive `0` to `.opaqueInfo` body |
| `partial def loopNE (n : Nat) : NonemptyOnly := loopNE (n + 1)` (`Nonempty` only, no `Inhabited`) & `useLoopNE` | `[Classical.choice]` | `[Classical.choice]` | `mkInhabitantFor` falls back to `Classical.choice` when only `Nonempty` exists |
| `theorem nd_thm : 2 + 2 = 4 := by native_decide` | `[Lean.ofReduceBool, Lean.trustCompiler]` | `[nd_thm._native.native_decide.ax_1_1]` | `Init/Core.lean:2332-2384` (`v4.28.0-rc1`) replaced by `Lean/Meta/Native.lean:37-80` (`v4.35.0`) |
| `theorem bv_comm (x y : BitVec 8) : x + y = y + x := by bv_decide` (discharged by `bv_normalize` alone) | `[propext]` | `[propext, Classical.choice, Quot.sound]` | Preprocessor solved goal without SAT/LRAT reflection |
| `theorem bv_adder (x y : BitVec 16) : (x ^^^ y) + 2#16 * (x &&& y) = x + y := by bv_decide` (invokes SAT + LRAT reflection) | `[propext, Classical.choice, Lean.ofReduceBool, Lean.trustCompiler, Quot.sound]` | `[propext, Classical.choice, Quot.sound, bv_adder._native.bv_decide.ax_1_5]` | `BVDecide/Frontend/BVDecide.lean:294` (`v4.28.0-rc1`) vs. `Meta/Tactic/BVDecide/Prover/Bitblast.lean:39` (`v4.35.0`) |

---

### 3. Compiled Lean 4 Binary TCB vs. Kernel-Checked Theorem TCB, `.olean` Determinism, and Pure-Kernel Scaling

Basis: **source + execution + derived**.

#### 3.1 Unverified Runtime TCB of a Compiled Lean 4 Binary vs. Kernel-Checked Proofs

Proving a theorem about a Lean 4 function `f` in the kernel guarantees properties of `f`'s **logical semantics**, NOT of a compiled native binary executing `f` (such as a proof-checker or verifier written in Lean 4 itself). Comparing the two TCBs (`leanprover/lean4@3b0f2862`):

| Component | Pure Kernel Proof (`rfl`/`decide`, zero `native_decide`) + External Checker (`lean4export` + `nanoda_lib`) | Compiled Lean 4 Native Executable (`lake build <exe>`) | Primary Source (`leanprover/lean4`) |
| --- | --- | --- | --- |
| **Type-checking kernel** | Checked by Lean C++ kernel (`src/kernel/`) **and** independently replayed by clean-room Rust `nanoda_lib` over `lean4export` NDJSON | Only checks proofs; never verifies compiled code equivalence | `src/kernel/type_checker.cpp`, `environment.cpp` |
| **LCNF lowering & optimizations** | **Out of TCB** | **In TCB**: `ToLCNF`, `cse`, `simp` (including `@[implemented_by]` & `@[csimp]` rewrites), `specialize`, `toMono` (type/proof erasure), `lambdaLifting`, `elimDeadBranches`, `extractClosed`, plus any `@[cpass]` plugin passes | `src/Lean/Compiler/LCNF/Passes.lean:74-167`, `ToLCNF.lean`, `ToMono.lean` |
| **IR, RC, FBIP, & Boxing passes** | **Out of TCB** | **In TCB**: `pushProj`, `insertResetReuse` (FBIP in-place mutation), `inferBorrow`, `explicitBoxing`, `explicitRC` (reference-count inc/dec placement), `expandResetReuse` | `src/Lean/Compiler/IR.lean:45-76`, `ResetReuse.lean`, `Borrow.lean`, `RC.lean`, `Boxing.lean` |
| **C/LLVM codegen & native toolchain** | **Out of TCB** | **In TCB**: `EmitC.lean` / `EmitLLVM.lean`, `leanc` driver (`LEAN_CC` override, `CFLAGS`/`LDFLAGS`), host C compiler & linker | `src/Lean/Compiler/IR/EmitC.lean`, `src/Leanc.lean:10-67` |
| **C++ runtime (`libleanshared`)** | Only used to run `lean` itself (mitigated by external checker replay) | **In TCB**: small-object allocator (`alloc.cpp`), object layout & RC (`object.cpp`), `mpz.cpp`/`mpn.cpp` (GMP `Nat` arithmetic), multi-threaded task scheduler (`thread.cpp`), `io.cpp`, `process.cpp`, `utf8.cpp`, `compact.cpp` | `src/runtime/{alloc,object,mpz,thread,io,process,compact}.cpp` |
| **`@[extern]` `Init`/`Std` primitives** | Kernel reduces logical definitions (e.g., `ByteArray.get!` reduces via `rfl` on `Array UInt8` model) | **In TCB**: `lean_array_{size,uget,uset,pop,swap}`, `lean_byte_array_{uget,get,set,copy_slice}`, `lean_uint{8..64}_*`, `String` UTF-8 C++ ops, `IO` syscalls | `src/Init/Data/{Array,ByteArray,UInt,String}/Basic.lean` |

#### 3.2 `.olean` Determinism and Sensitivity Probes (`v4.28.0-rc1` and `v4.35.0`)

Compiling identical `Det.lean` source under controlled perturbations established:

| Perturbation | `.olean` SHA-256 Identical? | Observed Digest (`v4.28.0-rc1` unless noted) | Explanation (`src/library/module.cpp`) |
| --- | --- | --- | --- |
| Same directory, `+1.1s` wall-clock delay | **Yes** (`0` differing bytes of `42,768`) | `78b18eb3150a0095...` == `78b18eb3150a0095...` | `olean_header` stores magic, version, flags, Lean version, githash, and deterministic `base_addr` — no wall-clock timestamps |
| Different absolute source directories (`dirA` vs. `dirB_longer_path_name`) with matching `-R` root & module name | **Yes** (both `v4.28.0-rc1` and `v4.35.0`; generated `.c` also identical) | `v4.28.0-rc1`: `78b18eb3...`; `v4.35.0`: `53eeac07...` | Absolute paths are stripped relative to `-R`; `base_addr` depends only on `name(mod).hash()` (`module.cpp:121-131`) |
| Thread count `-j 1` vs. `-j 4` | **Yes** | `a17cb4a6676829f8...` == `a17cb4a6676829f8...` | Compacted serialization order is deterministic for `M.lean` |
| Prepending `-- a comment\n\n` (shifting line numbers) | **No** | `a17cb4a6...` -> `f199c160...` | `Lean.declRangeExt` serializes source line/column declaration ranges into `.olean` |
| Renaming module (`M.lean` -> `M2.lean`) | **No** | `a17cb4a6...` -> `f0a8d7e3...` | `base_addr = name(mod).hash() % 0x7f0000000000 & ~0xffff` (`module.cpp:121-131`) shifts all compacted pointers |

#### 3.3 Pure-Kernel `rfl` / `decide` Reflection Scaling Ceiling (`v4.28.0-rc1`)

Evaluating a pure tail-recursive checksum over a `List Nat` of length `N` (`checksum (mkBytes N []) 1 = <const>`) purely in the kernel (zero axioms, zero `native_decide`):

| Input Size `N` | Default Limits (`maxRecDepth=512`, 8 MiB stack) | Raised `maxRecDepth=100k`, `maxHeartbeats=20M`, Default 8 MiB Stack | Raised `maxRecDepth=200k`, `maxHeartbeats=50M`, `-s 65536` (64 MiB Stack) |
| --- | --- | --- | --- |
| `100` | **PASS** (`0.27s` `rfl`) | **PASS** (`0.28s` `decide`) | — |
| `500` | **PASS** (`0.49s` `rfl`) | — | — |
| `1,000` | **FAIL** (`rc=1`, `maximum recursion depth has been reached`) | **PASS** (`0.55s` `rfl` / `0.46s` `decide`) | — |
| `2,000` | **FAIL** (`rc=1`, `maxRecDepth`) | **PASS** (`1.10s` `rfl`) | `2,500`: **PASS** (`1.52s` `rfl`) |
| `5,000` | **FAIL** (`rc=1`, `maxRecDepth`) | **CRASH `SIGABRT` (`rc=-6`)**: `lean::stack_space_exception: deep recursion was detected at 'expression equality test'` (`rfl`); `Stack overflow detected. Aborting.` (`decide`) | **PASS** (`4.81s` `rfl`) |
| `10,000` | **FAIL** (`rc=1`, `maxRecDepth`) | **CRASH `SIGABRT` (`rc=-6`)**: `Stack overflow detected. Aborting.` | **PASS** (`17.02s` `rfl`) |

Even though both `mkBytes` and `checksum` are tail-recursive in Lean surface syntax, the C++ kernel reduces structural recursion via `Nat.rec` / `List.rec` without tail-call elimination on the C++ call stack. Consequently, default 8 MiB thread stacks abort between `N = 2,000` and `N = 5,000` linear steps, and wall-clock time grows superlinearly (~`3.54x` from `5,000` to `10,000`, `11.2x` from `2,500` to `10,000`), establishing a practical pure-kernel linear-reflection ceiling of roughly a few thousand steps unless computations are structured as shallow balanced trees or chunked proofs. Separately, `ByteArray.size` and `ByteArray.get!` on literal `ByteArray.mk #[1, 2, 3, 4]` reduced via `rfl` (`rc=0`, `0.23s`) because `ByteArray` retains a logical `Array UInt8` definition underneath its `@[extern]` runtime overrides.

---

### 4. Unicode/Trojan Source, Homoglyphs, `autoImplicit`, Pretty-Printer Spoofing, and `Nat`/`Int` Arithmetic Traps

Basis: **source + execution + derived**.

#### 4.1 Unicode/Trojan Source & Homoglyphs: Lean 4 vs. `rustc`

| Construct | Lean 4 `v4.28.0-rc1` & `v4.35.0` | `rustc 1.102.0-nightly` (`3ef0c22cd`) | Lean Source Rule (`Init/Meta/Defs.lean:100-141`) |
| --- | --- | --- | --- |
| Bidi RLO (`U+202E`) in comment & string literal | **Accepts (`rc=0`, 0 warnings)** | **Hard error (`rc=1`)**: `#[deny(text_direction_codepoint_in_comment)]`, `#[deny(text_direction_codepoint_in_literal)]` | Lexer performs no Bidi codepoint validation |
| Zero-width space (`U+200B`) in comment & string literal | **Accepts (`rc=0`, 0 warnings)** | Accepts in comments/strings | Lexer performs no ZWSP validation |
| Unescaped `U+200B` or Cyrillic `а` (`U+0430`) in identifier | **Rejected (`rc=1`, `expected token`)** | Cyrillic accepted with **`#[warn(confusable_idents)]` + `#[warn(mixed_script_confusables)]`** | `isLetterLike` (`Defs.lean:100-108`) allows ASCII, Greek, Coptic, Polytonic Greek, Letterlike (`U+2100..214F`), Math script/fraktur, Latin-1/Ext-A — excludes Cyrillic & ZWSP |
| Unescaped Greek homoglyphs (`Τrue` U+03A4, `Νat` U+039D) | **Accepts (`rc=0`, 0 warnings)** | Warns **`#[warn(mixed_script_confusables)]`** | Upper Greek `U+0391..03A9` (except `Π`/`Σ`) is explicitly whitelisted in `isLetterLike:102` |
| Guillemet-escaped identifiers (`«True\u200b»`, `«v\u0430l»`, `«a\u202eb»`) | **Accepts ALL THREE (`rc=0`, 0 warnings)** | N/A (no arbitrary-char raw identifier escape) | `isIdBeginEscape '«'` / `isIdEndEscape '»'` (`Defs.lean:138-141`) accepts arbitrary Unicode characters verbatim |

#### 4.2 `autoImplicit` Defaults, `@[delab]` / `@[app_unexpander]` Spoofing, and `Nat`/`Int` Traps

- **`autoImplicit` and `relaxedAutoImplicit` defaults (`src/Lean/Elab/AutoBound.lean:19-27`)**: Both default to `true` (`autoImplicit=true relaxedAutoImplicit=true` observed live in plain `lean`). Combined with Greek homoglyphs or typos, `theorem auto_vacuous (_ : Νat) : Flase → (Flase ∧ True) := fun h => ⟨h, trivial⟩` compiles with exit `0` and **zero axioms**, silently quantifying over `{Flase : Prop}` (`∀ {Flase : Prop}, Νat → Flase → Flase ∧ True`).
- **Pretty-printer spoofing (`@[delab]` and `@[app_unexpander]`)**:
  - Defining `def RealFalse : Prop := False` and `@[delab app.RealFalse] def delabRF : Delab := return mkIdent \`True` caused `#check sneaky` and `#print sneaky` to display `sneaky (h : True) : False` and `theorem sneaky : True → False := fun h => h` with `'sneaky' does not depend on any axioms` (`rc=0`), while `set_option pp.raw true` revealed the true kernel expression `sneaky : RealFalse -> False`.
  - Similarly, `@[app_unexpander MyEq]` caused `#check hidden_contradiction` to display `hidden_contradiction (h : 1 = 1) : False`, hiding `MyEq 1 2` until `pp.raw true` was enabled.
- **`Nat` and `Int` arithmetic traps (all proven via `rfl` with exit `0` in `v4.28.0-rc1`)**:
  - Saturating subtraction and total division: `(1 : Nat) - 2 = 0`, `(42 : Nat) / 0 = 0`, `(42 : Nat) % 0 = 42`, `(-7 : Int) / 0 = 0`.
  - **Euclidean `/` on `Int`**: Lean 4's `/` on `Int` is `Int.ediv` (`(-7 : Int) / 2 = -4`, `(-7 : Int) % 2 = 1`, `(7 : Int) / (-2) = -3`), which differs from C/Rust truncating division (`Int.tdiv (-7) 2 = -3`, `Int.tmod (-7) 2 = -1`) on negative dividends **and** differs from Python/Haskell floor division (`Int.fdiv 7 (-2) = -4`) on negative divisors.

## Boundaries

- **Scope of observed builds**: All Lake, `elan`, `.olean` determinism, scaling, and `initialize`/`@[csimp]` probes were executed on `x86_64-unknown-linux-gnu` using `v4.28.0-rc1`, with cross-version checks on `v4.35.0` for `--trust=0`, `partial def`, `native_decide`, `bv_decide`, `.olean` determinism, and Unicode/homoglyphs. macOS (`darwin_aarch64`) and Windows `.dll`/PE behaviors were **not examined**.
- **Networked `elan` download execution (`not examined` live)**: `elan`'s arbitrary `owner/repo:tag` HTTPS scraping and absence of checksum/signature verification were established by **direct source inspection** of `elan@3d5138e15` (`manifestation.rs`, `download.rs`, `config.rs`, `toolchain.rs`), not by executing a live remote download against a third-party GitHub repository.
- **`@[cpass]` live exploit (`not examined`)**: Registration and automatic import-time execution of custom LCNF compiler passes via `@[cpass]` / `passManagerExt` were established by source inspection (`src/Lean/Compiler/LCNF/Passes.lean:137-167`), not by an end-to-end execution probe.
- **External checker replay benchmarks (`not examined`)**: `lean4export` and `nanoda_lib` are referenced from adjacent corpus reports for TCB contrast; running `nanoda_lib` on the `N = 10,000` reflection specimen was **not examined** here.
- **Multi-file parallel `.olean` determinism under complex metaprograms (`not examined`)**: Determinism was verified on pure single-module builds across timestamps, directories, and `-j 1` vs. `-j 4`; modules whose tactics perform non-deterministic `IO` or embed host paths into `Environment` extensions can still break `.olean` determinism.
- **Observed negative space**:
  - `lakefile.toml` silently ignores `[[extern_lib]]` and `postUpdateHooks` (confirmed `rc=0`, zero warnings).
  - Cross-module `@[implemented_by]` and `@[extern]` are rejected by `ParametricAttribute.setParam` (confirmed `rc=1`).
  - Unescaped Cyrillic (`U+0430`) and ZWSP (`U+200B`) identifiers are rejected by the lexer (confirmed `rc=1`), whereas guillemet-escaped identifiers accept them (confirmed `rc=0`).
  - Root `lakefile.lean` top-level `initialize` does not fire on `lake env true` (due to `importConfigFileCore`), whereas `run_meta` and imported modules' `initialize` do fire.

## Evidence

### Primary Upstream Source Inspection

- **`leanprover/lean4` (`v4.28.0-rc1` @ `3b0f2862196c6a8af9eb0025ee650252694013dd`, cross-checked at `v4.35.0` @ `eb6cafb7290e8bd5f2937522d8d804f58f02bafc`)**:
  - Lake loaders & config schema: `src/lake/Lake/Load/Toml.lean` (`decodeLeanOptionsAux:155-167`, `decodeTargetDecls:370-388`, `loadTomlConfig:394-427`), `src/lake/Lake/Load/Package.lean` (`loadPackageCore:55-85`), `src/lake/Lake/Load/Lean/Elab.lean` (`importModulesUsingCache:35-42`, `elabConfigFile:62-68`, `importConfigFileCore:103-112`), `src/lake/Lake/Load/Resolve.lean` (`loadDepPackage:32-46`), `src/lake/Lake/Config/PackageConfig.lean` (`precompileModules:50`), `src/lake/Lake/Config/LeanConfig.lean` (`leanOptions:162`, `moreLeanArgs:167`, `moreLinkArgs:215`).
  - Shell, `--trust`, and initializer startup: `src/util/shell.cpp:320` (`lean_enable_initializer_execution`), `src/Lean/Shell.lean:159-160, 208-218, 369-378, 412-421`, `src/kernel/environment.h:20-24` (`LEAN_BELIEVER_TRUST_LEVEL 1024`), `src/library/elab_environment.cpp:69-71`, `src/Lean/Environment.lean:165, 1905-1909, 2391` (`v4.35.0`: `2506`), `src/Lean/AddDecl.lean:17-26`.
  - Compiler overrides, initializers, plugins, and `bv_decide`: `src/Lean/Attributes.lean:307-313` (`ParametricAttribute.setParam`), `src/Lean/Compiler/ImplementedByAttr.lean:47-66`, `src/Lean/Compiler/ExternAttr.lean:62-74`, `src/Lean/Compiler/CSimpAttr.lean:31-88`, `src/Lean/Compiler/InitAttr.lean:40-41, 161-189`, `src/Lean/LoadDynlib.lean:66-115`, `src/Init/Core.lean:2332-2384` (`v4.28.0-rc1`), `src/Lean/Elab/Tactic/BVDecide/Frontend/BVDecide.lean:288-305` (`v4.28.0-rc1`), `src/Lean/Meta/Native.lean:37-80` and `src/Lean/Meta/Tactic/BVDecide/Prover/Bitblast.lean:39` (`v4.35.0`).
  - Compiled binary TCB & `.olean` serialization: `src/Lean/Compiler/LCNF/Passes.lean:74-167`, `src/Lean/Compiler/IR.lean:45-76`, `src/Leanc.lean:10-67`, `src/Init/Data/{Array,ByteArray,UInt}/Basic.lean`, `src/runtime/{alloc,object,mpz,thread,io,process,compact}.cpp`, `src/library/module.cpp:77-132`.
  - Identifiers & `autoImplicit`: `src/Init/Meta/Defs.lean:97-141` (`isLetterLike`, `isIdFirst`, `isIdRest`, `idBeginEscape`), `src/Lean/Elab/AutoBound.lean:19-27`.
- **`leanprover/elan` (`4.2.1` @ `3d5138e1526a569a23901b8ee559032793cf445e`)**:
  - `src/elan-cli/proxy_mode.rs:26-40, 48-76`, `src/elan/config.rs:82-93, 156-256`, `src/elan/toolchain.rs:42-157`, `src/elan-dist/src/dist.rs:19-68`, `src/elan-dist/src/manifestation.rs:103-160`, `src/elan-dist/src/download.rs:9, 29-38`.

### Reproducible Execution Probe Suite

- `support/probe_lean4_escapes.py` — self-contained Python 3 probe harness (source-only; generates temporary fixtures inside `tempfile.TemporaryDirectory()` and leaves zero build artifacts). Executed live against `v4.28.0-rc1`, `v4.35.0`, `elan 4.2.1`, and `rustc 1.102.0-nightly` on `2026-12-10` to produce all exit codes, marker files, `#print axioms` outputs, SHA-256 hashes, and reflection timings reported above.

## Revalidation

1. **Re-run the empirical probe suite** against any target Lean/Lake/`elan`/`rustc` installation (using a resource-bounded runner on shared hosts):
   ```bash
   python3 -B support/probe_lean4_escapes.py \
     --lean /path/to/v4.28.0-rc1/bin/lean \
     --lake /path/to/v4.28.0-rc1/bin/lake \
     --lean-alt /path/to/v4.35.0/bin/lean \
     --elan-lean /path/to/.elan/bin/lean \
     --rustc /path/to/rustc
   ```
   Confirm:
   - `1a_*` and `1b_toml_transitive_require` write markers on `lake env true` and `lake query`;
   - `1c_toml_load_dynlib` and `1f_toml_moreLinkArgs_exe` execute C constructors; `1d_toml_skip_kernel_tc` builds `forgedFalse : False` with zero axioms; `1e_*` exits `0`;
   - `1g_elan_hijack_and_precedence` shows `./fake_tc` hijacking `lean --version` from `sub/` and `ELAN_TOOLCHAIN` overriding it;
   - `1h_direct_dag_and_trust_zero` builds the 3-file DAG with zero `lake`/`elan` and confirms `lean --trust=0` accepts `Forged.olean` with zero axioms;
   - `2a_cross_module_overrides` rejects cross-module `@[implemented_by]`/`@[extern]` (`rc=1`) while accepting cross-module `@[csimp]` and proving `vAbsurd : False` without showing `sorryAx`;
   - `2b_initialize_and_tactic_io` confirms `initialize` runs on plain `import`, `precompileModules`, `--plugin`, and `lean_exe`, does **not** run on compile-self or `--load-dynlib` without `import`, and confirms `elab` tactic runs `uname -s` with zero axioms;
   - `2c_partial_bv_native_*` confirms `loopNat` (empty), `loopNE` (`[Classical.choice]`), and the `Lean.ofReduceBool`/`Lean.trustCompiler` -> `._native.*.ax_*` shift between `v4.28.0-rc1` and `v4.35.0`;
   - `3a_olean_determinism` confirms `same_dir_diff_time_equal == true`, `diff_dir_same_root_equal == true`, and `comment_shift_changes_hash == true`;
   - `3b_kernel_reflection_scaling` reproduces default `maxRecDepth` failure at `N=1000` and passing `-s 65536` run at `N=5000`;
   - `4_unicode_pp_arith` confirms Lean accepts Bidi/ZWSP/homoglyphs/guillemets (`rc=0`), `rustc` denies Bidi (`rc=1`) and warns on confusables, `@[delab]` spoofs `#check sneaky` to `True → False`, and all `Nat`/`Int` identities hold by `rfl`.
2. **Source-diff revalidation on new releases**:
   - Check `src/Lean/Environment.lean` and `src/kernel/environment.cpp` to see if `trustLevel` gains any actual enforcement.
   - Check `src/Lean/Compiler/CSimpAttr.lean` and `src/Lean/Compiler/LCNF/Passes.lean` for cross-module `@[csimp]` or `@[cpass]` restrictions.
   - Check `leanprover/elan` `src/elan-dist/src/download.rs` and `manifestation.rs` for SHA-256/Sigstore verification or restrictions on `ToolchainDesc::Path` / third-party GitHub origins.
   - Check `src/Lean/Parser/Basic.lean` and `src/Init/Meta/Defs.lean` for any new Bidi/confusable-identifier diagnostics.
