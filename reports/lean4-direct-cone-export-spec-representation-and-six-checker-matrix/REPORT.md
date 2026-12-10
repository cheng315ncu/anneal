# Lean 4 Direct Non-`lake` Cone Export, Specification Representation (`Prop` vs. `sorry`), and Six-Checker Adversarial Matrix

## Summary

1. **Direct non-`lake` `lean -R <src> -o <olean>` builds avoid `lakefile`/`elan` TCB surfaces while needing strict `LEAN_SYSROOT` + `PATH` pinning:** Compiling split spec and proof modules directly via `lean -R` and `LEAN_PATH` succeeds in `~230–270 ms` per module without touching `lake` or `LAKE_CACHE_DIR`. However, bundled helpers (`leanexport`, `leanchecker`) locate the toolchain sysroot by invoking ambient `lean` from `PATH` when `LEAN_SYSROOT` is unset (`Lean.findSysroot`), crashing with `incompatible header` if `PATH` resolves a different `elan` toolchain first. Meanwhile CLI flags `-DautoImplicit=false`, `-DrelaxedAutoImplicit=false`, and `-Ddebug.skipKernelTC=false` cannot be overridden by in-file `set_option`, though compilation of user spec files with `#eval IO.FS.writeFile` executes arbitrary elaboration-time IO (`rc=0`).
2. **Cone-scoped `leanexport <Mod> -- <Targets> <KERNEL_PRIMS>` eliminates `354x` size overhead and `Init`'s unreachable `sorryAx`:** Exporting an `Init`-backed module without `-- <targets>` produces `345.7 MB` raw / `56.9 MB` gzipped NDJSON (`17.4–17.6 s`, `57,939` declarations) and includes **`sorryAx`** inside the exported axiom set from non-reachable `Init` definitions. Passing `-- <TargetConst> <KERNEL_PRIMS>` reduces spec NDJSON to `976 KB` (`163 KB` gz, `454 ms`, `460` declarations) with only `["propext"]`.
3. **Specification stubs written as `theorem ... := sorry` fail strict external checkers (`nanoda_bin` panics if soft-configured), whereas axiom-free `def targetStmt : Prop` passes all 6 checkers:** Representing an expected spec theorem via `theorem targetClaim : ... := sorry` is **rejected** by `nanoda_bin 0.4.19` (`6.9 ms`, `rc=1`; **panics `rc=101`** inside `src/tc.rs:230` when `unpermitted_axiom_hard_error: false`!), `con-ron` (`rc=2`), and `con-leche` (`rc=2`), while silently **accepted** (`rc=0`) by `leanchecker --from-export`, `leanchecker-paranoid --from-export`, and `lean4lean --import`. Expressing the exported spec target as a `sorry`-free `def targetStatement : Prop := ...` enables independent well-typedness checking across all 6 checkers.
4. **C++ `leanchecker`, `leanchecker-paranoid`, and `lean4lean --import` enforce zero axiom allowlists:** Unlike `nanoda_bin`, `con-ron`, and `con-leche`—which reject Lean `v4.35` `native_decide` (`<decl>._native.*` axioms) and `opaque shield : False := evil`—all three official/Lean checkers (`leanchecker --from-export`, `leanchecker-paranoid --from-export`, `lean4lean --import`) exit `0` on both attacks.

## Applicability

- Measured on Linux `x86_64` using bundled binaries from Lean `4.35.0` (`eb6cafb7290e8bd5f2937522d8d804f58f02bafc`): `leanexport 3.1.0`, `nanoda_bin 0.4.19`, `con-ron`, `con-leche`, `leanchecker`, `leanchecker-paranoid`, and `lean4lean`, with ambient `elan` default set to `v4.28.0-rc1` (exposing `Lean.findSysroot` `PATH` skew).
- Companion context: extends prior corpus reports on split `prelude` base+suffix NDJSON (`con-ron`/`nanoda_bin`), `--trust=0` elaboration IO, and `v4.35` `.olean` header mismatch in `lean4lean`.

## Findings

### 1. Non-`lake` Direct Compilation, `Lean.findSysroot` Skew, and CLI `-D` Precedence

Basis: execution (`support/probe_direct_cone_and_six_checkers.py`).

- **`Lean.findSysroot` `PATH` trap:** Invoking `v4.35.0/bin/leanexport` without setting `LEAN_SYSROOT=<v4.35.0>` and prepending `<v4.35.0>/bin` to `PATH` failed immediately (`rc=1`, `failed to read file '.../v4.28.0-rc1/lib/lean/Init.olean', incompatible header`) because `Lean.findSysroot` shelled out to `lean` on ambient `PATH`. Similarly, `v4.35.0/bin/lean4lean --help` fails on `v4.35.0/lib/lean/Lean.olean: incompatible header` even with `LEAN_SYSROOT` pinned, whereas `lean4lean --import <file.ndjson>` bypasses `.olean` loading and exits `0`.
- **CLI `-D` overrides in-file `set_option`:** Compiling `set_option autoImplicit true` under `lean -DautoImplicit=false -DrelaxedAutoImplicit=false` rejected an unbound implicit typo (`rc=1`), and compiling `set_option debug.skipKernelTC true; theorem forged : False := True.intro` under `lean -Ddebug.skipKernelTC=false` failed kernel checking (`rc=1`, `Type mismatch`). Nevertheless, compiling a spec file containing `open Lean in #eval show IO Unit from IO.FS.writeFile ...` succeeded (`rc=0`) and wrote the host file during elaboration.
- **`os.wait4` `ru_maxrss` measurement caveat:** Measuring small checkers via `os.fork()` inside a parent Python process that had previously loaded a `345 MB` NDJSON file (`1.74 GB` Python RSS) caused every subsequent child `os.wait4(..., 0)` call to inherit `ru_maxrss = 1,747,704 KB`. Isolated fresh-process runs are required to observe true checker RSS (`13.5–109.8 MB`).

### 2. Full-Module vs. Target-Cone Export and `sorry` vs. Pure `Prop` Spec Checking

Basis: execution (`lean4export 3.1.0`, `nanoda_bin 0.4.19`, `con-ron`, `con-leche`, `leanchecker`, `leanchecker-paranoid`, `lean4lean`).

Exporting a `BitVec 64` state-transition spec/proof slice (`SpecBase -> UserSpec -> UntrustedTheory -> UntrustedProof`) compiled with direct `lean -R`:

| Artifact (`leanexport 3.1.0`) | Wall Time | Raw Size (`gz` Size) | Lines / Decls | Axioms Emitted | `opaques` |
| --- | ---: | ---: | ---: | --- | ---: |
| `UserSpecPure` (full closure, no `--`) | `17,403 ms` | `345,716,067 B` (`56.9 MB`) | `6,453,390` / `57,939` | `Classical.choice`, `propext`, `Quot.sound`, **`sorryAx`** | `244` |
| `UntrustedProof` (full closure, no `--`) | `17,620 ms` | `345,737,498 B` (`56.9 MB`) | `6,453,811` / `57,944` | `Classical.choice`, `propext`, `Quot.sound`, **`sorryAx`** | `244` |
| `spec_sorry_cone` (`UserSpecSorry -- targetClaim + KERNEL_PRIMS`) | `474 ms` | `983,517 B` (`163.9 KB`) | `18,090` / `462` | **`sorryAx`**, `propext` | `0` |
| `spec_pure_cone` (`UserSpecPure -- targetStatement + KERNEL_PRIMS`) | `454 ms` | `976,373 B` (`162.8 KB`) | `17,969` / `460` | `propext` | `0` |
| `proof_cone` (`UntrustedProof -- targetClaim + KERNEL_PRIMS`) | `588 ms` | `3,951,614 B` (`669.2 KB`) | `77,021` / `1,318` | `propext`, `Quot.sound` | `1` (`String.Internal.append`) |

*Notice:* Even though `UntrustedProof` proves its theorem via `omega` cleanly, `proof_cone` emits `1` `opaque` declaration (`String.Internal.append` from `Init`/`Omega`), so external soundness policy cannot ban all `opaque` records indiscriminately without distinguishability/allowlisting against trusted prelude definitions.

### 3. Six-Checker Matrix Across Spec Formats, Adversarial Constructs, RSS, and Scaling

Basis: execution.

| Test Case (`-- <target> <KERNEL_PRIMS>`) | `nanoda_bin 0.4.19` | `con-ron` (`--verified` / `--trusted`) | `con-leche` (`--verified`) | `leanchecker --from-export` | `leanchecker-paranoid` | `lean4lean --import` |
| --- | --- | --- | --- | --- | --- | --- |
| `spec_sorry_cone` (`theorem := sorry`) | `rc=1` (`6.9 ms`, unpermitted `sorryAx`; `rc=101` panic if `hard_error=false`) | **`rc=2`** (`318 ms` / `313 ms`, declined `sorryAx`) | **`rc=2`** (`935 ms`, `sorryAx`) | `rc=0` (`121 ms`) | `rc=0` (`105 ms`) | `rc=0` (`120 ms`) |
| `spec_pure_cone` (`def : Prop`, no `sorry`) | **`rc=0`** (`19.3 ms`) | **`rc=0`** (`323 ms` / `318 ms`) | **`rc=0`** (`973 ms`) | `rc=0` (`122 ms`) | `rc=0` (`105 ms`) | `rc=0` (`125 ms`) |
| `proof_cone` (`bv_omega` proof) | **`rc=0`** (`83.3 ms`) | **`rc=0`** (`456 ms` / `434 ms`) | **`rc=0`** (`1,197 ms`) | `rc=0` (`422 ms`) | `rc=0` (`491 ms`) | `rc=0` (`480 ms`) |
| `native_decide` (`v4.35` `_native.ax_1_1`) | **`rc=1`** (`3.4 ms`; soft `rc=101`) | **`rc=2`** (`53.8 ms` / `52.5 ms`) | **`rc=2`** (`19.0 ms`) | **`rc=0`** (`119 ms`, accepted!) | **`rc=0`** (`101 ms`, accepted!) | **`rc=0`** (`121 ms`, accepted!) |
| `opaque shield : False := evil` | **`rc=1`** (`2.1 ms`; soft `rc=101`) | **`rc=2`** (`54.3 ms` / `49.9 ms`) | **`rc=2`** (`16.2 ms`) | **`rc=0`** (`125 ms`, accepted!) | **`rc=0`** (`106 ms`, accepted!) | **`rc=0`** (`125 ms`, accepted!) |
| `partial def loop : Nat -> Nat` (`rfl` equality) | `rc=0` (`19.5 ms`) | `rc=0` (`324 ms` / `322 ms`) | `rc=0` (`988 ms`) | `rc=0` (`121 ms`) | `rc=0` (`104 ms`) | `rc=0` (`121 ms`) |

*Fresh-process RSS on minimal Nat proof cone (`453` decls):* `lean` `485 MB`, `leanexport` `746 MB`, `nanoda_bin` `13.5 MB` (`22.1 ms`), `leanchecker-paranoid` `21.4 MB` (`103.1 ms`), `lean4lean` `31.9 MB` (`121.0 ms`), `con-leche` `74.5 MB` (`986.0 ms`), `con-ron` `76.1 MB` (`327.2 ms`), `leanchecker` `109.8 MB` (`119.8 ms`).

*Synthetic MIR-record scaling (`10 -> 50 -> 200` `MirFn` entries):* `lean` compile `340.6 -> 548.4 -> 1,294.2 ms`; cone `leanexport` `468.8 -> 477.7 -> 485.1 ms` (`998 KB -> 1.05 MB -> 1.26 MB`, `466 -> 506 -> 656` decls); `nanoda_bin` `19.8 -> 20.8 -> 26.5 ms`; `con-ron` `365.8 -> 334.7 -> 336.1 ms`; `con-leche` `993.6 -> 962.6 -> 991.2 ms`.

## Boundaries

- **Known not to apply:** `partial def pfalse : False := pfalse` fails Lean compilation itself (`failed to synthesize Nonempty False`, `rc=1`) and never reaches export.
- **Not examined:** Multi-thousand-function crate-scale MIR reduction throughput inside `con-ron`/`nanoda_bin` (`MirScale` built pure record values up to `200` functions without deep symbolic execution proofs inside the benchmark), and single-thread vs 16-thread `con-ron` RSS scaling (tested with `--jobs=2`).

## Evidence

- Standalone reproducible probe suite: `support/probe_direct_cone_and_six_checkers.py` (`--toolchain-bin` selects a Lean `v4.35.0` binary directory containing `lean`, `leanexport`, `nanoda_bin`, `con-ron`, `con-leche`, `leanchecker`, `leanchecker-paranoid`, and `lean4lean`).
- Executed `2026-12-10` on Linux `x86_64` against Lean `4.35.0` (`eb6cafb7290e8bd5f2937522d8d804f58f02bafc`) with ambient default `v4.28.0-rc1` (`Init.olean` header skew observed directly).

## Revalidation

```bash
python3 -B reports/lean4-direct-cone-export-spec-representation-and-six-checker-matrix/support/probe_direct_cone_and_six_checkers.py --toolchain-bin /path/to/lean-v4.35.0/bin
```

Pass `--skip-full-export` to skip the two `~17 s` `345.7 MB` un-scoped full-module baseline exports while validating all `-D` flags, elaboration IO, pure-vs-`sorry` spec checking, 6-checker attack divergence, clean RSS, and `200`-function scaling in `< 15 s`.
