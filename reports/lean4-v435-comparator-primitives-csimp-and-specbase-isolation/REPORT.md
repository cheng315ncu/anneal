# Lean 4 `v4.35.0` `lake comparator`, `Char.ofNat` Export Gaps, Precompiled `SpecBase` Isolation, Cross-Module `@[csimp]`, and `con-ron` Axiom Rejection

## Summary

1. **Precompiled read-only `SpecBase.olean` + `Mir.olean` + `primitiveTargets` passes all six `lake comparator --paranoid` kernels inside `bwrap`:** Compiling a realistic operational semantics (`SpecBase.lean`: `BitVec 64`, `ByteArray`, `String`, `Quot`, mutually recursive `Place`/`Projection`, fuel-bounded `runFuel`, `BodySafe`, `CrateTheorem`) and `Mir.lean` once in an isolated directory (`0.62 s`), mounting them read-only via `LEAN_PATH` for `UntrustedTheory.lean` (exercising `omega`, `Nat.land`, `Quot.sound`) + `Expected.lean`, and running `lake comparator --paranoid` inside `bwrap` (`spec_prim.ndjson` = `17,421,020` B; `proof_prim.ndjson` = `17,616,718` B) passes **all 6 bundled checkers** (`leanchecker-paranoid`, `lean4lean`, `nanoda_bin`, `con-leche`, `con-ron`, and `leanchecker`), while rejecting 1-character `SpecBase`/`Mir` mutations (`Const does not match between challenge and target`) and `sorryAx` (`Illegal axiom detected`).
2. **Exporting string literals triggers `lean4lean --import` failure (`unknown constant 'Char.ofNat'`) even when `Char.ofNat` and `String.ofList` are explicit CLI targets:** Exporting a minimal module (`def badMsg : String := "hello"; theorem t : badMsg = "hello" := rfl`) with `leanexport M -- t Char.ofNat String.ofList` emits `Char.ofNat` into the `592,015`-byte stream prior to `badMsg`, yet `lean4lean --import` exits `1` (`uncaught exception: at badMsg: (kernel) unknown constant 'Char.ofNat'`) while `con-ron --verified`, `nanoda_bin`, `leanchecker`, and `leanchecker-paranoid` exit `0`. Adding `String.length` / `Nat` / `omega` lemmas pulls in the `Init` closure (`4.2–17.4` MB), after which `lean4lean --import` succeeds (`rc=0`).
3. **Cross-module `@[csimp]` with an axiom leaves zero `#print axioms` trace on compiled callers while hijacking `#eval`/codegen:** Declaring `axiom bad_eq : @SpecBase.taggedConst = @evilVal` (`999` vs `1`) with `@[csimp]` in a downstream module causes `#eval compiled_val` (`:= SpecBase.taggedConst`) to output `999`, while `#print axioms compiled_val` reports **`does not depend on any axioms`**. Theorem proofs checked at the kernel level still observe `1`, **but** any compiled Lean tool or `#eval` harness sharing an environment with untrusted `.olean` files is silently compromised.
4. **`con-ron --verified` natively declines `native_decide`'s `._native.native_decide.ax_*` axiom (`exit 2`), whereas `lake comparator`'s `nanoda_bin` config disables axiom hard-errors:** Checking `native_decide` NDJSON output directly with `con-ron --verified` exits `2` (`con-ron: declined: non-standard axiom [at axiom nd_thm._native.native_decide.ax_1_1]`). By contrast, `Lake/CLI/Check.lean:417` writes `"unpermitted_axiom_hard_error": false` for `nanoda_bin` and relies on `Axioms.checkAxioms` (which checks `.axiomInfo` records, deferring `safety == .unsafe` validation to the kernels) plus `Compare.compareAt`. Meanwhile, `ammkrn/nanoda_lib@7aa17cf6` (`0.4.33`) declares `8` direct dependencies (`indexmap`, `rustc-hash`, `num-bigint`, `num-integer`, `num-traits`, `semver`, `serde_json`, `serde` with `derive`), resolving to `29` locked crates including dev-dependencies in `Cargo.lock` and a `serde_derive` proc-macro.

## Applicability

- Observed on Linux `x86_64` against Lean `v4.35.0` (`eb6cafb7290e8bd5f2937522d8d804f58f02bafc`) bundled tools (`lean`, `lake`, `leanexport 3.1.0`, `leanchecker`, `leanchecker-paranoid`, `lean4lean`, `nanoda_bin`, `con-leche`, `con-ron`) and `ammkrn/nanoda_lib@7aa17cf6d5aca6a298db935f5a317076db2d1e25` (`v0.4.33`) metadata.
- Applies when decoupling trusted specification semantics (`SpecBase`) from untrusted theories/proofs under `lean4export 3.1.0` + `lake comparator` or standalone external kernel verifiers.

## Findings

### 1. Precompiled `SpecBase.olean` Isolation & `lake comparator --paranoid` Scaling

Basis: execution (`support/probe_v435_comparator_csimp.py`) + source (`Lake/CLI/Check.lean`, `Lake/Check/Compare.lean`, `Lake/Check/Axioms.lean`).

Compiling `SpecBase.lean`, `Mir.lean`, and `Expected.lean` in an isolated clean directory (`t_out`), then placing `t_out` read-only on `LEAN_PATH` (`u_out:t_out`) for `UntrustedTheory.lean` (`BitVec 64`, `omega`, `Nat.land`, `Quot.sound`, `String`) and `Expected.lean`:
- Exporting `Expected.crate_theorems_hold` plus `Lake.Check.primitiveTargets` (`Nat.*`, `String`, `Char`, `Quot.*`, `{propext,Classical.choice,Quot.sound}`) produces `17,421,020`-byte `spec_prim.ndjson` and `17,616,718`-byte `proof_prim.ndjson`.
- Executing `lake comparator --paranoid` with `bwrap` isolation returns `rc=0` (`Your solution is okay!`), passing `leanchecker-paranoid`, `lean4lean`, `nanoda_bin`, `con-leche`, `con-ron`, and `leanchecker`.
- On an `8.9 MB` -> `17.6 MB` MIR `Proof` cone (`3,322` `con-ron` decls / `3,600` `nanoda_bin` decls / `3,319` `lean4lean` decls), observed standalone checker wall times were: `nanoda_bin` `0.61 s`, `con-ron --verified --jobs=4` `0.91 s`, `con-leche --verified --jobs=4` `2.09 s`, `leanchecker` `3.14 s`, `leanchecker-paranoid` `3.84 s`, `lean4lean --import` `4.50 s`, and full `lake comparator --paranoid` (in `bwrap`) `16.95 s`.
- **Structural checks in `Compare.lean` & `Axioms.lean`:**
  - `Compare.compareAt` rejects kind swaps (a challenge `thmInfo` cannot match a solution `axiomInfo` or vice versa, and `definitionHoleMatches` enforces equal `toConstantVal` and `safety`) and checks `challengeConst != solutionConst` syntactically on every non-hole dependency in the cone.
  - `Axioms.checkAxioms` walks used constants and rejects `.axiomInfo` records outside `legalAxioms`, **but does not check `.safety == .unsafe` itself** — relying on the downstream kernel checkers to catch `unsafe` definitions.
  - Modifying `st.bytes.size ≤ 64` -> `65` is rejected (`rc=1`: `Const does not match between challenge and target`); `sorry` / `native_decide` is rejected (`rc=1`: `Illegal axiom detected: 'sorryAx'`).

### 2. `lean4lean --import` `Char.ofNat` Failure on Minimal String-Literal Exports

Basis: execution (`support/probe_v435_comparator_csimp.py` + `lean4export 3.1.0`).

| Minimal Export Case (`lean4export M -- ...`) | NDJSON Size | `con-ron --verified` | `lean4lean --import` | `leanchecker --from-export` |
| --- | ---: | --- | --- | --- |
| `badMsg := "hello"`, `t : badMsg = "hello"`, `-- t` | `592,015 B` | `rc=0` (`296` decls) | `rc=1` (`unknown constant 'Char.ofNat'`) | `rc=0` |
| Same module + `-- t Char.ofNat String.ofList` | `592,015 B` | `rc=0` (`296` decls) | `rc=1` (`unknown constant 'Char.ofNat'`) | `rc=0` |
| `badMsg := "hello"` + `omega` lemma (`t`) | `4,225,528 B` | — | `rc=0` (`1,333` decls) | — |
| `badMsg := "hello"` + `"a".length = 1` lemma (`t`) | `17,347,104 B` | — | `rc=0` (`3,244` decls) | — |

Even when `"Char.ofNat"` is both exported in `lean4export`'s `--` root list and emitted at NDJSON line `10,697` before `badMsg` (`10,717`), `badMsg`'s `strVal` literal node omits syntactic AST references to `Char.ofNat`, causing `lean4lean --import` (`v4.35.0`) to reject `badMsg` unless `Init` String/Nat helpers pull the transitive `4.2–17.3 MB` closure into the stream.

### 3. Cross-Module `@[csimp]` Zero-Axiom Runtime Hijack

Basis: execution (`support/probe_v435_comparator_csimp.py`).

Importing clean `SpecBase.olean` into an untrusted file defining `axiom bad_eq : @SpecBase.taggedConst = @evilVal`, `@[csimp] attribute`, and `def compiled_val : Nat := SpecBase.taggedConst`:
- `#print axioms compiled_val` reports **`'H.compiled_val' does not depend on any axioms`**.
- `#eval compiled_val` prints **`999`** (overriding `SpecBase.taggedConst`'s kernel value `1`).
Kernel theorem verification remains sound (because the kernel checks kernel reductions, not IR `@[csimp]` rewrites), **but** Lean CLI tools, tests, `#eval` probes, or checkers built in the same Lean workspace as untrusted files can execute attacker-substituted code while appearing axiom-clean.

### 4. `con-ron --verified` Axiom Discipline vs. `nanoda_bin` & `nanoda_lib` Crate Footprint

Basis: documentation (`con-ron --help`) + source (`ammkrn/nanoda_lib@7aa17cf6`) + execution.

- `con-ron --verified` directly declines `native_decide`'s `nd_thm._native.native_decide.ax_1_1` axiom (`rc=2`, `declined: non-standard axiom`), whereas `nanoda_bin` accepts `--permitted_axioms` only when `"unpermitted_axiom_hard_error": true` (disabled by `Lake/CLI/Check.lean:417` inside `lake comparator`, which checks axioms separately in `Axioms.lean`).
- `ammkrn/nanoda_lib` `v0.4.33` (`Cargo.toml` / `Cargo.lock`) depends on `8` runtime crates (`indexmap`, `rustc-hash`, `num-bigint`, `num-integer`, `num-traits`, `semver`, `serde_json`, `serde` with `derive`), which pulls in `serde_derive` (a host proc-macro crate) plus `20` non-dev crates (`29` total in `Cargo.lock` with dev-dependencies).

## Boundaries

- **Root internal mechanism of `lean4lean` `Char.ofNat` lookup (`unknown`):** Behavior was pinned empirically across four minimal reproducers and NDJSON inspection (`Char.ofNat` present before `badMsg`), without inspecting `lean4lean` Haskell/Lean source internals.
- **`con-ron` internal decliner completeness for exotic `Std`/mathlib inductives (`not examined`):** Tested only against `BitVec 64`, `ByteArray`, `String`, `Quot`, `omega`, `Nat.land`, and nested/mutual inductives (`SpecBase`), all of which passed (`rc=0`).
- **Pre-`v4.35.0` Lean releases (`known not to apply`):** `lake comparator`, `con-ron`, and `con-leche` are bundled natively in `v4.35.0` (absent from `v4.28.0-rc1` / `v4.34.1` toolchains).

## Evidence

- Reproducible Python verifier suite: `support/probe_v435_comparator_csimp.py` (tested `2026-12-10` on Linux `x86_64` against Lean `v4.35.0` `eb6cafb7290e8bd5f2937522d8d804f58f02bafc`; all `4` checks returned `[PASS]`: `char_test` `592,015 B` `con-ron rc=0`/`lean4lean rc=1`; `spec_prim` `17,421,020 B` + `proof_prim` `17,616,718 B` `lake comparator --paranoid rc=0` inside `bwrap`; `@[csimp]` `#eval = 999` with empty axioms; `con-ron rc=2` on `native_decide`).
- Core source & metadata inspected: `Lake/CLI/Check.lean` (`lines 407-579`), `Lake/Check/Compare.lean` (`lines 18-109`), `Lake/Check/Axioms.lean` (`lines 18-92`) from `leanprover/lean4@v4.35.0`; `Cargo.toml` and `Cargo.lock` from `ammkrn/nanoda_lib@7aa17cf6d5aca6a298db935f5a317076db2d1e25`.

## Revalidation

```bash
python3 -B reports/lean4-v435-comparator-primitives-csimp-and-specbase-isolation/support/probe_v435_comparator_csimp.py --toolchain-bin /path/to/lean-v4.35.0/bin
```
Expected: exits `0` with `[PASS]` on all four assertions (note `lake comparator --paranoid` runs `bwrap`, requiring Linux unprivileged user namespaces or setuid `bwrap`).
