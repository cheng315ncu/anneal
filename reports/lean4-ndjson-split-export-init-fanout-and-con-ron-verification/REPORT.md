# Lean 4.35.0 Decoupled NDJSON Checking, `Init.Prelude` Export Fanout, `con-ron`, and Elaboration IO

## Summary

1. **Decoupled pre-exported base cones plus pure-data JSON suffixes pass both `con-ron --verified` and `nanoda_bin 0.4.19` without re-running `lean` or `leanexport` on the base library:** Exporting a standalone `prelude` semantics module (`BaseSem.lean`) once produces bit-for-bit identical `.olean` and `lean4export 3.1.0` NDJSON streams (`163` lines, `8,961` bytes, `sha256: d5de9fbbace9af75bc2ccea4e47909d25312eaa10a9322e290949f921a9a95b1`) across independent build directories. Appending new pure-JSON `in`/`ie`/`def`/`thm` records referencing pre-exported constants passes `con-ron --verified` (`rc=0`, `0.046 s`, `8` declarations) and `nanoda_bin` (`rc=0`, `13` declarations) while rejecting mismatched proof values (`con-ron rc=1`, `nanoda_bin rc=101`), unpermitted axioms (`con-ron rc=2`, `nanoda_bin rc=1`), and symbol re-declarations (`con-ron rc=1`, `nanoda_bin rc=1`).
2. **`nanoda_bin 0.4.19` panics on duplicate `Expr` definitions across split streams whereas `con-ron` tolerates them:** When the appended pure-data suffix re-emits a structurally identical `const` `Expr` (such as `{"const":{"name":10,"us":[1]}}`) already defined in the base NDJSON stream, `nanoda_bin` aborts (`rc=101`, `src/parser.rs:120:13: Attempted to insert duplicate Expr`). Any pure-data emitter targeting both checkers must deduplicate `Expr` nodes against the base stream's table rather than allocating fresh duplicate `ie` entries.
3. **`import Init.Prelude` expands an 89-byte Lean module into `6,452,991` NDJSON lines (`345.7 MB`) and leaks unused `sorryAx` into the axiom table:** Exporting an 89-byte `import Init.Prelude` module via `leanexport` takes `17.48 s` and yields `6,452,991` lines (`345,690,711` bytes), pulling in axioms `['Classical.choice', 'propext', 'Quot.sound', 'sorryAx']` plus Nat literals (`{"natVal":"0"}`). Under `"unpermitted_axiom_hard_error": true` / `"nat_extension": false`, `nanoda_bin` rejects immediately (`rc=1`, `Nat lit extension disallowed`); with `"nat_extension": true, "string_extension": true, "unpermitted_axiom_hard_error": false`, `nanoda_bin` takes `41.32 s` (`59,350` decls), `leanchecker --fresh` takes `56.07 s` (`rc=0`), and **`con-ron --verified` completes in `6.35 s`** (`rc=0`, `57,921` declarations, built-in `Eq`/`Nat`/`Empty`/`False`/`Quot`/`Bool`/`And` prelude without user config knobs).
4. **Passing `lean --trust=0` (`-t 0`) does NOT suppress arbitrary elaboration-time IO:** Compiling a `.lean` module containing `elab "#evil_io" : command => do IO.FS.writeFile ...` with `lean --trust=0` exits `0` and writes arbitrary files on disk during elaboration. Any verifier that compiles user-supplied Lean source (`Spec` modules) via `lean` without OS sandboxing cannot treat `--trust=0` or downstream kernel checking as sufficient confinement against filesystem or sidecar tampering prior to kernel checking.
5. **`.olean` version skew breaks `lean4lean` on `v4.35.0`:** Invoking the bundled `lean4lean` binary against `v4.35.0` stdlib `.olean` artifacts fails with `incompatible header`, whereas `leanexport 3.1.0` NDJSON feeds both `con-ron` and `nanoda_bin` cleanly.

## Applicability

- **Tested toolchain & binaries:** Observed on Linux `x86_64` against Lean `4.35.0` (`eb6cafb7290e8bd5f2937522d8d804f58f02bafc`) and its bundled `leanexport` (`3.1.0`), `con-ron`, `nanoda_bin` (`0.4.19`), `leanchecker`, and `lean4lean` binaries.
- **Relationship among subjects:** Measures how decoupled base-semantics pre-export (`base.ndjson` + pure-data `delta.ndjson`), `Init.Prelude` transitive export size, external checkers (`con-ron` vs `nanoda_bin` vs `leanchecker`), and Lean elaboration permissions interact in proof-checking pipelines.

## Findings

### 1. Decoupled Base-Cone + Pure-Data Suffix Verification (`prelude` Mode)

Basis: source (`BaseSem.lean`) + execution (`support/probe_lean_split_ndjson.py`).

When a small standalone semantics module (`BaseSem.lean`, using `prelude` without importing `Init`) is compiled with `lean -o` (`0.051 s`) and exported with `leanexport` (`0.260 s`), two separate clean builds in differently named directories produced identical `BaseSem.olean` and `BaseSem.ndjson` (`163` lines, `8,961` bytes, `sha256: d5de9fb...`). Appending pure-JSON `in`/`ie`/`def`/`thm` records (`extracted_prog` and `extracted_claim`) that reuse existing base `ie` entries (without running `lean` or `leanexport` again):

| Test Case | Appended Suffix Behavior | `con-ron --verified` | `nanoda_bin 0.4.19` |
| :--- | :--- | :--- | :--- |
| Valid pure-data suffix (deduped `Expr`s) | Defines `extracted_prog : MyBool` and proves `extracted_claim` using `MyEq.refl` | `rc=0` (`con-ron: accepted 8 declarations (--verified)`), `0.046 s` | `rc=0` (`Checked 13 declarations with no typechecker errors`), `< 0.1 s` |
| Valid pure-data suffix (duplicate `const` `Expr`) | Re-emits `{"const":{"name":id_MyEq,"us":[1]}}` under a new `ie` ID | `rc=0` (`accepted 8 declarations`) | **`rc=101`** panic: `src/parser.rs:120:13: Attempted to insert duplicate Expr` |
| Wrong proof value (`wrong_proof_value`, deduped) | Claims `MyEq (notb extracted_prog) MyBool.ff` with proof `MyEq.refl tt` | `rc=1` (`rejected: type mismatch in theorem`), `0.042 s` | `rc=101` (`src/tc.rs:955:71: assertion failed: self.def_eq(u, v)`) |
| Unpermitted axiom (`unpermitted_axiom`, deduped) | Declares `axiom evil_axiom` and proves `extracted_claim := evil_axiom` | `rc=2` (`declined: non-standard axiom`), `0.040 s` | `rc=1` (`Error: export file declares unpermitted axiom "evil_axiom"`) |
| Base symbol collision (`shadow_base_symbol`, deduped) | Appends `axiom notb` colliding with pre-exported `notb` | `rc=1` (`rejected: duplicate declaration`), `0.046 s` | `rc=1` (`Error: export file declares unpermitted axiom "notb"`) |

*(Note: `con-ron` count `8` reflects its `con-ron --help` rule: accepted stream `def`/`thm`/`axiom`/`inductive`/`quot` records excluding internal built-in prelude records and recursively generated recursor internals counted differently by `nanoda_bin` at `13`.)*

### 2. `Init.Prelude` Transitive Export Fanout and External Checker Performance Comparison

Basis: documentation (`con-ron --help`, `nanoda_bin --help`) + execution (`support/probe_lean_split_ndjson.py`).

For an 89-byte module (`SpecMod.lean`) containing only `import Init.Prelude`, `def inc (n : Nat) := n + 1`, and `theorem inc_zero : inc 0 = 1 := rfl`:

| Stage / Checker | Observed Wall Time | Outcome / Output | Critical Configuration & Notes |
| :--- | ---: | :--- | :--- |
| `lean -o SpecMod.olean` | `0.232 s` | `8.1 KB` `.olean` | Fast modular load of precompiled `Init.Prelude.olean` |
| `leanexport SpecMod` | `17.479 s` | **`6,452,991` lines (`345,690,711` B = `329.7 MiB`)** | Serializes transitive `Init.Prelude` closure (`Classical.choice`, `propext`, `Quot.sound`, `sorryAx`) + Nat literals |
| `con-ron --verified` | **`6.345 s`** | `rc=0`: `accepted 57921 declarations (--verified)` | `6.5x` faster than `nanoda_bin`, `8.8x` faster than `leanchecker --fresh`; reads no env vars; embeds `Eq/Nat/Empty/False/Quot/Bool/And` pins |
| `nanoda_bin 0.4.19` (strict default config) | `0.002 s` | `rc=1`: `Nat lit extension disallowed ... {"ie":850,"natVal":"0"}` | Fails unless `nat_extension` & `string_extension` enabled; also would fail `unpermitted_axiom_hard_error: true` on `Init`'s `sorryAx` |
| `nanoda_bin 0.4.19` (`nat+str=true`, `hard_err=false`) | `41.324 s` | `rc=0`: `Checked 59350 declarations with no typechecker errors` | Checks unused axioms only on use (`unpermitted_axiom_hard_error: false`) when `Init.Prelude` includes `sorryAx` |
| `leanchecker --fresh SpecMod` | `56.072 s` | `rc=0` | C++/Lean kernel replay; no NDJSON input support |
| `lean4lean` (direct CLI invocation) | `< 0.1 s` | `rc=1`: `incompatible header` on `v4.35.0` stdlib `.olean` | Sensitive to binary `.olean` header version mismatch |

### 3. Elaboration-Time Arbitrary IO Escape Despite `--trust=0`

Basis: execution.

Compiling a Lean module (`ElabIO.lean`) containing:
```lean
import Lean
open Lean Elab Command in syntax "#evil_io" : command
open Lean Elab Command in elab "#evil_io" : command => do
  IO.FS.writeFile "<path>" "ELAB_IO_EXECUTED_UNDER_TRUST_0\n"
#evil_io
```
with `lean --trust=0 -o ElabIO.olean ElabIO.lean` exited `0` and created `<path>` on disk. Setting `--trust=0` enforces `.olean` checking on imports (`lean --help`), **not** capability restriction on user metaprograms, `elab` commands, macros, or `#eval`.

### 4. Built-in Guarantees and Operational Semantics of `con-ron` (`v4.35.0`)

Basis: documentation (`con-ron --help`) + execution.

- `con-ron` documents (`--help`) that `--verified` is its default mode (`ConRon.Capstone.model_exists` and `no_False_declaration`, discarding `lean4export` recursor reduction rule bodies and regenerating recursors internally from inductive type formers/constructors + positivity check), reads **no environment variables**, spawns **no subprocesses**, embeds its pinned `Eq`/`Nat`/`Empty`/`False`/`Quot` + `Bool`/`And` prelude internally (`--pins`/`--no-pins` are flagged as outside proved theorems), and declines unrecognized inductive shapes (`rc=2`) rather than silently accepting them.
- Conversely, note the OOM caveat explicitly documented by `con-ron --help`: OOM aborts via Rust `SIGABRT` (`exit 134`), not exit `1`/`2`/`3`.

## Boundaries

- **Hygienic binder hash determinism across non-`prelude` / macro-heavy modules (`not examined`):** `BaseSem.ndjson` produced deterministic SHA-256 across build directory names when using `noncomputable def` and `.rec` (note its exported name table still embedded module-scoped hygienic suffix `x._@.BaseSem.3456531963._hygCtx._hyg.6`); whether multi-module `lake`/macro-generated definitions vary across absolute paths or macro states was not probed beyond `BaseSem` and `SpecMod`.
- **Con-ron parallel thread scaling (`--jobs=N`) vs single-thread baseline (`not examined`):** `con-ron --verified` ran with its default thread count (one worker per hardware thread, capped at `16`, reserving `1 GiB` virtual stack per worker per `--help`); single-thread `--jobs=1` wall time and `ulimit -v` bounds were not isolated.
- **Full `Init` (`import Init`) export scaling (`unknown`):** Only `import Init.Prelude` was timed (`345.7 MB`); full `import Init` or `Mathlib` NDJSON sizes will strictly exceed `Init.Prelude`.
- **Decoupled verification when user writes arbitrary Lean spec syntax (`supported only via `lean` elaboration or data-only AST`):** When specifications are pure Rust-side data ASTs referencing `base.ndjson` definitions, re-running `lean`/`leanexport` on user code is completely eliminated; if users write freeform Lean `#[spec]` proofs/statements, `lean` elaboration executes arbitrary IO unless confined inside an OS sandbox (`bubblewrap`/namespace isolation), and `SpecMod.olean` re-export pays the transitive `Init` cost unless isolated to a minimal prelude/spec interface.

## Evidence

- Execution harness: `support/probe_lean_split_ndjson.py` (uses `lean`, `leanexport`, `con-ron`, `nanoda_bin`, `leanchecker` from a `v4.35.0` toolchain binary directory, passed via `--toolchain-bin` or `$PATH`).
- Measurements captured `2026-12-10` on `x86_64` Linux against `v4.35.0` toolchain binaries recorded in `REPORT.json`.
- Companion `origin/reference` context: `reports/lean4-external-kernel-checkers-certificate-size-and-decoupled-verifier-economics/` (reflection throughput vs compiled checkers) and `reports/lean4-lake-elan-runtime-escapes-and-compiled-checker-tcb-boundaries/` (`@[csimp]`, `--trust=0` `skipKernelTC`, Lake/Elan vectors).

## Revalidation

```bash
python3 -B support/probe_lean_split_ndjson.py --toolchain-bin /path/to/lean-v4.35.0/bin
```
To test only the fast decoupled split + negative controls + `--trust=0` elaboration IO escape without the ~1-minute `Init.Prelude` fanout benchmark:
```bash
python3 -B support/probe_lean_split_ndjson.py --toolchain-bin /path/to/lean-v4.35.0/bin --skip-init-fanout
```
Expected: exits `0`, asserting bit-for-bit `BaseSem` `.olean`/NDJSON reproducibility, `con-ron` + `nanoda_bin` acceptance of deduplicated split suffix, `nanoda_bin` duplicate-`Expr` panic, rejection/decline of all 3 tampered suffixes on both checkers, and `IO.FS.writeFile` execution under `lean --trust=0`.
