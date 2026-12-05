# Lean 4 Side-Effect Isolation, Untrusted Elaboration, and Comparative PL Prior Art

*Authored by an AI agent acting on joshlf's behalf.*

## Summary

Upstream `leanprover/lean4` relies on Linux `bwrap` OS sandboxing plus NDJSON export (`lake check` / `lake comparator`, `#14947`–`#15145`) rather than syntactic restrictions on `TermElabM` (`#9160` / `#9148`). Primary-source inspection shows that while Sebastian Ullrich (`@Kha`)'s 2025 "whack-a-mole" critique holds against naive `prohibitUnsafe` blocklists—proven by `@Rob23oba`'s pure-looking `autoParam` `act ()` `IO` bypass—two developments reshape the boundary: (1) Lean 4's `rw` config no longer relies on `evalConst` (replaced in 2026 by `Lean.Elab.ConfigEval`), and (2) `bwrap`-only isolation fails on Windows/macOS, VS Code (`vscode-lean4#27` has zero Workspace Trust checks), and rootless CI (`lean-action#190`), while requiring subtle fixes for `AF_UNIX` `/run/docker.sock` escapes and `/proc/1/environ` leaks (`#15005`). Comparative PL prior art (Agda `--safe`/`TC`, Rocq `Ltac2`/`rocqchk`, Rust `dtolnay/watt` no-WASI `wasm32`, Bazel/Nix) points to a three-layer architecture combining capability-denied elaboration (`IO`/WASM without WASI), `module`/`meta`-free spec isolation (`#12602`), and hermetic `lake check --paranoid` builds.

## Applicability

This report synthesizes primary-source GitHub, documentation, and code findings collected on `2026-11-23` in [eco_priorart_memo.md](support/eco_priorart_memo.md), covering `leanprover/lean4` issues/PRs through `#16674`, `leanprover/vscode-lean4`, 12 downstream Lean tools/benchmarks, and 5 comparative PL/build systems (`Agda`, `Rocq`, `Isabelle/PIDE`, `dtolnay/watt`, `Bazel`/`Nix`).

## Findings

### 1. Upstream Lean 4: `#9160`/`#9148`, `bwrap` Hardening, and `module`/`meta` Reality

Basis: `source` + `documentation` ([eco_priorart_memo.md](support/eco_priorart_memo.md)).

- **`#9160` / `#9148` (`prohibitUnsafe`) vs. `ConfigEval`:** On `#9148`, `@Rob23oba` bypassed tactic bans via a regular `def` applying `()` directly to an `IO Lean.Syntax` value inside an `autoParam`. However, `@Kha`'s 2025 `rw`/`evalConst` example is now outdated: `Lean.Elab.ConfigEval` (2026, `Rewrite.lean:122`) replaced `Meta.evalExpr'` (`Tactic/Config.lean` deprecated `2026-05-14`) with pure syntax/AST evaluators (`EvalTerm`/`EvalExpr`). Meanwhile, Wolfgang Grieskamp (`@wrwg`, Aug 2026 on `#9160`) flagged ambient elaboration `IO` as an `Impact High` supply-chain vulnerability and urged gating `IO` primitives in core.
- **`lake check` / `lake comparator` (`#14947`, `#14990`, `#15005`, `#15145`):** Moved dependency resolution and `leanexport` inside Linux `bwrap` (`env -i bwrap`, `forbiddenPaths := #["/run", "/var"]` after `@kim-em` caught `/run/docker.sock` `AF_UNIX` escapes and `bwrap#725` `/proc/1/environ` secret leaks; `landrun` was dropped because read grants allowed ELF-loader execution and Landlock missed UDP). `--paranoid` bundles `leanchecker-paranoid`, `lean4lean`, `nanoda`, `con-leche`, and `con-ron`. Remaining gaps: Linux-only (`#15756`), `lakefile.lean`/manifest remain trusted, `#15282` (can't reuse sandbox without replay), `#16290` (`nanoda`/`lean4lean`/`con-*` OOM/stack-overflow/fuel failures on a `2.45 GB` export misreported as `"kernel rejected"`), and `#13940`/`#13948` (`lakefile.lean` `.olean` poisoning unless `LAKE_WRAPPED_EXEC` isolates scratch outputs).
- **`module`/`meta` Is NOT an Effect Sandbox:** `#12602` (`IR/Meta.lean:365-373`) enforces `evalCheckMeta` on `evalConst`, and `module` hides non-`@[expose]` bodies—but `meta`, `run_tac`, `run_cmd`, `@[init]`, and `@Rob23oba`'s `act ()` still have unrestricted `IO`/`@[extern]`, `.olean`s are trusted/mmapped without checksums (`#13615`, `#16674`), and `vscode-lean4` (`package.json` `"capabilities": null`, `#27` open since 2021) executes `lake serve`/`lean --server` with zero Workspace Trust checks.

### 2. Survey of 12 Downstream Lean 4 Tools & Checker Benchmarks

Basis: `source` + `documentation` ([eco_priorart_memo.md](support/eco_priorart_memo.md)).

- **Unisolated / Coarse REPLs:** `Pantograph` (cooperative `CancelToken`, no OS/`IO` isolation—motivated `#9160`), `Kimina Lean Server` (single Docker + `RLIMIT_AS` bumped 8→12 GB `#68`; `#75` `by admit` missed in `sorries`), `LeanDojo`/`LeanDojo-v2` (`psutil` + regex `sorry` check, no active `bwrap` in `src/lean_dojo/`).
- **Replay & Hygiene Checkers:** `SafeVerify` (`Environment.replay` + axiom filter; README excludes compile-time FS attacks, `#25` scored `29/30` missing mtime write), `LeanCIL` (extraction SHA-256/MVID binding, `replay`, axiom audit, panic rejection), `lean4web` (`bwrap` missing `env -i` and Linux-ignored `ulimit -m`), `lean-action` (`#190` blocked on `ubuntu-latest` userns `sysctl` and Namespace Cloud `pivot_root` `EPERM`), `Aeneas`/`Charon` (Nix CI fails when `elan` hits network inside sandbox), `formal-conjectures`/`Cedar`/`LNSym` (trusted-PR workflows without `bwrap`/`lake check`). On `BSVKey/CHECKERS.md` (Lean 4.35.0): `AXLE` `19/21`, `leanchecker` `8/21`, patched `SafeVerify` `21/21`, `lake comparator` `21/21`.

### 3. Comparative PL Prior Art Answering `@Kha`'s Objection

Basis: `source` + `documentation` + `derived` ([eco_priorart_memo.md](support/eco_priorart_memo.md)).

| System | Meta / Effect Separation | Lesson for Lean 4 & Anneal |
|---|---|---|
| **Agda (`--safe`)** | Coinfective `--safe` + typed reflection monad `TC` with **no ambient `IO`** (`execTC` requires `--allow-exec` + `~/.agda/executables`; FFI never runs during typechecking) | Avoid whack-a-mole blacklists by withholding ambient `IO` from the metaprogramming monad rather than inspecting closures post-hoc |
| **Rocq / Coq** | Two-tier `Ltac1`/`Ltac2` (proof-state ML, no OS `IO`) vs. native OCaml `Declare ML Module`; `rocqchk` checks `.vo` independently | Isolate declarative proof tactics from native plugins (`--plugin`/`--load-dynlib`/`@[extern]`) |
| **Isabelle / PIDE** | LCF `thm` ADT inside Poly/ML; full host `IO` access | Proves logical soundness (`thm` ADT / Lean kernel) $\neq$ OS side-effect security |
| **Rust `dtolnay/watt`** | Proc-macros compiled ahead-of-time to `wasm32-unknown-unknown` (**zero WASI**, `TokenStream -> TokenStream` only) | Capability-denied WASM (now emerging in Lean `#16149`/`#16564`, minding ~1 MB worker stacks) enforces pure/cross-platform elaboration without Linux `bwrap` |
| **Bazel / Nix** | Hermetic `execroot` / `/nix/store` + declared input/output manifests | Motivates `#13948` `LAKE_WRAPPED_EXEC` with private per-action scratch dirs |

**Three-Layer Synthesis:** Combine (1) capability-gated `IO` / no-WASI WASM (`#16149` / `@wrwg`'s `lean_io_*` gating closing `@Rob23oba`'s `act ()` hole while keeping `ConfigEval` pure), (2) `module`/`meta`-free spec isolation (`#12602`), and (3) wrapped Lake actions (`#13948`) + NDJSON `lake check --paranoid`.

## Boundaries

- **Not examined:** Full message text of archived Lean Zulip threads `#341532` (`Unsafe prohibition flag`) and `#180721` (`Hardening the cache`) beyond links/citations in GitHub issues; private sandbox internals of Harmonic (`Aristotle`) and DeepMind `AlphaProof` (not disclosed publicly).
- **Unknown:** Exact upstream resolution of open Lean issues `#9160`, `#15132`, `#15282`, `#13948`, `#16290`, and `vscode-lean4#27` after `2026-11-23`.

## Evidence

- Primary research memo: [support/eco_priorart_memo.md](support/eco_priorart_memo.md) (`2026-11-23`, citing live `gh`/web observations across `leanprover/lean4`, `leanprover/vscode-lean4`, 12 downstream tools, and 5 comparative PL/build systems).

## Revalidation

- Check status of `leanprover/lean4#9160`, `#13948`, `#15282`, `#16149`, and `leanprover/vscode-lean4#27` via `gh issue view` / `gh pr view`.
- Inspect `src/lake/Lake/CLI/Check.lean` and `src/Lean/Elab/ConfigEval.lean` on newer Lean releases to verify whether `bwrap` restrictions or `IO` capability gating changed.
