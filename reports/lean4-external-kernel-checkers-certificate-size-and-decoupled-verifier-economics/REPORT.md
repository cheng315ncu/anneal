# Lean 4 External Kernel Checkers, Certificate Sizes, and Decoupled Verifier Economics

## Summary

Decoupled proof-carrying verification separates an untrusted proof producer (elaborator, tactics, solver heuristics, symbolic execution, and developer CLI) from a minimal, independently auditable verifier built on Foundational Proof-Carrying Code (FPCC) principles. Across the six primary Lean 4 checking and submission-judging implementations inspected (`lean4checker`, `lean4export`, `nanoda_lib`, `lean4lean`, `Comparator`, and `SafeVerify`) plus Lean `v4.35.0`'s core consolidation of `leanchecker`, `leanexport`, and `lake comparator`, four structural conclusions govern decoupled verifier design:

1. **The `.olean` Deserialization Boundary Must Sit Inside the Untrusted Producer:** Lean `.olean` files are serialized C++ heap graphs (`CompactedRegion`) carrying a `size_t base_addr` mmap hint, host pointer width/endianness, and a 40-byte compiler `githash` (`src/library/module.cpp:77-105`), and are explicitly non-portable across Lean commits and CPU architectures (demonstrated live when Lean `v4.35.0`'s bundled `lean4lean` rejected a `.olean` compiled by the same release with `incompatible header` while checking its plain-text NDJSON export in `673.0 ms`). Mapping untrusted `.olean`s into the verdict process exposes the verifier to memory-unsafe C++ deserialization and forged-literal attacks (`unsafeCast` `Nat`/`Level` corruption). Running `lean4export` (`leanexport`) *inside* the untrusted producer or sandbox so that only a plain-text NDJSON `v3.1.0` DAG stream crosses into a memory-safe Rust external kernel (`nanoda_lib`, `8,801` LOC with zero `unsafe` blocks in `src/`) removes both the Lean C++ runtime and `.olean` mmap from the verifier TCB.
2. **Statement-Origin & Conservative-Extension Verification Requires Syntactic `Expr.eqv` Over the Trusted Closure (Not `isDefEq`, Not Pretty-Printed Text, Not Binder-Literal Equality):** Defeating homonymous shadowing, `isDefEq` definition/instance drift, `Expr.proj` struct-name omission (`proj_trick`), hidden axioms behind `.opaqueInfo`, `Quot` injection, and kernel-primitive shadowing (`Nat.gcd`, `Char.ofNat`) requires checking that: (a) every constant in $\mathrm{Dom}_{\text{spec}}(T, P) = \mathrm{Closure}_{E_{\text{spec}}}(\bigcup_{t \in T} \mathrm{Consts}(E_{\text{spec}}[t].\mathrm{type}) \cup P_{\text{kernel}})$ appears in $E_{\text{proof}}$ with identical canonical structure up to Lean's alpha-equivalence `Expr.eqv` (ignoring non-semantic hygienic binder names, `BinderInfo`, and `mdata`, which legitimately vary across independent exports of `Init` definitions such as `Bool.and`, while excluding target challenge stub bodies such as `sorryAx`); (b) each target $t \in T$ is a `thmInfo` (never `axiomInfo` or `opaqueInfo`) with identical `levelParams` and `Expr.eqv` type; and (c) the transitive dependency closure of $E_{\text{proof}}[T]$—traversing `Expr.const`, `Expr.proj` struct names, inductive/recursor references, and `.opaqueInfo.value` bodies—contains only safe declarations and axioms $\subseteq \{\texttt{propext}, \texttt{Classical.choice}, \texttt{Quot.sound}\}$.
3. **Cone-Only NDJSON Checking Cuts Verification Latency by Over Two Orders of Magnitude Over Full-Library `.olean` Replay:** On a 4-module Lean `v4.35.0` verification probe (`6,521 B` `.lean` source, `542,640 B` `.olean`s, `4,892,234 B` raw / `786,370 B` gzip-9 `proof.ndjson` containing `1,495` declaration records / `1,668` constants), cold zero-cache `lake --no-cache build` took `1,150 ms` (parallel across 4 modules) and full fresh `.olean` replay (`leanchecker --fresh Proof`) took `59,262 ms` (replaying all of `Init`). Checking the self-contained `proof.ndjson` cone from an empty environment took **`117.9 ms`** in 4-thread `nanoda_bin` (`9.8x` faster than cold parallel elaboration and `502x` faster than `leanchecker --fresh`), `280.6 ms` in 1-thread `nanoda_bin`, `412.3 ms` in `con-ron`, `567.9 ms` in `leanchecker --from-export`, `648.7 ms` in `leanchecker-paranoid --from-export`, and `673.0 ms` in `lean4lean --import`. A standalone `875`-LOC zero-dependency `#![forbid(unsafe_code)]` Rust NDJSON conservative-extension/statement-origin verifier (`support/zero_dep_verifier`) verified `(spec.ndjson, proof.ndjson)` in **`142.0 ms`** and rejected `7/7` adversarial tamper mutations.
4. **Zero-Cache Cold Scratch Builds Are Cheap Enough to Eliminate Verifier Build-Cache TCB:** Measuring uncached cold `cargo build --release` (`CARGO_INCREMENTAL=0`, no compiler wrapper) on `x86_64` Linux yields **`0.728 s`** for a `480`-LOC zero-dependency CLI (`505,936 B` binary; `0.281 s` debug), **`1.378 s`** for the `875`-LOC zero-dependency NDJSON comparator (`656,072 B` binary; `0.589 s` debug), and **`1.141 s`** for a 12-crate `1,610`-LOC serial workspace (`778,472 B` binary; `0.700 s` debug). When a decoupled CI verifier consists of a small zero- or few-dependency Rust frontend paired with a pre-built or freshly compiled external kernel checker operating on exported NDJSON cones, rebuilding the verifier frontend from scratch per CI run costs ~0.7–1.4 seconds—making persistent build-cache stratification unnecessary for the verifier itself.

## Applicability

These findings apply to:

- **Decoupled formal verification pipelines targeting Lean 4** (especially Rust-to-Lean, C-to-Lean, and automated/AI proof-producing systems) that separate an untrusted proof producer from a minimal CI or merge-gate verifier.
- **Directly examined upstream toolchains and checkers (all pinned by immutable commit in `REPORT.json`):**
  - `leanprover/lean4` `v4.35.0` (`eb6cafb7290e`) for bundled `leanexport`, `leanchecker`, `leanchecker-paranoid`, `lean4lean`, `nanoda_bin`, `con-ron`, and NDJSON `v3.1.0` execution; `leanprover/lean4` `v4.28.0` (`7e01a1bf5c70`) for `.olean` `olean_header` layout inspection.
  - `leanprover/lean4checker` (`91a7f0e8e9df`, deprecated/merged into Lean core at `v4.28.0`), `leanprover/lean4export` (`26cd00e9c7ae`, deprecated/merged into Lean core at `v4.35.0`), `leanprover/comparator` (`865edc14486c`, deprecated/merged into Lean core at `v4.35.0` as `lake comparator` / `lake check`), `ammkrn/nanoda_lib` `v0.4.33` (`7aa17cf6d5ac`), `digama0/lean4lean` (`23fd0341e823`, plus ITP 2024 / `arXiv:2403.14064`), and `GasStationManager/SafeVerify` (`b291b588a539`, `v4.27.0`).
  - `rust-lang/rust` `1.102.0-nightly` (`3ef0c22cdb86`, `x86_64-unknown-linux-gnu`, LLVM `23.1.5`) for cold scratch-build economics.
  - Foundational PCC literature: Necula (ACM POPL 1997) and Appel (IEEE LICS 2001).
- **Relationship among subjects:** The six Lean 4 repositories are compared across implementation language, LOC, input boundary (`.olean` vs NDJSON `v3.1.0`), kernel feature parity, statement-origin checking, and documented exploit mitigations; Lean `v4.35.0`'s bundled checkers and our zero-dependency Rust comparator (`support/zero_dep_verifier`) are executed side by side on the same multi-module Lean `v4.35.0` proof (`support/lean_probe`) to ground latency, certificate-size, and tamper-rejection measurements.
- **Version boundaries:** Native in-kernel reduction (`Lean.reduceBool`, `Lean.reduceNat`, `Lean.ofReduceBool`, `Lean.ofReduceNat`, `Lean.trustCompiler`) was removed in Lean core PR `lean4#14953` (shipped in `v4.35.0`/`v4.36.0`). Pipelines pinned to older Lean releases (`v4.27.0`–`v4.34.1`) must still reject `Lean.ofReduceBool`/`Lean.trustCompiler` via closed axiom allowlisting, whereas `v4.35.0+` pipelines still must reject `native_decide`/`bv_decide` custom native axioms (such as `Lean.Meta.nativeEqTrue`) via the same `{propext, Classical.choice, Quot.sound}` allowlist.

## Findings

### 1. Comparative Matrix of Lean 4 External Kernel Checkers and Submission Verifiers

Basis: `source` + `documentation` + `execution`

#### 1.1 Feature, Boundary, and Audit-Surface Matrix

LOC figures below are exact line counts of non-test source files at the pinned revisions in `REPORT.json`.

| Tool / Project | Lang & Core LOC | Input Format & `.olean` Mmap Boundary | Lean Version & Core Consolidation | Kernel Feature Parity (`nested`/`mutual` ind., struct `eta`, `Nat`/`String` lit., `Quot`, `K`, native reduction) | Statement-Origin & Conservative-Extension Check? | Documented Exploits, Hardening, & Gaps |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`lean4checker`** (`leanprover/lean4checker` @ `91a7f0e8`) | Lean (`371` LOC) wrapping Lean's C++ kernel | `.olean` via `Lean.readModuleData` / `importModules` (`CompactedRegion` mmap). Core `v4.35.0` `leanchecker` also accepts `--from-export <ndjson>`. | `v4.29.0-rc8` (repo deprecated; merged into Lean core as `leanchecker` from `v4.28.0`; static `leanchecker-paranoid` added in `v4.35.0`). | 100% Lean reference C++ kernel (same C++ implementation). Not an independent kernel; detects metaprogramming / `skipKernelTC` environment tampering. | **No.** Replays declarations into an environment; does not compare statements against a trusted `E_spec` or enforce an axiom allowlist. | `.olean` mode maps attacker heap graphs into the checking process; `--fresh` replays all of `Init` (`59.26 s` on our 4-module probe vs `0.57 s` with `--from-export`). |
| **`lean4export`** (`leanprover/lean4export` @ `26cd00e9`) | Lean (`965` LOC: `Export.lean` 438, `Export/Parse.lean` 509, `Main.lean` 18) | **Input:** `.olean` via Lean C++ runtime (`importModules`). **Output:** plain-text NDJSON `v3.1.0` DAG stream (names `in`, levels `il`, exprs `ie`, grouped decls). | `v4.36.0-rc1` (repo deprecated; merged into Lean core as `leanexport` at `v4.35.0`). | Not a typechecker; exports kernel declarations only. Omits `partial` declarations unless `--export-unsafe` (PR `#47`, commit `0c79a8b2`); strips `Expr.mdata` by default. | **No** (exporter + parser library only; `Export.Parse` is consumed by `Comparator`). | Because `lean4export` itself loads `.olean`s through Lean's unsafe C++ `CompactedRegion`, it **must run inside the untrusted producer / sandbox**; only its NDJSON output crosses into the verifier TCB. |
| **`nanoda_lib`** (`ammkrn/nanoda_lib` @ `7aa17cf6`, `v0.4.33`) | Rust (`8,801` LOC in `src/`, **0 `unsafe` blocks**, 8 direct crates, `overflow-checks=true`, `lto=true`) | Plain-text NDJSON `v3.1.0` stream via file path or `use_stdin: true` (JSON config). **Zero Lean C++ runtime; zero `.olean` mmap.** | Targets Lean 4 NDJSON `v3.1.0` (prebuilt `nanoda_bin` `1.34 MB` bundled in Lean `v4.35.0`). | Full independent Rust kernel: nested & mutual inductives (`inductive.rs` 1,832 LOC), structure eta (`tc.rs`), `K`-like reduction (`k_target`), `Quot` (`quot.rs` 316 LOC), optional `nat_extension` & `string_extension` (`num-bigint`). Rejects `is_unsafe` & `partial` defs; no in-kernel native reduction (`ofReduceBool` unsupported); configurable `permitted_axioms` + `unpermitted_axiom_hard_error`. | **No** (checks kernel validity + optional axiom allowlist of one export stream; does not diff against `E_spec`). | Hardened against: PR `#68` / `lean4#15908` (forged `Nat.add` primitive redefinition—requires comparator primitive pinning), PR `#75` (`Quot` & unique temp names), PR `#84` (unused uparams, `Quot` uparams, recursor rule types), PR `#98` (nested inductive auxiliary-constructor shadowing). |
| **`lean4lean`** (`digama0/lean4lean` @ `23fd0341`) | Lean (`4,869` LOC checker; `7,129` `Theory`; `23,377` `Verify`; `13,309` `Experimental`) | Standalone repo reads `.olean` via `SearchPath`; Lean `v4.35.0` bundled `lean4lean` (`36.9 MB`) also supports `--import <ndjson>` (plain-text NDJSON). | `v4.36.0` (bundled in Lean `v4.35.0`). | Directly mirrors C++ kernel (README explicitly notes it *"likely shares some implementation bugs with it"*): nested/mutual inductives, `K`, `Quot`, `Nat`/`String` primitives (bounded Nat numerals `lean4#14849`), native reduction removed (`lean4#14953`), `etaExpand` removed (`lean4#15268`). Verified progressively against `Lean4Lean.Theory`. | **No** (pure kernel replayer; no `E_spec` comparison or axiom allowlist). | Standalone `.olean` mode fails closed on `githash` mismatch (observed live on `v4.35.0`), whereas `--import <ndjson>` is `githash`-independent. Runs on Lean's C++ runtime, so it does not provide language/runtime diversity from Lean. |
| **`Comparator`** (`leanprover/comparator` @ `865edc14`) | Lean (`591` LOC) + `Export.Parse` + `landrun` sandbox + optional `nanoda_bin` | Runs `lake build` + `lean4export` inside `landrun` Landlock sandbox; parses **NDJSON `v3.1.0`** for `Challenge` & `Solution`; replays `Solution` in built-in kernel + optional external kernels. | `v4.35.0` (repo deprecated; merged into Lean core as `lake comparator` / `lake check` at `v4.35.0`). | Uses Lean C++ kernel (`kernelEnv.replay`) with `Quot.{mk,lift,ind}` post-check (`Main.lean:228-239`) + optional `nanoda_bin` (4 threads, `unpermitted_axiom_hard_error: true`). | **Yes.** `Comparator/Compare.lean` verifies syntactic `BEq` (`Expr.eqv`) equality of target theorem/def signatures AND transitive dependency cone (including hardcoded `primitiveTargets`) + `Comparator/Axioms.lean` closed allowlist traversing `value? (allowOpaque := true)`. | Regression suite (`tests/projects/`) explicitly covers: `proj_trick` (uncompared `Expr.proj` struct), `olean_issue` (`unsafeCast` negative `Nat` literal), `primitive_issue` (`Nat.gcd` redef), `char_ofnat_issue` (`Char.ofNat` type mismatch), `quot_mismatch` (`Quot.lift` redef), `opaque_value` (hidden axiom in `opaque`). **Residual gap:** in `Comparator/Util.lean`, `Expr.getUsedConstants` must include `Expr.proj` struct names (which Lean core's `Expr.getUsedConstants` does, unlike naive `.const`-only walks), and project-build mode shares `.lake/` unless separate exports are supplied. |
| **`SafeVerify`** (`GasStationManager/SafeVerify` @ `b291b588`) | Lean (`795` LOC) | **Two `.olean` files mapped directly into the judge process** via `readModuleData` + `importModules` + `env.replay`. No OS sandbox; no text export boundary. | `v4.27.0` (fails to build unmodified on Lean `≥ v4.30` because `CollectAxioms.collect` became `private`; see Issue `#25`). | Lean C++ kernel (`env.replay` + `Kernel.check` + `Kernel.isDefEq` on rebuilt expressions). Rejects `unsafe` and non-`_unsafe_rec` `partial` constants. Breaks on tactics generating unrecorded auxiliary defs (`bv_decide`, Issue `#24`). | **Partial.** Compares target vs submission declarations by syntactic `==` (`equivThm`, `equivDefn`, `equivOpaq`, `equivCtor`, `equivInduct`), enforces transitive import superset (`checkImportSuperset` requiring `Init`), and checks `CollectAxioms`. | Hardened by PR `#19`/`#20` (import superset check, negative `Nat` literal scan across all decl kinds, `Level` deep rebuild against `unsafeCast` universe attacks). **Structural gaps:** (1) maps attacker `.olean`s into the judge process (C++ `CompactedRegion` attack surface); (2) no elaboration sandbox (Issue `#25` 30-case suite: 29/30 passed, missed filesystem write during compilation); (3) relies on `CollectAxioms`, which skips `.opaqueInfo` bodies. |

#### 1.2 The `.olean` Deserialization Trust Boundary

Basis: `source` + `execution`

Inspecting `leanprover/lean4` (`v4.28.0`, `src/library/module.cpp:77-105`) shows why `.olean` files are **not** a safe cross-trust-boundary certificate format:

```cpp
struct olean_header {
    char marker[5] = {'o', 'l', 'e', 'a', 'n'};
    uint8_t version = 2;
    uint8_t flags;           // bit 0: LEAN_USE_GMP vs Lean-native bignums
    char lean_version[33];
    char githash[40];        // checked when LEAN_CHECK_OLEAN_VERSION is defined
    size_t base_addr;        // preferred virtual mmap address; host pointer width & endianness
    size_t data[];           // serialized Lean C++ object graph (CompactedRegion)
};
```

Because a `.olean` file is a raw serialized C++ heap region relocated via pointer arithmetic (`CompactedRegion`), consuming an untrusted `.olean` inside a verdict-producing process creates two coupled risks:
1. **Memory-safety & forged-object surface:** Malformed compacted regions or `unsafeCast` values laundered through `run_elab` (as in `comparator`'s `olean_issue` negative-`Nat` exploit and `SafeVerify` PR `#19`/`#20`'s `Level` `unsafeCast` exploit) bypass Lean's surface type system at deserialization time.
2. **Toolchain & architecture non-portability:** The `githash[40]`, `flags` (GMP vs native bignum), and `size_t base_addr` / heap object layout couple `.olean` files to an exact Lean commit, word size, and ABI. In our `v4.35.0` execution probe, invoking `v4.35.0/bin/lean4lean Proof` (`.olean` mode) failed immediately with `incompatible header` on a `.olean` just produced by `v4.35.0/bin/lean`, whereas invoking `v4.35.0/bin/lean4lean --import proof.ndjson` on the plain-text NDJSON export succeeded cleanly in `673.0 ms`.

**Architectural rule:** `lean4export` (`leanexport`) loads `.olean`s through the Lean C++ runtime and therefore belongs **inside the untrusted producer (or an OS sandbox)**—never inside the trusted verifier process. Only its plain-text NDJSON `v3.1.0` stream crosses the trust boundary into a memory-safe external checker (`nanoda_lib`, `con-ron`) and a pure-Rust statement-origin comparator.

---

### 2. Mathematical Condition for Statement-Origin and Conservative-Extension Verification

Basis: `normative` + `source` + `execution` + `derived`

Passing an independent kernel checker (`nanoda_lib`, `lean4lean`, `con-ron`) proves only that *some* closed environment $E_{\text{proof}}$ is internally well-typed. It does **not** prove that $E_{\text{proof}}$ proved the intended specification statement without altering definitions, primitives, or axioms.

#### 2.1 Catalogue of Naive Statement-Checking Attacks

| Naive Verification Pattern | Concrete Spoofing Mechanism |
| :--- | :--- |
| **Checking theorem name alone (`Spec.claim` exists in $E_{\text{proof}}$)** | Proof defines a homonymous constant `Spec.claim : True := trivial` or declares `axiom Spec.claim : ...` (`axiomInfo` instead of `thmInfo`). |
| **Comparing pretty-printed theorem strings** | Local `notation`, coercions, implicit arguments, or homonymous types in another namespace render a completely different kernel `Expr` (e.g., `∀ x : FakeNat, ...`) identically to the trusted statement. |
| **Loading `Proof.olean` over ambient `LEAN_PATH`** | Attacker places a modified `Spec.olean` earlier on `LEAN_PATH`, replacing `SpecBase.Claim` with `True` before `Proof` is loaded. |
| **Checking `Kernel.isDefEq` between $E_{\text{spec}}[t].\text{type}$ and $E_{\text{proof}}[t].\text{type}$** | Modifying a reducible/semireducible `def` or typeclass instance in $E_{\text{proof}}$ makes a weaker statement definitionally equal to the target name, or introduces non-canonical instances (`OverwrittenTypeclass`). |
| **Traversing only `Expr.const` (ignoring `Expr.proj`)** | `comparator`'s `proj_trick`: if a specification uses a raw projection `Expr.proj S 0 s` where `S` is hidden behind a definition hole `def T := S`, an attacker redefines `structure S` with an extra `h : False` field and proves the theorem vacuously because `S` was never compared. |
| **Using `CollectAxioms` on `.olean`s without traversing `.opaqueInfo.value`** | `comparator`'s `opaque_value`: `axiom f : False; opaque v : False := f; theorem boom : False := v`. Lean's `CollectAxioms` does not descend into `.opaqueInfo` bodies, hiding `f`. |
| **Comparing only `E_spec` user definitions (omitting kernel-accelerated `Init` primitives)** | `comparator`'s `primitive_issue` & `char_ofnat_issue`, `nanoda_lib#68` / `lean4#15908`: Lean's kernel and `nanoda_lib` reduce hardcoded primitive names (`Nat.gcd`, `Nat.add`, `Char.ofNat`, `String.ofList`, etc.) by name. Redefining `def Nat.gcd _ _ := 0` in a `prelude` submission yields an axiom-free proof of `False` (`0 = Nat.gcd 1 1 = 1`). |
| **Trusting `Quot` declarations without verifying `Quot.{mk,lift,ind}`** | `comparator`'s `quot_mismatch`: Lean's kernel installs all four quotient constants atomically when `Quot` is added; if a comparator strips `Quot.lift` before replay and skips post-checking, a forged `theorem Quot.lift : True` can slip through. |
| **Naive literal AST comparison including binder names** | **False rejection hazard discovered empirically in our probe:** Lean's macro hygiene embeds module-dependent hashes in bound-variable display names (e.g., `Bool.and` exported from `Expected` had binder `x._@.Init.Prelude.492990823._hygCtx._hyg.7`, whereas the same `Bool.and` exported from `Proof` had `x._@.Init.Prelude.2579035302._hygCtx._hyg.7`). Strict syntactic comparison must therefore use Lean's alpha-equivalence **`Expr.eqv`** (erasing non-semantic binder names, `BinderInfo`, and `mdata`). |

#### 2.2 Mathematically Sufficient Kernel-Level Condition

Let $E_{\text{spec}}$ be an exported kernel environment produced strictly from trusted specification sources (with zero untrusted proof or theory files mounted) containing target declarations $T = \{t_1, \dots, t_k\}$ (possibly `sorry`-stubbed theorems or axioms in $E_{\text{spec}}$) and the complete set $P_{\text{kernel}}$ of kernel-accelerated `Init` primitives. Let $E_{\text{proof}}$ be an untrusted plain-text NDJSON export stream, and let $\mathcal{A}_{\text{allow}} = \{\texttt{propext}, \texttt{Classical.choice}, \texttt{Quot.sound}\}$.

Define the syntactic reference operator $\mathrm{Refs}(d)$ of a declaration $d$ to include **all** constant names appearing in:
- `d.type` via both `Expr.const` **and** `Expr.proj` struct names;
- `d.value` (for `def`, `thm`, **and** `opaque`—never skipping `.opaqueInfo.value`);
- `all` and `ctors` (for `inductive`), `induct` (for `ctor`), and `all` + rule `ctor`/`rhs` (for `recursor`).

Define the **trusted specification domain** (deliberately excluding stub proof bodies of $t \in T$, so `sorryAx` inside a `sorry`-stubbed challenge theorem is not demanded in $E_{\text{proof}}$):
$$\mathrm{Dom}_{\text{spec}}(T, P_{\text{kernel}}) \;=\; \mathrm{Closure}_{E_{\text{spec}}}^{\mathrm{Refs}}\!\left(\bigcup_{t \in T} \mathrm{Consts}(E_{\text{spec}}[t].\mathrm{type}) \;\cup\; P_{\text{kernel}}\right) \setminus T.$$

Then $E_{\text{proof}}$ validly establishes $T$ over $E_{\text{spec}}$ if and only if **all five conditions** hold:

1. **Independent Kernel Validity:** At least one independent external kernel (e.g., `nanoda_lib`, `con-ron`, or `leanchecker --from-export`) accepts $E_{\text{proof}}$ from an empty environment, verifying well-typedness of every declaration, inductive positivity, universe constraints, and `Quot.{mk,lift,ind}` identity.
2. **Conservative Extension of $\mathrm{Dom}_{\text{spec}}(T, P_{\text{kernel}})$:** For every constant name $c \in \mathrm{Dom}_{\text{spec}}(T, P_{\text{kernel}})$, $c \in \mathrm{dom}(E_{\text{proof}})$ and $E_{\text{proof}}[c] \equiv_{\alpha} E_{\text{spec}}[c]$—meaning identical declaration kind (`inductive`/`ctor`/`rec`/`def`/`thm`/`opaque`/`quot`/`axiom`), identical `levelParams`, identical structural flags (`safety`, `numParams`, `numIndices`, `k`, `isUnsafe`, `all`, `ctors`, recursor `rules`), and **exact syntactic `Expr.eqv` equality** of `type` and (where present) `value`, modulo only non-semantic binder names, `BinderInfo`, and `mdata`.
3. **Target Statement-Origin Identity:** For every $t \in T$, $E_{\text{proof}}[t]$ is strictly a `thmInfo` (never `axiomInfo`, `opaqueInfo`, or `defnInfo`) with:
   $$E_{\text{proof}}[t].\mathrm{levelParams} = E_{\text{spec}}[t].\mathrm{levelParams} \quad\wedge\quad E_{\text{proof}}[t].\mathrm{type} \equiv_{\alpha} E_{\text{spec}}[t].\mathrm{type}.$$
4. **Safety & Transitive Axiom Closure:** Letting $R = \mathrm{Closure}_{E_{\text{proof}}}^{\mathrm{Refs}}(T)$, every $c \in R$ exists in $E_{\text{proof}}$ with `isUnsafe = false` and (for definitions) `safety = "safe"`, and:
   $$\{\, c \in R \mid E_{\text{proof}}[c] \text{ is } \texttt{axiomInfo} \,\} \;\subseteq\; \mathcal{A}_{\text{allow}}.$$
5. **Opaque-Cone Handling (Empirical Qualification):** Because `lean4export v3.1.0` exports `.opaqueInfo.value` and $\mathrm{Refs}$ descends into it, hiding an illicit axiom inside `opaque v := EvilAx` is deterministically caught by Condition 4. In our Lean `v4.35.0` probe, the benign standard-library definition `String.Internal.append` appeared as a safe `.opaqueInfo` inside the transitive cone of an `omega`/`BitVec` proof (`Proof.lean`), demonstrating that **traversing `.opaqueInfo.value`** is strictly superior to an unconditional ban on all `.opaqueInfo` declarations (which would falsely reject standard `Init` dependencies).

#### 2.3 Live Tamper-Rejection Receipts (`support/zero_dep_verifier`)

Basis: `execution`

Running our `875`-LOC zero-dependency `#![forbid(unsafe_code)]` Rust implementation of Conditions 2–5 against the real Lean `v4.35.0` exports (`spec.ndjson`: `585` constants; `proof.ndjson`: `1,668` constants, `1,609` reachable from `Expected.verified`) accepts the honest proof in **`142.0 ms`** (`axioms: ["Classical.choice", "Quot.sound", "propext"]`) and rejects **`7/7`** adversarial mutations:

| Tamper Case | Mutated Attack on `proof.ndjson` | `zero_dep_verifier` Verdict |
| :--- | :--- | :--- |
| `T1` | Replace `Expected.verified` `thmInfo` with `axiomInfo` | **Rejected (`rc=1`)**: `target 'Expected.verified' in E_proof is not a theorem (thmInfo)` |
| `T2` | Redefine `SpecBase.Claim` value to `True` | **Rejected (`rc=1`)**: `conservative-extension violation: declaration 'SpecBase.Claim' differs` |
| `T3` | Alter `Expected.verified` universe `levelParams` | **Rejected (`rc=1`)**: `target 'Expected.verified' universe levelParams mismatch` |
| `T4` | Alter `Expected.verified` syntactic `type` `Expr` | **Rejected (`rc=1`)**: `target 'Expected.verified' syntactic Expr type mismatch` |
| `T5` | Inject `axiom EvilAx` inside `Helpers.run_valid` | **Rejected (`rc=1`)**: `unpermitted axiom in transitive cone: 'EvilAx'` |
| `T6` | Hide `axiom HiddenAx` behind `opaque OpaqueShield := HiddenAx` | **Rejected (`rc=1`)**: `unpermitted axiom in transitive cone: 'HiddenAx'` |
| `T7` | Redefine kernel primitive `Nat.gcd` value | **Rejected (`rc=1`)**: `conservative-extension violation: declaration 'Nat.gcd' differs` |

---

### 3. Foundational PCC and Irreducible TCB Decomposition for Rust-to-Lean Verifiers

Basis: `normative` + `documentation` + `derived`

#### 3.1 Classic PCC (Necula 1997) vs. Foundational PCC (Appel 2001)

In **Classic Proof-Carrying Code** (Necula, POPL 1997), a code consumer ran a hard-coded Verification Condition Generator (VCGen) and a language-specific type-rule checker directly inside the verifier TCB. Every soundness bug in the VCGen, aliasing assumptions, or custom typing rules broke the entire security guarantee—raising Appel's core critique (LICS 2001): *"Who will verify the verifier itself?"*

**Foundational Proof-Carrying Code** (Appel, LICS 2001) resolves this by moving **all** verification-condition generation, typing rules, symbolic execution, and proof search *out* of the TCB. The verifier TCB retains only three definitional components:
1. **Input binding** (authenticating the exact artifact under verification),
2. **Operational semantics & safety policy** (stating what safety means directly on the captured artifact), and
3. **A minimal foundational proof checker** (checking the proof derivation from first principles).

Any higher-level abstraction—weakest-precondition calculi, symbolic evaluators, IR simplification passes, or tactics—must either be proved sound *inside the logic* relative to the operational semantics, or expand into explicit kernel proof terms checked by the minimal kernel.

#### 3.2 Irreducible Definitional TCB vs. 100% Externalizable Components (Rust-to-Lean)

| Category | Component | Role & Justification |
| :--- | :--- | :--- |
| **Irreducible Definitional TCB** | **1. Input, Flag, & Crate-Graph Binding** | Captures exact target Rust sources, compiler flags (`-Copt-level`, `overflow-checks`, `--cfg`, target triple), dependency hashes, and specification sources; fails closed on unmodeled external macros or foreign link blocks. |
| **Irreducible Definitional TCB** | **2. Raw MIR Capture / Serialization** | Translates `rustc` compiler MIR (at an explicit MIR stage before lossy optimizations) into canonical data values without semantic simplification. |
| **Irreducible Definitional TCB** | **3. Operational Semantics** | Defines execution behavior and UB conditions directly on the captured MIR representation inside Lean (`E_spec`). |
| **Irreducible Definitional TCB** | **4. Obligation Statement Definition** | Maps `(CapturedMIR, Spec)` to the target Lean theorem signature(s) $E_{\text{spec}}[t].\mathrm{type}$. |
| **Irreducible Definitional TCB** | **5. Statement-Origin Comparator + Minimal Proof Kernel** | Verifies conservative extension of $E_{\text{spec}} \cup P_{\text{kernel}}$, target `thmInfo` identity, closed axiom allowlist, and kernel typechecking of $E_{\text{proof}}$. |
| **Irreducible Definitional TCB** | **6. Verdict / Audit-Log Emitter** | Serializes the pass/fail verdict and cryptographic digests of inputs and checked targets. |
| **100% Externalizable (Zero TCB)** | **Tactics, Proof Search, & SMT/SAT Bridges** | `omega`, `simp`, `grind`, LLM proof synthesis, custom proof scripts—output must elaborate to a kernel-valid proof term using only allowed axioms. |
| **100% Externalizable (Zero TCB)** | **Symbolic Execution, WP Engines, & Lowering Passes** | Weakest-precondition generators, functional translation passes, and algebraic simplifiers—soundness is proved as theorems inside Lean over the operational semantics rather than trusted by inspection. |
| **100% Externalizable (Zero TCB)** | **Elaborator, Lake Build System, IDE/LSP, CLI UX, & Differential Test Suites** | Needed only to *produce* the proof certificate (in Variant B, completely absent from the CI verifier). |

#### 3.3 Decoupled CI-Verifier Architectures: Variant A vs. Variant B

| Dimension | Variant A: Source-Proof Handoff (`.lean` Sources) | Variant B: Pre-Elaborated Kernel-Export Handoff (NDJSON `v3.1.0`) |
| :--- | :--- | :--- |
| **Artifact Crossing Producer → CI Boundary** | Human-readable `.lean` proof & helper source files (`6.5 KB` in probe). | Plain-text NDJSON `v3.1.0` kernel export stream (`4.89 MB` raw / `786 KB` gzip-9 in probe). |
| **CI Verifier Execution Pipeline** | 1. Trusted MIR capture → emit `E_spec` `.lean` + export `spec.ndjson`<br>2. **Sandboxed** `lake`/`lean` elaboration of untrusted `.lean` proofs + `leanexport`<br>3. External kernel (`nanoda_bin`) + statement-origin comparator | 1. Trusted MIR capture → emit `spec.ndjson` (or trusted `E_spec` `Expr`s directly)<br>2. Memory-safe Rust statement-origin comparator + external Rust kernel (`nanoda_bin` / `con-ron`) |
| **CI Verifier Runtime Dependencies** | Requires full Lean 4 toolchain (elaborator, tactics, Lake, C++ runtime) **plus** OS containment (`bwrap`/Landlock/`seccomp`) to sandbox untrusted metaprogramming during elaboration. | **Zero Lean elaborator, zero Lake, zero tactics, zero `.olean` mmap, zero Lean C++ runtime** for checking `E_proof` (only trusted `E_spec` emission is needed, and even that can emit NDJSON directly from Rust!). |
| **Cross-Platform & Version Portability** | High for `.lean` source (portable text), **subject to tactic/elaborator drift** across minor Lean upgrades. | **High & deterministic:** plain-text NDJSON `v3.1.0` is completely architecture-, endianness-, and `githash`-independent (verified live when `lean4lean --import` accepted `proof.ndjson` despite `.olean` header rejection). |
| **CI Verification Latency (Probe)** | `1,150 ms` cold parallel elaboration + `714 ms` export + `118 ms` `nanoda_bin` + `142 ms` comparator ≈ **`2.12 s`** (plus sandbox overhead). | `118 ms` `nanoda_bin` (4t) + `142 ms` `zero_dep_verifier` ≈ **`0.260 s`** (plus trusted `spec.ndjson` generation; **~8.2x faster** checking step). |
| **Artifact Storage / Git Ergonomics** | Tiny diffable text; ideal for committing into Git repositories. | `~120x` larger than `.lean` source even gzipped (`750x` raw); better suited to CI artifact caches, content-addressed storage, or PR build handoffs than manual Git diffs. |

---

### 4. Cold Scratch-Build Economics, Certificate Sizes, and Elaboration-vs-Checking Ratios

Basis: `execution` + `documentation` + `derived`

All local measurements were collected on a `96`-vCPU (`24` cores/socket × 2 sockets × 2 threads) `x86_64` Linux host (`Intel Xeon @ 2.60 GHz`, `236 GiB` RAM) using `rustc 1.102.0-nightly` (`3ef0c22cdb86`) and Lean `v4.35.0` (`eb6cafb7290e`).

#### 4.1 Uncached Cold Scratch-Build Timing for Minimal Rust Verifiers

Each measurement deleted `target/`, disabled compiler caching (`RUSTC_WRAPPER` unset, `CARGO_INCREMENTAL=0`), used the stock linker unless noted, and ran 5 cold trials.

| Rust Project | Crates | Source LOC | External Deps | Profile | Cold Median | Min – Max | Output Binary Size |
| :--- | ---: | ---: | ---: | :--- | ---: | ---: | ---: |
| `mini_cli_500loc` | 1 | `480` | `0` | `debug` | **`0.281 s`** | `0.274 – 0.282 s` | `5,566,872 B` |
| `mini_cli_500loc` | 1 | `480` | `0` | `release` | **`0.728 s`** | `0.714 – 0.748 s` | `505,936 B` |
| `zero_dep_verifier` (JSON + NDJSON comparator) | 1 | `875` | `0` | `debug` | **`0.589 s`** | `0.585 – 0.709 s` | `8,543,440 B` |
| `zero_dep_verifier` (`Rc`-shared DAG final) | 1 | `875` | `0` | `release` | **`1.378 s`** | `1.332 – 1.410 s` | `656,072 B` |
| `multi_crate_cli` (serial 12-crate chain) | 12 | `1,610` | `0` | `debug` | **`0.700 s`** | `0.658 – 0.746 s` | `5,506,272 B` |
| `multi_crate_cli` (serial 12-crate chain) | 12 | `1,610` | `0` | `release` | **`1.141 s`** | `1.131 – 1.188 s` | `778,472 B` |

**Key takeaway:** Keeping the CI verifier frontend dependency-free (`0` external crates, `#![forbid(unsafe_code)]`) keeps a completely uncached release scratch build at **`0.73 – 1.38 s`** (`0.28 – 0.59 s` debug). (Notice `Rc<CanonExpr>` DAG sharing in `zero_dep_verifier` also cut checking runtime by `20.6x`—from `2,921.9 ms` with recursive `Box` expansion to **`142.0 ms`**—without adding a single external dependency.)

#### 4.2 Multi-Module Lean `v4.35.0` Elaboration, Certificate Size, and Multi-Kernel Checking Probe

The probe (`support/lean_probe`) consists of 4 Lean `v4.35.0` modules (`SpecBase`, `Expected`, `Helpers`, `Proof`) verifying a bounded ring-buffer state machine, quotient occupancy invariance (`Quot.mk`/`Quot.lift`/`Quot.sound`), `BitVec 32` arithmetic bounds, structure eta, and `omega`/`decide` invariants.

**Certificate size ratios:**

| Artifact | Uncompressed Size | `gzip -9` Size | Ratio vs. `.lean` Source | Declarations / Lines |
| :--- | ---: | ---: | ---: | :--- |
| `.lean` sources (4 modules total) | `6,521 B` | — | `1.0x` | `SpecBase` 2,016 B, `Expected` 99 B, `Helpers` 3,739 B, `Proof` 667 B |
| `.olean` binaries (4 modules total) | `542,640 B` | — | `83.2x` | `SpecBase` 156 KB, `Expected` 6.4 KB, `Helpers` 328 KB, `Proof` 52.5 KB |
| `spec.ndjson` (`Expected` cone + 18 prims) | `1,006,263 B` | `157,909 B` | `154.3x` raw / `24.2x` gz | `18,431` lines; `477` decl records (`585` constants) |
| `proof.ndjson` (`Proof` cone + 18 prims) | `4,892,234 B` | `786,370 B` | `750.2x` raw / `120.6x` gz | `96,523` lines; `1,495` decl records (`1,668` constants; `1,609` reachable) |

**Elaboration vs. export vs. kernel-checking latency (bare invocations via `support/run_revalidation.py`, 3 trials; `--fresh` 1 trial):**

| Phase / Checker | Input Boundary | Median Time | Min – Max | Speedup vs. Cold `lake build` | Notes |
| :--- | :--- | ---: | ---: | ---: | :--- |
| Cold `lake --no-cache build` (4 mods, empty `LAKE_CACHE_DIR`) | `.lean` sources | **`1,150.0 ms`** | — | `1.0x` | Parallel build: `SpecBase` 329 ms, `Expected` 237 ms, `Helpers` 419 ms, `Proof` 282 ms |
| `leanexport Expected` → `spec.ndjson` | `.olean` → NDJSON | `561.8 ms` | — | — | Runs inside trusted spec emitter (or replaced by direct Rust NDJSON emission) |
| `leanexport Proof` → `proof.ndjson` | `.olean` → NDJSON | `713.8 ms` | — | — | Runs inside untrusted producer / sandbox |
| `leanchecker --fresh Proof` | `.olean` (full `Init`) | **`59,262.0 ms`** | `59,262 ms` (1 trial) | `0.02x` (`51.5x` slower) | Replays entire `Init` library single-threaded |
| `lean4lean --import proof.ndjson` | NDJSON (empty env) | `673.0 ms` | `666.4 – 683.7 ms` | `1.7x` | `checked 1492 declarations` (`4` `Quot` records installed as 1 kernel step) |
| `leanchecker-paranoid --from-export` | NDJSON (empty env) | `648.7 ms` | `644.8 – 654.1 ms` | `1.8x` | Static hardened C++ kernel (`8.86 MB`) |
| `leanchecker --from-export proof.ndjson` | NDJSON (empty env) | `567.9 ms` | `563.9 – 580.1 ms` | `2.0x` | Lean C++ kernel from empty env |
| `con-ron proof.ndjson` | NDJSON (empty env) | `412.3 ms` | `410.5 – 413.8 ms` | `2.8x` | `accepted 1495 declarations (--verified)` |
| `nanoda_bin` (1 thread, safe Rust) | NDJSON (empty env) | `280.6 ms` | `280.5 – 281.5 ms` | `4.1x` | `unpermitted_axiom_hard_error: true`, zero `.olean` mmap |
| **`zero_dep_verifier` (safe Rust)** | **`spec` + `proof` NDJSON** | **`142.0 ms`** | **`140.3 – 142.9 ms`** | **`8.1x`** | Conservative extension + statement-origin + axiom closure (`7/7` tamper rejections) |
| **`nanoda_bin` (4 threads, safe Rust)** | **NDJSON (empty env)** | **`117.9 ms`** | **`117.6 – 123.3 ms`** | **`9.8x`** | **`502x` faster than `leanchecker --fresh`** |

#### 4.3 Published Large-Corpus Benchmarks & Zero-Cache Crossover Economics

Basis: `documentation` + `derived`

At full-library scale (Carneiro, *"Lean4Lean: Verifying a Typechecker for Lean, in Lean"*, ITP 2024 / `arXiv:2403.14064`, single-threaded):
- **Lean core package:** `lean4checker` (C++) `37.01 s` vs. `lean4lean` `44.61 s` (`1.21x`).
- **Batteries package:** `lean4checker` (C++) `32.49 s` vs. `lean4lean` `45.74 s` (`1.41x`).
- **Full Mathlib (+ Batteries + Lean):** `lean4checker` (C++) `44.54 min` (`~2,672 s`) vs. `lean4lean` `58.79 min` (`1.32x`), compared against multi-hour cold elaboration of Mathlib from source.

**When zero-cache scratch builds eliminate cache-stratification TCB:**
- In a **monolithic** verifier where the CI checker shares a large dependency graph with the elaborator, developer CLI, or full Mathlib `.olean` cache, cold builds take minutes to hours, forcing teams to introduce shared artifact caches—which immediately creates a **cache-poisoning & cache-stratification TCB** (separating trusted vs. untrusted cache writers, signing cache entries, defeating `LAKE_ARTIFACT_CACHE` restoration).
- In a **decoupled Variant B** verifier, compiling the `~500–900` LOC zero-dependency Rust statement-origin comparator from scratch takes **`0.73 – 1.38 s`**, checking a per-crate or per-module NDJSON cone in 4-thread `nanoda_bin` takes **`~0.12 s`** (scaling sub-linearly with thread count on multi-core CI runners because independent theorem declarations check in parallel), and even rebuilding `nanoda_lib` (`8,801` LOC, 8 small crates) is a once-per-toolchain release artifact rather than a per-PR mutable cache. Consequently, for per-PR / per-crate CI cones up to tens of thousands of declarations, **zero-cache scratch builds of the verifier frontend plus cone-only NDJSON checking complete in ~1.5–3 seconds total**, completely eliminating mutable verifier build caches from the TCB.

## Boundaries

- **Not examined (multi-hundred-crate Rust Cargo builds & cold `nanoda_lib` build):** Local Rust cold-build probes measured zero-dependency single-crate (`480` and `875` LOC) and 12-crate (`1,610` LOC) workspaces without external crates.io dependencies. Cold scratch-build times for `nanoda_lib` itself (`8,801` LOC + 8 crates including `serde`, `serde_json`, `num-bigint`) or large proc-macro workspaces were not executed locally (network-free reproducibility was prioritized); `nanoda_bin` (`1,339,280 B`) was executed directly from Lean `v4.35.0`'s release toolchain.
- **Not examined (Rust MIR capture cost & full-crate Mathlib-scale NDJSON size):** The Lean probe (`support/lean_probe`) exercises `Init` + `BitVec` + `Quot` + `omega` + `decide` (`1,495` decl records, `4.89 MB` raw NDJSON) rather than a full Mathlib-importing project. Projects importing large Mathlib theories produce proportionally larger NDJSON cones (up to tens of gigabytes uncompressed for whole-Mathlib exports), where gzip/zstd streaming (`nanoda_bin` `use_stdin: true`) or cone minimization becomes bandwidth-critical.
- **Known not to apply (`.olean` portability across commits/architectures):** `.olean` files cannot be reused as portable CI certificates across Lean commits, GMP-vs-non-GMP builds, or CPU architectures (`x86_64` vs `aarch64`); only `.lean` sources and plain-text NDJSON `v3.1.0` exports are portable.
- **Known not to apply (`zero_dep_verifier` alone is not a typechecker):** `support/zero_dep_verifier` checks conservative extension, statement-origin identity, safety flags, and transitive axiom closure, **not** dependent typechecking or inductive positivity. Soundness requires pairing it with at least one full kernel checker (`nanoda_bin`, `con-ron`, `leanchecker --from-export`, or `lean4lean --import`).
- **Unsupported (`SafeVerify` on Lean `≥ v4.30` and `bv_decide`):** Upstream `GasStationManager/SafeVerify` (`b291b588`, pinned to `v4.27.0`) fails to compile unmodified on Lean `≥ v4.30` due to `CollectAxioms.collect` becoming `private` (Issue `#25`) and rejects `bv_decide` proofs generating auxiliary reflection definitions (Issue `#24`).
- **Unknown (con-leche / con-ron upstream source provenance & formal verification coverage):** `con-ron` (`2.95 MB`) and `con-leche` (`17.61 MB`) ship prebuilt inside Lean `v4.35.0`'s `<sysroot>/bin/` and `con-ron` accepted our `proof.ndjson` in `412.3 ms`; their standalone upstream source repositories and theorem coverage boundaries were not audited in this report.

## Evidence

### Upstream Repositories & Primary Source Coordinates (Observed `2026-12-10`)
- **`leanprover/lean4`** @ `7e01a1bf5c70fc6167d49c345d3bf80596e9a79b` (`v4.28.0`): `src/library/module.cpp:77-105` (`struct olean_header`: 5-byte magic, version, GMP flag, 33-byte version, 40-byte `githash`, host `size_t base_addr`, serialized `CompactedRegion` payload).
- **`leanprover/lean4`** @ `eb6cafb7290e8bd5f2937522d8d804f58f02bafc` (`v4.35.0`): bundled `<sysroot>/bin/` binaries (`leanexport` `700,728 B`, `leanchecker` `59,656 B`, `leanchecker-paranoid` `8,858,080 B`, `lean4lean` `36,897,680 B`, `nanoda_bin` `1,339,280 B`, `con-ron` `2,945,520 B`, `con-leche` `17,613,744 B`); PR `lean4#14953` removing in-kernel `Lean.reduceBool`/`Lean.reduceNat`/`Lean.ofReduceBool`/`Lean.trustCompiler`.
- **`leanprover/lean4checker`** @ `91a7f0e8e9dffe927089f5a6edcfeeb8a0e07709`: `README.md` (deprecation & merge into Lean core `v4.28.0`), `371` non-test LOC (`Lean4Checker/Lean.lean`, `Lean4Checker/Replay.lean`, `Main.lean`).
- **`leanprover/lean4export`** @ `26cd00e9c7aee06dffe313226ada0edafb58a717`: `README.md` (deprecation & merge into Lean core `v4.35.0`), `format_ndjson.md` (NDJSON `v3.1.0` specification), commit `0c79a8b2ac` (`--export-unsafe` gating `partial`), `965` non-test LOC (`Export.lean`, `Export/Parse.lean`, `Main.lean`).
- **`ammkrn/nanoda_lib`** @ `7aa17cf6d5aca6a298db935f5a317076db2d1e25` (`v0.4.33`): `Cargo.toml` (8 direct deps, `overflow-checks=true`, `lto=true`), `8,801` non-test LOC across 15 files in `src/` with zero `unsafe` blocks, PRs `#68`, `#75`, `#84`, `#98`.
- **`digama0/lean4lean`** @ `23fd0341e823a332ce5df21a1897c8afcbf34471` (`v4.36.0`): `README.md`, `Main.lean`, `4,869` checker LOC (`49,379` total across `Theory`/`Verify`/`Experimental`/`Tests`), commits `8a3735aa0b`, `0985461090`, `b3ad4b39d9`; Carneiro ITP 2024 (`arXiv:2403.14064`) Mathlib benchmark numbers.
- **`leanprover/comparator`** @ `865edc14486c3388e9225daa971da8e157488c3e` (`v4.35.0`): `README.md` (merge into `lake comparator`), `Main.lean` (`landrun` sandbox, `runBuiltinKernel` `Quot` post-check, `primitiveTargets`), `Comparator/Compare.lean`, `Comparator/Axioms.lean`, `Comparator/Util.lean`, `tests/projects/{proj_trick,olean_issue,primitive_issue,char_ofnat_issue,quot_mismatch,opaque_value}`, `591` non-test LOC.
- **`GasStationManager/SafeVerify`** @ `b291b588a53999a7e837dda61c7dbfe8c550c814` (`v4.27.0`): `Main.lean`, `SafeVerify/Util.lean`, `795` non-test LOC; PRs `#19`, `#20`, Issues `#24`, `#25`.

### Literature
- George C. Necula, *"Proof-Carrying Code"*, Proceedings of the 24th ACM SIGPLAN-SIGACT Symposium on Principles of Programming Languages (POPL 1997), DOI `10.1145/263699.263712`.
- Andrew W. Appel, *"Foundational Proof-Carrying Code"*, Proceedings of the 16th Annual IEEE Symposium on Logic in Computer Science (LICS 2001), DOI `10.1109/LICS.2001.932501`.
- Mario Carneiro, *"Lean4Lean: Verifying a Typechecker for Lean, in Lean"*, ITP 2024 / `arXiv:2403.14064`.

### Local Execution Environment & Preserved Support Artifacts
- **Host:** 96-vCPU `x86_64` Linux (`Intel Xeon @ 2.60 GHz`, `236 GiB` RAM), `rustc 1.102.0-nightly` (`3ef0c22cdb86`), Lean `v4.35.0` (`eb6cafb7290e`).
- **Preserved runnable support material (pure source, zero compiled binaries or `.olean`s):**
  - [`support/zero_dep_verifier/Cargo.toml`](support/zero_dep_verifier/Cargo.toml) and [`support/zero_dep_verifier/src/main.rs`](support/zero_dep_verifier/src/main.rs): `875`-LOC `#![forbid(unsafe_code)]`, zero-dependency Rust NDJSON `v3.1.0` conservative-extension, statement-origin (`Expr.eqv`), and transitive-axiom verifier.
  - [`support/lean_probe/`](support/lean_probe/): 4-module Lean `v4.35.0` verification probe (`SpecBase.lean`, `Expected.lean`, `Helpers.lean`, `Proof.lean`, `lakefile.toml`, `lean-toolchain`).
  - [`support/run_revalidation.py`](support/run_revalidation.py): portable stdlib-only Python harness reproducing the cold Rust builds, cold `lake --no-cache build`, `leanexport` sizes, multi-kernel timings, and `7/7` adversarial tamper rejections inside an ephemeral temporary directory.

## Revalidation

1. **End-to-end empirical revalidation (Rust cold build + Lean `v4.35.0` elaboration/export/multi-kernel checking + `7/7` tamper suite):**
   Ensure `cargo` and `<lean-v4.35+-sysroot>/bin` (`lake`, `lean`, `leanexport`, `leanchecker`, `leanchecker-paranoid`, `nanoda_bin`, `lean4lean`, `con-ron`) are on `PATH`, then run:
   ```console
   python3 support/run_revalidation.py
   ```
   A clean run confirms: (a) cold zero-cache release build of `zero_dep_verifier` succeeds in ~1–2 s, (b) `spec.ndjson` and `proof.ndjson` export cleanly and pass all installed NDJSON kernels plus `zero_dep_verifier`, and (c) all `7/7` adversarial mutations (`T1`–`T7`) exit non-zero.
2. **NDJSON format / kernel-primitive drift check on newer Lean releases (`> v4.35.0`):**
   Inspect `leanexport --help` (checking `meta.format.version`), diff `src/lake/Lake/CLI/Check.lean`'s `primitiveTargets`/`builtinTargets` against the 18+ kernel-accelerated names in `support/run_revalidation.py`, and re-run `support/run_revalidation.py` on the new toolchain. If Lean changes NDJSON field names (e.g., `isUnsafe` or `natVal` encoding), `zero_dep_verifier` fails closed immediately with line-numbered parse errors.
3. **External-checker regression audit:**
   Check upstream commits/issues on `ammkrn/nanoda_lib`, `digama0/lean4lean`, and `leanprover/lean4` (`src/lake/Lake/CLI/Check.lean`) for newly discovered kernel soundness issues, primitive-pinning additions, or `CompactedRegion` format changes.
