# TCB Architecture Prior Art: Operational Rust Verifier Audit Surfaces, Non-Self-Weakening Delegation (`gittuf`, `cargo-vet`), Repository Topology, and Crate Dependency Amplification

## Summary

Minimizing and governing a verification toolchain's Trusted Computing Base (TCB) requires solving four distinct operational problems that lie outside proof-system soundness:

1. **Operational Audit Surfaces of Rust Verifiers (`Verus`, `Kani`, `Creusot`, `Aeneas`/`Charon`, `RefinedRust`):** Across five major Rust verification toolchains, soundness depends heavily on *escape hatches*, *Cargo/driver binding*, and *silent item omission*—not merely core logic. Notably, `verus-lang/verus` (`c2e19315`) implements `--no-cheating` combined with `#[verus::trusted]` / `#[verus::untrusted]` / `#[verus::trusted(spec)]` and an intra-crate **transitive trusted closure** check, rejecting both assumption constructs and check-weakening CLI flags (`--no-erasure-check`, `--no-check-drops`, `--verify-function`, etc.), though no standalone `verus --audit` subcommand exists upstream. `Kani` (`2ab619d5`) enforces bounded verification sound only when all unwinding assertions pass, explicitly skips `proc-macro` and `custom-build` targets, and excludes aliasing/data-race UB from its default checks. `Creusot` (`3e9a5bf8`) exposes `creusot::TRUSTED_CODE` (default `Allow`) and must force `CARGO_INCREMENTAL=0` so `rustc`'s `mir_borrowck` hook does not silently miss closures. `Charon`/`Aeneas` (`9b4e63c0` / `0a8562fa`) trusts both MIR-to-LLBC and LLBC-to-lambda-calculus translators plus `rustc` borrow checking, and forces explicit `--target <HOST_TARGET>` to distinguish `proc-macro`/`build.rs` host builds from target crates. `RefinedRust` (`Zenodo 21636474`) eliminates proof automation from the TCB via Rocq/Iris/Caesium checking while keeping its `refinedrust-rustc` MIR frontend and `#[rr::trust_me]` axioms inside the TCB.
2. **Non-Self-Weakening Delegation, Tree-ID Attestation, and Anti-Rollback (`gittuf`, `cargo-vet`):** `gittuf` (`f05be50b`) implements offline-verifiable, forge-agnostic repository governance under `refs/gittuf/{policy,policy-staging,reference-state-log,attestations}`: Root keys govern only Root rotation and the primary `targets` rule file, delegates cannot widen their own namespace scope or weaken Root/global rules, and metadata rollback checks reject version regressions or dropped delegated rule files. Crucially, to survive commit-rewriting merges (such as GitHub squash-and-merge and Merge Queue), `gittuf` binds `ReferenceAuthorization` and GitHub PR approval attestations to the **resulting Git tree ID (`commitInfo.TreeID` / `gitTree`)** rather than commit SHAs. `cargo-vet` (`edb2365b`) demonstrates content-bound incremental delta sign-off (`delta = "v1 -> v2"`), non-overridable `violation` revocations, criteria implication lattices, and non-transitive `imports`. However, naive content-addressed TCB sign-off (`H in ApprovedSet`) is vulnerable to **rollback** (reverting to an older approved vulnerable TCB tree hash `H_old`), **freeze**, and **mix-and-match** attacks; defending against them requires stateful forward-transition checks (`H_cur == H_base` or an authorized forward transition `H_base -> H_cur` / strictly monotonic epoch + non-revocation) bound to a single canonical tree digest.
3. **Repository Topology, Independent Rebuilders, and Human Review Ergonomics:** Prior high-assurance systems physically isolate TCB code from fast-moving proof or application repositories via immutable commit/manifest pins (`seL4/seL4` vs. `seL4/l4v` + `seL4/verification-manifest`; `leanprover/lean4` vs. `mathlib4`; `sigstore/root-signing`), shrink unverified perimeter components empirically shown to harbor the residual bugs (Yang et al. PLDI 2011 Csmith study on CompCert; Sewell et al. PLDI 2013 binary translation validation removing GCC from seL4's TCB), and replace single-builder CI trust with bootstrappable deterministic cross-compilation (`bitcoin/bitcoin` `contrib/guix/` + `bitcoin-core/guix.sigs`) and continuous independent rebuilders (`kpcyrd/rebuilderd`). Primary empirical software-engineering studies (SmartBear/Cisco study; Bacchelli & Bird ICSE 2013; Rigby & Bird ESEC/FSE 2013) document a ~200–400 LOC single-sitting defect-detection cliff and show that comprehension—not raw inspection speed—is the bottleneck, grounding why continuous small-diff trunk sign-off over partitioned TCB surfaces outperforms bulk release-time review.
4. **Empirical Rust Crate-Dependency Amplification:** Live `cargo metadata --filter-platform x86_64-unknown-linux-gnu` measurements (`rustc 1.102.0-nightly`, normal + build dependencies, `2026-12-10`) show that a zero-dependency `std`-only Rust binary has `0` external crates, `0` `build.rs` scripts, and `0` `proc-macro` crates, whereas typical CLI/parsing/crypto/git dependencies expand rapidly: `anyhow` (`1` crate / `1` `build.rs` / `0` `proc-macro`), `clap` without derive (`4 / 0 / 0`) vs. `clap` with `derive` (`17 / 2 / 1`), `serde` (`derive`) + `serde_json` (`11 / 6 / 1`), `ed25519-dalek` (`32 / 7 / 1`), `git2` (`51 / 11 / 4`, including C compilation via `libgit2-sys`/`openssl-sys`), `reqwest` + `rustls` (`102 / 15 / 5`), and `gix` (`172 / 19 / 9`). Combining standard CLI, TOML/JSON, crypto, and pure-Rust Git (`gix`) reaches **`220` transitive crates, `24` `build.rs` build scripts, and `12` `proc-macro` crates**.

## Applicability

This report synthesizes primary-source repository inspections, normative specifications, peer-reviewed literature, and live Cargo dependency-resolution measurements acquired on `2026-12-10`.

- **Comparative Rust Verifiers (Operational TCB & Audit Surfaces):** Direct source and documentation inspection of `verus-lang/verus` (`c2e19315d036cd0764d30c7f1b487ef10695bbdc`), `model-checking/kani` (`2ab619d529aca4f3f24a175a4874adc0ae5b3f02`), `creusot-rs/creusot` (`3e9a5bf8000b59f31458c2ef5bcc28b88b7d711e`), `AeneasVerif/aeneas` (`0a8562fa5bf989a4ecfd7d89af51f6b70509142b`), `AeneasVerif/charon` (`9b4e63c09acd66c161d1402c8f16f0fc720e2985`), and the `RefinedRust` PLDI 2024 / POPL 2026 papers and archived artifact (`DOI: 10.1145/3656422`, `Zenodo 21636474`). This report focuses specifically on operational TCB surfaces—escape/waiver annotations, Cargo driver/profile binding, build-script and proc-macro handling, silent omission hazards, and toolchain distribution—and intentionally omits deep proof-logic comparisons (separation logic, prophetic borrows, SMT encodings) covered elsewhere.
- **Delegation, Delta Sign-Off, and Anti-Rollback:** Direct inspection of `gittuf/gittuf` (`f05be50b86dea05f961bde54761d09bd18f4c56c`; NDSS 2025 `DOI: 10.14722/ndss.2025.241008`) and `mozilla/cargo-vet` (`edb2365bdba26f4b68a9541e965e3cd1fd16da11`), plus derived threat-model analysis of content-addressed TCB tree-hash sign-off under rollback, freeze, and mix-and-match attacks.
- **Repository Topology, Independent Rebuilders, and Code-Review Empirics:** Source inspection of `seL4/seL4` (`6afa59fb`), `seL4/l4v` (`302d892d`), `seL4/verification-manifest` (`2bd73f43`), `leanprover/lean4` (`5e4354da`), `leanprover-community/mathlib4` (`c023b122`), `sigstore/root-signing` (`76fb0864`), `bitcoin/bitcoin` (`f3136990`), `bitcoin-core/guix.sigs` (`a1eea776`), and `kpcyrd/rebuilderd` (`ade3aa81`), combined with primary papers: Sewell, Myreen, and Klein (PLDI 2013, `DOI: 10.1145/2462156.2462183`), Leroy (CACM 2009, `DOI: 10.1145/1538788.1538814`), Yang et al. (PLDI 2011, `DOI: 10.1145/1993498.1993532`), Cohen et al. (SmartBear/Cisco, 2006), Bacchelli & Bird (ICSE 2013, `DOI: 10.1109/ICSE.2013.6606617`), and Rigby & Bird (ESEC/FSE 2013, `DOI: 10.1145/2491411.2491444`).
- **Rust Crate-Dependency Footprint Measurements:** Executed on `x86_64-unknown-linux-gnu` using `rustc 1.102.0-nightly (3ef0c22cd 2026-11-11)` and `cargo 1.102.0-nightly (c07ac2c4d 2026-11-06)` against the live `crates.io` index on `2026-12-10` via `cargo metadata --format-version 1 --filter-platform x86_64-unknown-linux-gnu`, counting normal and build transitive dependencies (excluding dev-dependencies). Exact crate counts vary over time as new SemVer-compatible minor/patch releases publish on `crates.io` and across target platforms (e.g., Windows/macOS sys crates).

## Findings

### 1. Operational TCB Audit Surfaces and Cargo Binding Across Rust Verifiers

Basis: source + documentation

Beyond logical soundness of a verifier's core calculus or solver, real-world Rust verification depends on five operational TCB dimensions: (1) explicit escape/waiver annotations and audit tooling, (2) Cargo driver and profile/overflow binding, (3) treatment of user `build.rs` and `proc-macro` crates, (4) silent omission of Rust constructs (`Drop` glue, `const`/`static`, closures, unannotated items), and (5) binary/toolchain distribution trust.

#### 1.1 Comparative Operational TCB Matrix

| Dimension | Verus (`c2e19315`) | Kani (`2ab619d5`) | Creusot (`3e9a5bf8`) | Aeneas / Charon (`0a8562fa` / `9b4e63c0`) | RefinedRust (`Zenodo 21636474`) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Escape / waiver annotations** | `assume`, `admit`, `#[verifier::external_body]`, `#[verifier::external_fn_specification]`, `assume_specification`, `#[verifier::external_type_specification]`, `#[verifier::external]`, `#[verifier::assume_termination]`, `#[verifier::assume_external_impl]` | `#[cfg(kani)]`, `kani::assume`, `#[kani::unwind(N)]`, `#[kani::stub]`, `#[kani::stub_verified]`, `#[kani::should_panic]`, `--no-unwinding-checks`, `--no-overflow-checks`, `--no-default-checks` | `#[trusted]` (`#[creusot::decl::trusted]`), `#[extern_spec]` | `#[charon::opaque]`, CLI `--opaque`, `--exclude` (preset `aeneas` excludes `core::fmt`, marks intrinsics & panic functions opaque) | `#[rr::trust_me]` (skips body generation, emits Rocq `Axiom`/`Admitted` obligations) |
| **Built-in audit / enforcement gate** | `--no-cheating` rejects all cheating constructs *and* check-weakening CLI flags unless confined inside `#[verus::trusted]` (with transitive intra-crate closure) or `#[verus::trusted(spec)]`. No standalone `verus --audit` subcommand exists upstream. | Per-harness property report (`VERIFICATION:- SUCCESSFUL/FAILED`, failed unwinding assertions, unreachable check counts). Soundness strictly requires all unwinding assertions to pass. | `creusot::TRUSTED_CODE` late lint (`Allow` by default, `@report_in_external_macro = true`); `--erasure-check=warn\|error\|no` cross-crate check. | Explicit opacity/exclusion lists in `charon`; proofs checked by Lean/Coq/F*/HOL4 kernel (`#print axioms` / `Print Assumptions` audits proof-side axioms only, not Charon/Aeneas translation). | Rocq kernel (`Print Assumptions`) audits proof-side axioms (including `#[rr::trust_me]`); Lithium proof automation is untrusted. |
| **Cargo interception & profiles** | `cargo-verus` sets `RUSTC_WRAPPER=<verus_driver>`, `CARGO_UNSTABLE_CHECKSUM_FRESHNESS=true`, `CARGO_DEFAULT_LIB_METADATA=verus-<ver>`, `RUSTC_BOOTSTRAP=1`. Supports `verify` (no binary), `focus` (`target/verus-partial`, skips dep proofs), `build [--release]`. | `cargo-kani` runs `cargo rustc` with `RUSTC=<kani-compiler>`, `RUSTC_BOOTSTRAP=1` into `target/kani/<triple>/debug` (or `--profile test` when `--tests`). Filters `--features` per workspace package. | `cargo-creusot` sets `RUSTC=<creusot-rustc>`, `CARGO_CREUSOT=1`, `CARGO_INCREMENTAL=0`, `CARGO_TARGET_DIR=target/creusot`. Translates via MIR callbacks to Why3/Coma. | `charon cargo` sets `RUSTC_WRAPPER=<charon-driver>`, forces explicit `--target <HOST_TARGET>`, uses `--sysroot=miri` full-MIR sysroot, reads `cargo --unit-graph`. | `refinedrust-rustc` compiler driver plugin extracts MIR + `#[rr::...]` attributes into Rocq `.v` Caesium ASTs and typing obligations. |
| **Overflow & profile semantics** | Overflow-freedom is unconditionally checked on verified `exec` integer arithmetic regardless of Cargo `--release` (`overflow.md`). | Overflow checks enabled by default (`overflow_on() = !no_default_checks && !no_overflow_checks`), independent of Rust `--release` wrapping; can be disabled via `--no-overflow-checks`. | Checked against fixed-width integer contracts for the compiled target architecture (`usize::MAX`, `repr(Rust)` layout are target-dependent, `limitations.md`). | Charon `--preset=aeneas` enables `reconstruct_fallible_operations`, `reconstruct_panic_calls`, `reconstruct_asserts`; arithmetic overflow modeled as explicit `Result`/error monad in backend. | Caesium (`caesium/theories/int_type.v`, `layout.v`) models integer bounds and byte-level provenance memory explicitly for target layout. |
| **`build.rs` & `proc-macro` handling** | Only packages with `[package.metadata.verus] verify = true` invoke Verus verification; non-opted-in deps, `build.rs`, and `proc-macro` crates pass through `RUSTC_WRAPPER` to stock `rustc` unverified. | `package_targets` (`call_cargo.rs:L615-686`) accepts `Bin`/`Lib`/`RLib`/`CDyLib`/`DyLib`/`StaticLib`/`Test` and explicitly skips `TargetKind::ProcMacro` and unsupported targets (`custom-build`) with verbose diagnostic. | `cargo-creusot` (`main.rs:L103-110`) proves only `Lib`/`RLib`/`Bin`/`StaticLib`/`CDyLib`/`DyLib` targets; `build.rs` and `proc-macro` crates are executed unverified during compilation. | `charon/src/bin/charon/main.rs:L343-347` forces `--target <HOST_TARGET>` specifically so `charon-driver` can detect and pass through host `proc-macro`/`build.rs` crates without translating them. | Research driver plugin translates target crate MIR; `build.rs` and external proc-macros execute unverified at compile time. |
| **Silent omission / scope hazards** | Code outside `verus!` / `#[verus_verify]` or crates without `verify = true` are silently unverified; `static` items are `exec`-only and cannot be referenced in `spec`; `--no-check-drops` / `--verify-function` weaken scope (blocked under `--no-cheating`). | Harness-scoped reachability (`--reachability` slices non-reachable code); `#[kani::should_panic]` matches *any* panic class (`attributes.md:L70-74`); no aliasing/Stacked Borrows or data-race checks (`soundness.md:L38-55`); default 16-bit CBMC `--object-bits` wraps above `2^16` allocations. | `CARGO_INCREMENTAL=1` silently skips closures because `rustc`'s `mir_borrowck` hook is not called on all closures (`cargo-creusot/src/main.rs:L166-167`); `Vec` capacity-overflow panics are permitted by `creusot-std` (`limitations.md:L7-17`). | Default `MirLevel::Promoted` vs. `MirLevel::Elaborated` (`--precise-drops` upgrades to `Elaborated` + `--desugar-drops` vs. `--resugar-drops`, `charon/src/options.rs:L688-708, L917-922`); excluded/opaque items are unverified axioms. | Unverified MIR-to-Caesium frontend (`refinedrust-rustc`) is in the TCB; `#[rr::trust_me]` skips body translation. |
| **Distribution & toolchain trust** | Prebuilt GitHub release bundles (`verus` + `cargo-verus` + `z3`), pinned via `source/cargo-verus/toolchain-manifests/*.toml` (e.g., `0.2026.11.22.1ce6a59.toml`). | Two-step: `cargo install --locked kani-verifier` from `crates.io` + `cargo kani setup` downloading prebuilt `kani-compiler`, CBMC, and stdlib into `~/.kani/` (`install-guide.md:L21-35`). | Source clone + `./INSTALL` script creating local Opam switch (`why3`, `why3find`) and `curl`-downloading provers (`z3`, `cvc4`, `cvc5`, `alt-ergo`, `colibri2`), or `nix shell github:creusot-rs/creusot` (`installation.md:L8-52`). | Source build via OCaml 5 / Opam + pinned Charon clone (`./charon-pin`, built via `rustup` or `nix`) or Nix flake (`aeneas/README.md:L36-67`). | Source / Opam / Zenodo archival artifacts for Rocq + Iris + custom `rustc` driver. |

#### 1.2 Notable Upstream Audit-Boundary Mechanisms

1. **Verus `--no-cheating` and Transitive Trusted Closure (`verus-lang/verus` @ `c2e19315`):**
   In `source/rust_verify/src/config.rs:L390-392` and `L904-929`, enabling `--no-cheating` rejects not only source-level assumptions (`assume`, `admit`, `#[verifier::external_body]` on functions, `assume_specification`, `#[verifier::external_fn_specification]`, `#[verifier::assume_termination]`, `#[verifier::assume_external_impl]`, and macro-generated assumptions such as `exec_spec_verified!` derived `Hash` axioms), but also **13 check-weakening CLI flags**: `--verify-root`, `--verify-module`, `--verify-only-module`, `--verify-function`, `--no-lifetime`, `--no-erasure-check`, `--no-trait-conflicts`, `--no-check-drops`, `--is-vstd`, `--is-core`, `--is-stdlib-outside-of-core`, `-V allow-inline-air`, and `-V ignore-unexpected-smt`.
   Allowed assumptions must be placed inside `#[verus::trusted]` (inherited by child items unless opted back out via `#[verus::untrusted]`, below which `trusted` cannot be re-enabled) or `#[verus::trusted(spec)]` (trusting only a function's signature and specification while keeping its body untrusted). Crucially, `source/docs/guide/src/tcb.md:L110-121` enforces **intra-crate transitive trusted closure**: every local item referenced by trusted code must also be marked trusted, preventing untrusted code edits in the same crate from silently altering definitions or invariants relied upon by trusted specifications. Note that `#[verifier::external]` is *not* blocked by `--no-cheating`, yet `tcb.md:L38-49` explicitly warns that `#[verifier::external]` on trait implementations (e.g., `unsafe impl Send for X {}`) still influences `rustc` trait resolution and therefore enters the audit surface.
2. **Creusot Closure-Omission Hazard and `TRUSTED_CODE` Lint (`creusot-rs/creusot` @ `3e9a5bf8`):**
   Because `creusot/src/callbacks.rs:L99-102` captures MIR bodies by overriding `providers.queries.mir_borrowck`, Cargo incremental compilation can skip invoking `mir_borrowck` on cached closures; `cargo-creusot/src/main.rs:L166-167` therefore hardcodes `CARGO_INCREMENTAL=0`. For escape-hatch auditing, `creusot/src/lints/trusted.rs:L6-28` registers `creusot::TRUSTED_CODE` with default level `Allow` and `@report_in_external_macro = true`, requiring downstream projects to opt into `#![deny(creusot::trusted_code)]` (or targeted `#[allow(...)]`) to audit `#[trusted]` usage—even when injected by external procedural macros.
3. **Kani Unwinding & Negative-Harness Hazards (`model-checking/kani` @ `2ab619d5`):**
   Kani's `docs/src/soundness.md:L65-68` states explicitly that bounded model-checking results are sound *only if all unwinding assertions pass*; passing `--no-unwinding-checks` or `--no-default-checks` (`kani-driver/src/args/mod.rs:L607-631`) silently turns Kani into an unsound bug-finder. Furthermore, `docs/src/reference/attributes.md:L70-74` documents that `#[kani::should_panic]` succeeds whenever *any* check of class `panic` fails, so an unintended earlier panic (e.g., integer overflow or slice bounds) can mask the intended panic path.
4. **Charon Host-vs-Target Disambiguation and Drop-Glue Precision (`AeneasVerif/charon` @ `9b4e63c0`):**
   When wrapping Cargo via `RUSTC_WRAPPER`, `charon/src/bin/charon/main.rs:L343-347` always appends `--target <HOST_TARGET>` when the user did not specify `--target`, because Cargo omits `--target` for host-executed `build.rs` and `proc-macro` crates and includes `--target` for target crates—enabling `charon-driver` to separate them cleanly. On `Drop` semantics, `charon/src/options.rs:L656-657, L688-708, L917-922` distinguishes `MirLevel::Promoted` from `MirLevel::Elaborated`, upgrading automatically to `Elaborated` when `--precise-drops` is enabled and rejecting mutually incompatible `--desugar-drops` + `--resugar-drops` combinations.

---

### 2. `gittuf`, `cargo-vet`, and Anti-Rollback Invariants for Content-Addressed TCB Sign-Off

Basis: normative + source + derived

#### 2.1 `gittuf`: Non-Self-Weakening Delegation, Offline Verification, and Commit-Rewriting Merges

In `gittuf/gittuf` (`f05be50b86dea05f961bde54761d09bd18f4c56c`; Yelgundhalli et al., NDSS 2025, `DOI: 10.14722/ndss.2025.241008`), repository security policy and activity logs are stored inside Git's own content-addressed object store under four custom references (`internal/policy/policy.go:L28-48`, `docs/design-document.md:L144-160, L283, L472`):

- `refs/gittuf/policy`: Commit history of DSSE-signed TUF-style policy snapshots (`root.json`, primary `targets.json`, and delegated rule files `<rule>.json`).
- `refs/gittuf/policy-staging`: Staging ref for multi-party threshold signature collection before applying (`policy` must be an ancestor of `policy-staging`, `ErrNotAncestor`, `policy.go:L55`).
- `refs/gittuf/reference-state-log` (RSL): Linear hash-chained commit graph (each commit points to the empty Git tree `4b825dc642cb6eb9a060e54bf8d69288fbee4904`, `docs/design-document.md:L441`) containing signed **RSL Reference Entries** (`ref`, `targetID`, `number`, plus optional GAP-7 `custom.<ns>/<name>` fields) and **RSL Annotation Entries** (`entryID`, `skip: true|false`, base64 message).
- `refs/gittuf/attestations`: Detached multi-signer authorizations stored as signed `in-toto` v1 statements (`reference-authorizations/`, predicate type `https://gittuf.dev/reference-authorization/v<VERSION>`, and GitHub PR approvals `https://gittuf.dev/github-pull-request-approval/v0.1`).

**Why a Delegate Cannot Self-Weaken or Escalate Scope (`internal/policy/policy.go:L502-635, L760-815`):**
1. **Strict Root Separation:** `root.json` defines only the `rootOfTrust` threshold key set (which must sign subsequent Root versions using the *prior* Root's threshold, `docs/design-document.md:L166-171`), the primary `targets` threshold signers, optional trusted GitHub App keys (`State.Verify`, `policy.go:L592-620`), and global rules (`GlobalRuleThreshold`, `GlobalRuleBlockForcePushes`). No delegated rule file has authority to modify `root.json`, `targets.json`, or global rules.
2. **Scoped Depth-First Delegation Walk:** `findVerifiersForPathIfProtected(path)` (`policy.go:L502-581`) begins strictly at the verified primary `targets` role and traverses delegated rule files depth-first *only* when `delegation.Matches(path)` holds for the queried `git:` ref or `file:` path, tracking `seenRoles` to prevent cycles and respecting `IsLastTrustedInRuleFile()` termination. Consequently, a delegate authorized for `file:foo/*` can only sub-delegate authority for paths matching `file:foo/*` (or subsets thereof); rules it writes for `file:tcb/*` or `git:refs/heads/main` are never reached during evaluation of those paths.
3. **Unreachable Metadata & Rollback Rejection:** `State.Verify` rejects any dangling/unreachable delegation file (`ErrDanglingDelegationMetadata`, `policy.go:L52, L590-591`), and policy state transitions verify monotonic versions across Root, primary `targets`, and *every* delegated rule file—rejecting both version decreases and silent deletion of an existing delegated rule file with `ErrMetadataRollbackDetected` (`policy.go:L760-815`).
4. **Offline Verification Without Trusting GitHub Rulesets:** Because `refs/gittuf/*` lives in standard Git objects synced over ordinary Git remotes (`docs/design-document.md:L531-538`), any client or CI verifier pulls `refs/gittuf/*` and replays the RSL and DSSE signatures locally without trusting GitHub branch protection, GitHub Rulesets, or repository admin permissions. Note an important design nuance (`docs/design-document.md:L199-207`): unlike standard TUF (default-deny), `gittuf` is **restriction-based**—any namespace matching no explicit rule falls through to an implicit `allow-rule`.

**Interaction with GitHub Merge Queue and Squash-and-Merge Commit Rewriting:**
Squash-and-merge, rebase-merge, and GitHub Merge Queue all **synthesize new commit objects** with different parent hashes, commit timestamps, and committer fields than the PR branch commits originally reviewed or signed by humans. Any scheme that binds human sign-off to a *commit SHA* breaks immediately on squash-merge or Merge Queue re-parenting. `gittuf` addresses this via two mechanisms (`docs/design-document.md:L482-502`, `internal/policy/verify.go:L943-973`, `docs/gaps/6/README.md`, `docs/gaps/2/README.md`):
- **Tree-ID Binding (`FromTargetID` -> `ToTargetID = commitInfo.TreeID`):** For branch updates, a `ReferenceAuthorization` or GitHub PR approval attestation does **not** bind to the rewritten merge commit SHA; instead, `ToTargetID` records the **pre-computed resulting Git tree ID (`gitTree`)**, and `verify.go:L956-964` extracts `commitInfo.TreeID` from the landed commit when matching attestations. If a squash-merge produces the exact reviewed tree over `FromTargetID`, the approval remains valid despite commit-hash rewriting.
- **Rewritten-History and Merge-Queue Limitations:**
  - In a **GitHub Merge Queue** with concurrent queued PRs, PR #2 is rebased onto PR #1's new base commit *after* PR #2 was approved, changing both `FromTargetID` and the merged root `TreeID` even when PR #2's diff touches disjoint paths. A root-tree attestation `(FromTargetID, RootTreeID)` computed against the pre-queue base is therefore invalidated by concurrent merges unless re-attested against the post-merge base (or scoped to a canonical **subtree hash** of the protected paths rather than the whole-repository root tree).
  - When branch history is rewritten after RSL entries were recorded, `gittuf rsl skip-rewritten` (`docs/cli/gittuf_rsl_skip-rewritten.md`) emits a signed `RSL Annotation Entry` (`skip: true`) to ignore orphaned entries.
  - When a forge or GitHub App acts as the signer recording PR approvals or creating RSL entries (GAP-2 configurations C/D/E and GAP-6), the forge/app enters the trust boundary for *identity attribution* (whether the named approver actually clicked Approve), even though its attestations are logged transparently in `refs/gittuf/attestations` (`docs/gaps/6/README.md:L123-155`).

#### 2.2 `cargo-vet`: Delta Sign-Off, Non-Overridable Violations, and Scoped Non-Transitive Imports

In `mozilla/cargo-vet` (`edb2365bdba26f4b68a9541e965e3cd1fd16da11`), third-party dependency verification lives in a repository-tracked `supply-chain/` directory (`audits.toml`, `config.toml`, `imports.lock`) and establishes four directly transferable audit-log primitives (`book/src/audit-entries.md`, `book/src/algorithm.md`, `book/src/audit-criteria.md`, `book/src/importing-audits.md`):

1. **Full vs. Incremental Delta Audits (`version` vs. `delta = "v1 -> v2"`):** An auditor certifies either an entire crate version (`version = "1.0.0"`) or an incremental diff (`delta = "1.0.0 -> 1.0.1"`) attesting that the criteria are *preserved* across the transition (`audit-entries.md:L11-24`). `src/resolver.rs` (`algorithm.md:L460-535`) constructs a directed `AuditGraph` per crate where `version` entries are edges from a synthetic Root Version and `delta` entries are directed edges (which may go forward or backward, `1.0.1 -> 1.0.0`). A target version passes for criterion $C$ iff a path exists from the Root Version to the target version in the graph of edges satisfying $C$ (or any criterion implying $C$).
2. **Non-Overridable Negative Records (`violation`):** A `violation` entry (`VersionReq` range) immediately fails `cargo vet` *even if* the crate version appears in `exemptions` or is imported with a positive audit (`audit-entries.md:L26-35`, `algorithm.md:L447-455`), treating audit/violation contradictions as integrity errors.
3. **Criteria Implication Lattices:** Criteria compose via `implies` (e.g., built-in `safe-to-deploy` implies `safe-to-run`; Google's `ub-risk-0` through `ub-risk-4` + `-thorough` variants form a linear implication chain with explicit rejection tier `ub-risk-4`, `audit-criteria.md:L55-68`), and policies can relax or tighten criteria per dependency (`dependency-criteria`).
4. **Explicit, Non-Transitive Imports:** `[imports.<peer>]` merges remote `audits.toml` sets cached in `imports.lock` (frozen under `--locked`), with explicit `criteria-map` translation for custom foreign criteria. Crucially, imports are **strictly non-transitive** (`importing-audits.md:L18-22`): trusting peer $A$'s audits never implicitly imports peers trusted by $A$, keeping delegation depth bounded at 1 and easy to audit.

**Mapping to Content-Addressed TCB Tree-Hash Sign-Off (Derived):**
Replacing crate SemVer strings with canonical content-addressed TCB subtree hashes $H$ maps `cargo-vet` directly onto TCB governance:
- `version = H_0` $\leftrightarrow$ full initial audit signing off TCB tree hash $H_0$;
- `delta = "H_old -> H_new"` $\leftrightarrow$ incremental human diff sign-off certifying that the diff from $H_{\text{old}}$ to $H_{\text{new}}$ preserves TCB soundness invariants;
- `violation = H_bad` $\leftrightarrow$ non-overridable revocation of any TCB tree hash discovered to contain a soundness defect;
- `criteria` $\leftrightarrow$ distinct review roles (e.g., `tcb-semantics`, `tcb-crypto`, `tcb-build-isolation`).

#### 2.3 Rollback, Freeze, and Mix-and-Match Threats to Content-Addressed TCB Sign-Off

Basis: derived + normative (TUF threat model, `gittuf` rollback checks)

A tempting simplification of content-addressed TCB governance is a **stateless allowlist check**:
$$\text{NaiveCheck}(H_{\text{cur}}) \iff H_{\text{cur}} \in \text{ApprovedHashes}$$
This stateless predicate is **cryptographically broken** against three classic TUF attack classes:

1. **Rollback (Downgrade) Attack:** Suppose TCB tree hash $H_1$ was legitimately approved at $t_1$, later discovered to have a soundness bug, and patched to $H_2$ (approved at $t_2$). Under `NaiveCheck`, $H_1$ remains in `ApprovedHashes` (and a signed approval attestation for $H_1$ still verifies offline!). An attacker with ordinary PR/branch-write access (or a compromised CI/mirror) reverts the TCB subtree to $H_1$—introducing zero unapproved bytes—and `NaiveCheck(H_1)` passes, silently re-enabling the patched soundness bug. Note that `cargo-vet`'s bidirectional delta graph (`1.0.1 -> 1.0.0`, `algorithm.md:L527`) would similarly permit a downgrade unless coupled with a `violation` entry or monotonic version floor!
2. **Freeze Attack:** If the policy/revocation file (`ApprovedHashes` / `RevokedHashes`) has no monotonic sequence number or short expiration window, an attacker controlling transport or ref updates serves an older signed policy snapshot from before $H_1$ was revoked, keeping $H_1$ accepted indefinitely.
3. **Mix-and-Match Attack:** If approvals are recorded independently per file or per TCB module (e.g., `H(semantics_v2)` and `H(driver_v1)` approved separately), an attacker pairs an updated component with an incompatible older component whose cross-boundary invariant no longer holds—even though every individual file hash is in `ApprovedHashes`.

**Required Anti-Rollback Invariants (Derived):**
To close all three attacks simultaneously, a TCB sign-off verifier checking a candidate state $H_{\text{cur}}$ against the previously accepted base state $H_{\text{base}}$ (or minimum trusted policy epoch $e_{\min}$) MUST enforce:

1. **Atomic Root-Tree Binding (Anti-Mix-and-Match):** Sign-offs bind to a **single canonical root digest** $H = \text{TreeHash}(\text{TCB\_manifest})$ covering every file, version pin, and verifier configuration in the TCB atomically—never disjoint per-file allowlists.
2. **Directed Forward-Transition or Strictly Monotonic Epoch (Anti-Rollback):**
   $$\text{ValidTCB}(H_{\text{base}}, H_{\text{cur}}, R, \mathcal{A}) \iff \Big(H_{\text{cur}} = H_{\text{base}} \;\vee\; \exists \sigma \in \mathcal{A}.\;\text{Verify}(\sigma, H_{\text{base}} \to H_{\text{cur}})\Big) \;\wedge\; H_{\text{cur}} \notin R$$
   Equivalently, in a release/policy-manifest model (mirroring `gittuf`'s `ErrMetadataRollbackDetected` and TUF `root`/`snapshot` version numbers), each signed TCB manifest carries a strictly monotonic integer `epoch` $e_{\text{cur}}$ and verification requires $(e_{\text{cur}} = e_{\text{base}} \wedge H_{\text{cur}} = H_{\text{base}}) \vee (e_{\text{cur}} > e_{\text{base}} \wedge \text{SignedTransition})$ plus $H_{\text{cur}} \notin R$. Crucially, **delta edges are strictly directed forward** ($H_{\text{old}} \to H_{\text{new}}$ does not authorize $H_{\text{new}} \to H_{\text{old}}$), and reverting a TCB commit requires an explicit new forward-signed transition (or emergency root-signed rollback attestation) so rollbacks can never occur silently.
3. **Freshness / Monotonic Policy State (Anti-Freeze):** The verifier tracks a locally persisted monotonic policy sequence/RSL tip (or TUF-style short-lived timestamp/snapshot expiration) so stale revocation sets $R$ cannot be replayed.

---

### 3. Split-Repo vs. Monorepo Governance, Independent Rebuilders, and Human Review Literature

Basis: source + documentation + literature

#### 3.1 Physical TCB Separation and External Auditability Case Studies

| System / Case Study | Pinned Identity | Topology & Coupling Mechanism | TCB Governance Lesson |
| :--- | :--- | :--- | :--- |
| **`seL4` Kernel vs. `l4v` Proofs + Binary Translation Validation** | `seL4/seL4` (`6afa59fb`), `seL4/l4v` (`302d892d`), `seL4/verification-manifest` (`2bd73f43`), Sewell et al. PLDI 2013 (`10.1145/2462156.2462183`) | **Split repositories** pinned atomically via `repo` XML manifest (`default.xml` pins exact commits for `seL4`, `l4v`, `graph-refine`, `isabelle` `Isabelle2025-2`, `HOL`, `polyml`). | Decouples high-churn proof engineering (`l4v`) from the small C microkernel (`seL4`) while preserving exact cross-repo reproducibility; `graph-refine` binary translation validation removes the optimizing C compiler (GCC) from the binary TCB altogether. |
| **Lean 4 Kernel vs. `mathlib4`** | `leanprover/lean4` (`5e4354da`), `leanprover-community/mathlib4` (`c023b122`) | **Split repositories** coupled via a single 1-line `lean-toolchain` pin (`leanprover/lean4:v4.37.0-rc2`). | Thousands of `mathlib4` proof PRs cannot touch or dilute review of the Lean 4 C++ kernel; toolchain upgrades occur at explicit, discrete version boundaries. |
| **Sigstore `root-signing`** | `sigstore/root-signing` (`76fb0864`) | **Dedicated TUF root repository** (`metadata/`, `targets/trusted_root.json`, `tuf-on-ci`) separate from all Sigstore client/server repos. | Isolates offline hardware-key threshold signing ceremonies (5 named community keyholders, `README.md:L31-43`) from high-velocity application code, keeping root-repo diffs tiny and strictly auditable. |
| **CompCert & Csmith Empirical Bug Distribution** | Leroy CACM 2009 (`10.1145/1538788.1538814`), Yang et al. PLDI 2011 (`10.1145/1993498.1993532`) | Formally verified middle-end/back-end passes in Coq paired with an unverified OCaml C front-end. | Csmith randomized differential testing (>325 bugs reported across C compilers, including 79 in GCC and >200 in LLVM) found **zero wrong-code bugs in CompCert's formally verified middle-end**; *every* bug found in CompCert lived in its **unverified front-end** (parsing, implicit conversions, elaboration) or unverified external boundary—empirical proof that defects concentrate in the unverified TCB perimeter. |
| **Bitcoin Core Guix & `guix.sigs`** | `bitcoin/bitcoin` (`f3136990`, `contrib/guix/`), `bitcoin-core/guix.sigs` (`a1eea776`) | **Bootstrappable GNU Guix** deterministic cross-compilation + **separate attestation repository** (`guix.sigs`) holding per-builder PGP keys (`/builder-keys/<signer>.gpg`) and detached `noncodesigned` / `all.SHA256SUMS.asc` attestations. | Removes opaque prebuilt toolchains and single-CI-runner trust: independent builders reproduce identical binaries from source-bootstrapped toolchains and publish signed attestations to a dedicated audit repo. |
| **Debian / Arch `rebuilderd`** | `kpcyrd/rebuilderd` (`ade3aa81`) | **Continuous independent rebuilder** daemon monitoring published distribution repositories, rebuilding packages from source, and publishing `diffoscope` reports. | Shifts trust from "trust the official build farm" to multi-rebuilder consensus: users verify that independent rebuilders reproduce 100% of consumed binaries before trusting distributed packages. |

**Split-Repo vs. Monorepo Trade-Offs (Derived):**
- **Split-repo** (seL4, Lean 4/`mathlib4`, Sigstore `root-signing`, Bitcoin `guix.sigs`) provides **hard physical isolation** of permissions, commit history, CI credentials, and review cadence, eliminating accidental diff contamination—at the cost of explicit manifest/pin synchronization (`default.xml`, `lean-toolchain`) and two-PR atomic changes when TCB interfaces evolve.
- **Monorepo** avoids cross-repo pin drift and simplifies atomic refactors across TCB and non-TCB code—but *only* achieves equivalent auditability if enforced by **cryptographic path-scoped delegation** (`gittuf` `file:` rules + anti-rollback subtree hashes) and **strict diff partitioning** so TCB changes are never bundled with bulk non-TCB or generated/lockfile churn.

#### 3.2 Empirical Human Code-Review Literature: Diff Size, Noise, and Trunk vs. Release-Time Sign-Off

Basis: literature + derived

Three landmark empirical software-engineering studies establish quantitative bounds on human code review that directly govern TCB sign-off cadence:

1. **The 200–400 LOC Defect-Detection Cliff (SmartBear / Cisco Study — Cohen, Teleki, & Brown, *Best Kept Secrets of Peer Code Review*, 2006):** Analyzing 2,500+ lightweight peer reviews at Cisco Systems (3.2M LOC total), Cohen et al. observed that reviewers achieve high defect-discovery yield (~70–90% of present defects) only when inspecting **200–400 LOC per sitting** at an inspection pace **below ~500 LOC/hour** and for **no longer than 60–90 minutes**. Beyond ~400 LOC or ~60 minutes, defect-detection density drops precipitously as cognitive saturation leads to skimming and rubber-stamping.
2. **Understanding as the Primary Bottleneck (Bacchelli & Bird, ICSE 2013, `DOI: 10.1109/ICSE.2013.6606617`):** Studying modern code review at Microsoft via qualitative interviews, surveys, and review-comment classification, Bacchelli and Bird demonstrated that **code and change understanding**—comprehending *why* a change is safe and its system-wide interactions—is the dominant challenge of review, far outweighing syntactic defect scanning. Tangled changes, insufficient context, and noisy diffs directly impair comprehension and degrade defect finding.
3. **Cross-Industry Convergence on Small Incremental Reviews (Rigby & Bird, ESEC/FSE 2013, `DOI: 10.1145/2491411.2491444`):** Comparing peer review across Google/Android, Microsoft (Bing, Office, SQL Server), AMD, Apache, and Linux, Rigby and Bird found independent convergence across diverse corporate and OSS projects onto **small, frequent, asynchronous reviews** (with median change sizes around **11–32 lines changed** in mature OSS/industry workflows) and two reviewers as the high-efficiency sweet spot.

**Derived Governance Consequence (Trunk Delta Sign-Off vs. Release-Time Bulk Audit):**
Accumulating TCB edits across weeks of development and deferring human sign-off to release time reliably produces multi-thousand-LOC diffs intertwined with dependency/lockfile bumps and generated artifacts—pushing human auditors an order of magnitude past the 200–400 LOC comprehension cliff. Continuous **trunk-time delta sign-off** (requiring small, isolated TCB PRs and partitioning generated/lockfile manifests from handwritten TCB logic) keeps every audit step inside the empirical high-yield window, while a release-time check need only verify the chain of already-audited trunk transitions and the absence of revocations.

---

### 4. Empirical Measurement: Rust TCB Crate-Dependency Footprint and `build.rs` / `proc-macro` Amplification

Basis: execution (`support/measure_crate_footprints.py`, `support/crate-footprints-x86_64-linux.json`)

Every external crate added to a Rust TCB component expands two distinct attack and audit surfaces beyond ordinary runtime Rust code:
- **`build.rs` (`custom-build` targets):** Arbitrary host executables compiled and run with full developer/CI filesystem and environment privileges *before* `rustc` compiles the crate; often invokes external C compilers/linkers (`cc`, `libgit2-sys`, `aws-lc-sys`, `ring`, `openssl-sys`).
- **`proc-macro` targets:** Arbitrary host dynamic libraries loaded into `rustc` during compilation with full power to rewrite Rust token streams—and, as Section 1 showed, bypassed by most Rust verifiers (`Kani`, `Creusot`, `Charon`, `Verus` non-opted-in deps).

#### 4.1 Measured Transitive Footprints (`x86_64-unknown-linux-gnu`, `2026-12-10`)

Measured with `rustc 1.102.0-nightly (3ef0c22cd 2026-11-11)` and `cargo 1.102.0-nightly (c07ac2c4d 2026-11-06)` via `cargo metadata --format-version 1 --filter-platform x86_64-unknown-linux-gnu`, counting normal + build transitive dependencies reachable from the root crate (excluding dev-dependencies):

| Configuration / Crate Set | Resolved Root Version(s) | Transitive Crates | `build.rs` (`custom-build`) | `proc-macro` Crates | Notable `build.rs` / `proc-macro` Amplifiers |
| :--- | :--- | ---: | ---: | ---: | :--- |
| **`std`-only (zero external deps)** | *(none)* | **0** | **0** | **0** | *(none)* |
| `anyhow` (`1`) | `anyhow 1.0.105` | 1 | 1 | 0 | `build.rs`: `anyhow` (backtrace probing) |
| `serde` (`default-features = false`, no derive) | `serde 1.0.230` | 2 | 2 | 0 | `build.rs`: `serde`, `serde_core` |
| `clap` (`default-features = false, features = ["std"]`) | `clap 4.6.10` | 4 | 0 | 0 | *(0 `build.rs`, 0 `proc-macro`)* |
| `thiserror` (`2`) | `thiserror 2.0.21` | 6 | 3 | 1 | `proc-macro`: `thiserror-impl`; `build.rs`: `proc-macro2`, `quote`, `thiserror` |
| `sha2` (`0.10`) | `sha2 0.10.9` | 9 | 1 | 0 | `build.rs`: `generic-array` |
| `serde` (`derive`) + `serde_json` (`1`) | `serde 1.0.230`, `serde_json 1.0.157` | 11 | 6 | 1 | `proc-macro`: `serde_derive`; `build.rs`: `proc-macro2`, `quote`, `serde`, `serde_core`, `serde_json`, `zmij` |
| `toml` (`0.8`) | `toml 0.8.23` (`serde 1.0.230`) | 12 | 2 | 0 | `build.rs`: `serde`, `serde_core` |
| `clap` (`features = ["derive"]`) | `clap 4.6.10` | 17 | 2 | 1 | `proc-macro`: `clap_derive`; `build.rs`: `proc-macro2`, `quote` |
| `rustls` (`0.23`) | `rustls 0.23.48` | 22 | 5 | 0 | `build.rs`: `aws-lc-rs`, `aws-lc-sys`, `libc`, `ring`, `rustls` (native C/asm build scripts) |
| `ed25519-dalek` (`2`) | `ed25519-dalek 2.2.0` (`sha2 0.10.9`) | 32 | 7 | 1 | `proc-macro`: `curve25519-dalek-derive`; `build.rs`: `curve25519-dalek`, `generic-array`, `libc`, `proc-macro2`, `quote`, `serde`, `serde_core` |
| `git2` (`0.20`) | `git2 0.20.4` | 51 | 11 | 4 | `build.rs` compiles C libraries (`libgit2-sys`, `libssh2-sys`, `libz-sys`, `openssl-sys`); 4 ICU/display `proc-macro`s |
| `reqwest` (`rustls-tls`, no default features) | `reqwest 0.12.28`, `rustls 0.23.48` | 102 | 15 | 5 | `build.rs`: `ring`, `rustls`, `quinn`, `httparse`, `icu_*`, etc.; 5 `proc-macro`s |
| `gix` (`0.70`, default features) | `gix 0.70.0` | 172 | 19 | 9 | 19 `build.rs` + 9 `proc-macro`s (`jiff-static`, `maybe-async`, `multiversion_no_op`, `rustversion`, `thiserror-impl`, `displaydoc`, `yoke/zerofrom/zerovec-derive`) |
| **Composite A:** CLI + TOML/JSON + SHA-256 + Ed25519 | `clap`(derive), `serde`+`serde_json`, `toml`, `anyhow`, `sha2`, `ed25519-dalek` | **61** | **10** | **3** | Typical offline verifier CLI using idiomatic derive crates |
| **Composite B:** Composite A + `git2` + `reqwest`(`rustls`) | *(above)* + `git2 0.20.4`, `reqwest 0.12.28` | **160** | **24** | **8** | Adds C/libgit2/OpenSSL build scripts + full HTTP/TLS stack |
| **Composite C:** Composite A + `gix` | *(above)* + `gix 0.70.0` | **220** | **24** | **12** | Pure-Rust Git avoids C `libgit2-sys` yet *quadruples* crate count vs. `git2` |

#### 4.2 Quantitative Takeaways for Minimal-TCB Rust Tooling

1. **Derive macros carry an immediate compile-time code-execution tax:** Enabling `derive` on `clap` alone expands the dependency graph by **4.25x** (`4 -> 17` crates) and shifts from `0` `build.rs` / `0` `proc-macro` to `2` `build.rs` + `1` `proc-macro`. Enabling `derive` on `serde` + `serde_json` jumps from `2` crates / `0` `proc-macro` to `11` crates / `6` `build.rs` / `1` `proc-macro`.
2. **In-process Git and HTTP clients dominate TCB crate volume:** Pulling `gix` or `git2` + `reqwest` into a trusted verifier binary expands the audited crate graph from `0` (`std`-only) or `~1–12` (handwritten/minimal deps) to **160–220 transitive crates, 24 build scripts, and 8–12 procedural macros**. Architectures that keep network/Git transport *outside* the TCB (e.g., shelling out or consuming canonical serialized inputs/bundles verified by a zero-dependency or minimal-dependency `std`-only core) eliminate >95% of this third-party compile-time and runtime TCB surface.

## Boundaries

- **Not examined:**
  - Live execution of `verus`, `kani`, `creusot`, `aeneas`, `refinedrust`, `gittuf`, or `cargo-vet` verification pipelines on full multi-crate production repositories; Section 1 and Section 2 claims rest on primary source inspection, normative specifications, and documentation at the pinned commits rather than end-to-end execution of each verifier.
  - Non-Linux target triples (`x86_64-pc-windows-msvc`, `aarch64-apple-darwin`) for Section 4 crate-footprint measurements; Windows targets typically pull additional `windows-sys` / `windows-targets` crates and build scripts, so the `x86_64-unknown-linux-gnu` counts are a lower bound for multi-platform workspaces.
  - Newer major versions available on `crates.io` at measurement time (e.g., `toml 1.x`, `sha2 0.11`, `ed25519-dalek 3.x`, `gix 0.91`, `git2 0.21`, `reqwest 0.13`)—the measured table pins the exact resolved versions (`toml 0.8.23`, `sha2 0.10.9`, `ed25519-dalek 2.2.0`, `gix 0.70.0`, `git2 0.20.4`, `reqwest 0.12.28`) to match widely deployed ecosystem baselines.
  - Binary size, LOC counts, or `unsafe` block counts inside the measured third-party crates; crate, `build.rs`, and `proc-macro` counts measure supply-chain and compile-time-execution surface, not total source LOC.
- **Known not to apply:**
  - `gittuf`'s restriction-based policy model (`allow-rule` fallback for unprotected paths) does **not** provide TUF's default-deny guarantee for files outside explicit `file:` rules; a TCB protection policy using `gittuf` must explicitly cover every TCB path (and verify no unguarded path influences the build).
  - `gittuf`'s root-tree `ReferenceAuthorization` (`FromTargetID -> RootTreeID`) does **not** automatically survive concurrent GitHub Merge Queue rebases that change unrelated files in the root tree; queue-tolerant approvals require either post-rebase re-attestation or subtree-hash-scoped sign-off over only the protected TCB directory.
  - Verus `--no-cheating` does **not** guarantee that all crates or functions in a workspace were verified—only that opted-in (`verify = true` and `verus!`/`#[verus_verify]`) code contains no unconfessed assumptions outside `#[verus::trusted]`.
  - Passing `cargo vet` confirms only that audited edges exist in `audits.toml`; without explicit `violation` entries or a monotonic minimum-version floor, `cargo-vet`'s bidirectional `delta` graph does **not** prevent downgrades to older audited crate versions.
- **Unknown:**
  - Whether external community tools outside `verus-lang/verus` implement standalone `verus-audit` static AST scanners; upstream `verus-lang/verus` @ `c2e19315` has no `verus --audit` subcommand and instead implements `--no-cheating` + `#[verus::trusted]` directly in `rust_verify`.
  - Exact live reproducibility percentages on `reproduce.debian.net` at `2026-12-10` (not fetched live; only `kpcyrd/rebuilderd` architecture at `ade3aa81` was inspected).
- **Unsupported:**
  - `Kani` (`2ab619d5`) explicitly does not support verifying `proc-macro` targets, concurrent data races, Stacked/Tree Borrows aliasing violations, or inline assembly.
  - `Creusot` (`3e9a5bf8`) does not support verifying `proc-macro` or `custom-build` targets via `cargo-creusot`, nor `CARGO_INCREMENTAL=1` (due to skipped `mir_borrowck` hooks on closures).
  - `cargo-vet` (`edb2365b`) intentionally does not support transitive `[imports]`.

## Evidence

- **Primary Upstream Repositories & Exact Source Locations (inspected `2026-12-10`):**
  - `verus-lang/verus` @ `c2e19315d036cd0764d30c7f1b487ef10695bbdc`:
    - `source/rust_verify/src/config.rs:L50-51, L382-392, L904-933` (`OPT_NO_CHEATING`, 13 disallowed weakening flags under `--no-cheating`).
    - `source/docs/guide/src/tcb.md:L1-161` (assumption mechanisms, `#[verifier::external]` trait-impl caveat, `#[verus::trusted]`/`#[verus::untrusted]`/`#[verus::trusted(spec)]`, transitive intra-crate trusted closure).
    - `source/docs/guide/src/verus-guarantees.md:L1-68`, `source/docs/guide/src/overflow.md:L1-57`, `source/docs/guide/src/static.md:L1-20`, `source/docs/guide/src/cargo_verus.md:L1-234`.
    - `source/cargo-verus/src/subcommands.rs:L18-31, L615-715` (`RUSTC_WRAPPER`, `CARGO_UNSTABLE_CHECKSUM_FRESHNESS`, `CARGO_DEFAULT_LIB_METADATA`, `verify = true` gating), `source/cargo-verus/src/metadata.rs:L11-50` (`VerusMetadata`, `trusted_crates`), `source/cargo-verus/toolchain-manifests/`.
  - `model-checking/kani` @ `2ab619d529aca4f3f24a175a4874adc0ae5b3f02`:
    - `docs/src/soundness.md:L1-114` (default vs. opt-in `-Z` checks, aliasing/data-race/asm exclusions, bounded unwinding soundness requirement, 16-bit CBMC `--object-bits` limit).
    - `docs/src/reference/attributes.md:L51-251` (`#[kani::should_panic]` any-panic limitation, `#[kani::unwind(N)]`, `#[kani::stub]`).
    - `kani-driver/src/args/mod.rs:L253-255, L414-416, L607-631` (`--default-unwind`, `--unwind`, `overflow_on()`, `unwinding_on()`).
    - `kani-driver/src/call_cargo.rs:L143-278, L615-686` (`RUSTC`, `target/kani/<triple>/debug`, `--profile test`, `TargetKind::ProcMacro` skipping).
    - `docs/src/install-guide.md:L1-60` (`cargo install --locked kani-verifier` + `cargo kani setup`).
  - `creusot-rs/creusot` @ `3e9a5bf8000b59f31458c2ef5bcc28b88b7d711e`:
    - `creusot/src/lints/trusted.rs:L6-29` (`creusot::TRUSTED_CODE`, default `Allow`, `@report_in_external_macro = true`).
    - `cargo-creusot/src/main.rs:L97-110, L153-175` (supported `TargetKind`s, `RUSTC`, `CARGO_INCREMENTAL=0` closure-hook comment).
    - `creusot/src/callbacks.rs:L88-120` (`mir_built` & `mir_borrowck` query overrides).
    - `creusot-args/src/options.rs:L42-81` (`--erasure-check=warn|error|no`).
    - `guide/src/limitations.md:L1-42`, `guide/src/installation.md:L1-60`.
  - `AeneasVerif/aeneas` @ `0a8562fa5bf989a4ecfd7d89af51f6b70509142b`: `README.md:L12-90` (OCaml 5 / Opam + `./charon-pin` + `charon cargo --preset=aeneas`).
  - `AeneasVerif/charon` @ `9b4e63c09acd66c161d1402c8f16f0fc720e2985`:
    - `charon/src/bin/charon/main.rs:L8-27, L321-385, L454-460` (`RUSTC_WRAPPER`, forced `--target <HOST_TARGET>` for `proc-macro`/`build.rs` detection, `--sysroot=miri`, `cargo --unit-graph`).
    - `charon/src/options.rs:L644-763, L917-922, L1016-1050, L1118` (`--preset=aeneas`, `MirLevel::Promoted` vs. `Elaborated`, `--precise-drops`, `--desugar-drops`, `--resugar-drops`, `#[charon::opaque]`, `--opaque`, `--exclude`).
  - `RefinedRust`: Gäher et al., PLDI 2024 (`DOI: 10.1145/3656422`), POPL 2026 (`DOI: 10.1145/3839484`), Zenodo archive `21636474` (`sha256: 34573bac60de68c3597c23136cd5221a7129f89a24b69340f8e361750f331d53`).
  - `gittuf/gittuf` @ `f05be50b86dea05f961bde54761d09bd18f4c56c`:
    - `docs/design-document.md:L142-289, L428-595, L700-780` (refs, Root/Targets/delegations, implicit `allow-rule`, RSL entries & empty tree, `ReferenceAuthorization` tree-ID binding).
    - `internal/policy/policy.go:L28-58, L502-635, L760-815` (`PolicyRef`, `PolicyStagingRef`, `findVerifiersForPathIfProtected`, `State.Verify`, `ErrDanglingDelegationMetadata`, `ErrMetadataRollbackDetected`).
    - `internal/policy/verify.go:L943-1040, L1175-1385` (`commitInfo.TreeID` matching, GitHub PR approval attestations, global threshold & block-force-push rules).
    - `docs/cli/gittuf_rsl_skip-rewritten.md`, `docs/cli/gittuf_verify-mergeable.md`, `docs/gaps/2/README.md`, `docs/gaps/6/README.md`, `docs/gaps/7/README.md`.
  - `mozilla/cargo-vet` @ `edb2365bdba26f4b68a9541e965e3cd1fd16da11`:
    - `book/src/audit-entries.md:L1-54` (`version`, `delta`, `violation` overriding `exemptions`).
    - `book/src/algorithm.md:L1-54, L447-591` (`AuditGraph`, violation integrity check, bidirectional delta edges).
    - `book/src/audit-criteria.md:L1-70`, `book/src/built-in-criteria.md:L1-19`, `book/src/importing-audits.md:L1-45`, `book/src/config.md:L1-100`.
  - Split-repo & independent-rebuilder case studies:
    - `seL4/seL4` @ `6afa59fbcddffdb7029ab5559c10a0cad5caaa74`, `seL4/l4v` @ `302d892d9c2061cf81a74658fa692616c978b505` (`README.md`), `seL4/verification-manifest` @ `2bd73f43c1e60a995ab247ed6df825b8ff2474a5` (`default.xml`).
    - `leanprover/lean4` @ `5e4354dad84268120db5611aac22741f655109ad`, `leanprover-community/mathlib4` @ `c023b122913af98d2d33f8f20ace221de3b6688b` (`lean-toolchain`).
    - `sigstore/root-signing` @ `76fb086487d6f3777a43a4c058f4f19b8383d7c8` (`README.md:L1-65`).
    - `bitcoin/bitcoin` @ `f3136990412781b6d7e95ee34d405712fe6559a8` (`contrib/guix/README.md`), `bitcoin-core/guix.sigs` @ `a1eea776d3eba1e292ed97e40ee345fc83930a4d` (`README.md`).
    - `kpcyrd/rebuilderd` @ `ade3aa81604b59410e39f04b10707c4ad26bc56a` (`README.md`).
- **Primary Peer-Reviewed & Empirical Literature:**
  - Aditya Sirish A Yelgundhalli, Patrick Zielinski, Reza Curtmola, Justin Cappos, *"Rethinking Trust in Forge-Based Git Security"* (`gittuf`), NDSS 2025, `DOI: 10.14722/ndss.2025.241008`.
  - Thomas Sewell, Magnus O. Myreen, Gerwin Klein, *"Translation Validation for a Verified OS Kernel"*, PLDI 2013, `DOI: 10.1145/2462156.2462183`.
  - Xavier Leroy, *"Formal Verification of a Realistic Compiler"*, Communications of the ACM 52(7), 2009, `DOI: 10.1145/1538788.1538814`.
  - Xuejun Yang, Yang Chen, Eric Eide, John Regehr, *"Finding and Understanding Bugs in C Compilers"*, PLDI 2011, `DOI: 10.1145/1993498.1993532`.
  - Jason Cohen, Steven Teleki, Eric Brown, *Best Kept Secrets of Peer Code Review* (SmartBear / Cisco Systems study), 2006.
  - Alberto Bacchelli, Christian Bird, *"Expectations, Outcomes, and Challenges of Modern Code Review"*, ICSE 2013, `DOI: 10.1109/ICSE.2013.6606617`.
  - Peter C. Rigby, Christian Bird, *"Convergent Contemporary Software Peer Review Practices"*, ESEC/FSE 2013, `DOI: 10.1145/2491411.2491444`.
- **Recorded Execution Artifacts:**
  - `support/measure_crate_footprints.py`: Reproducible Python 3 script executing `cargo metadata --format-version 1 --filter-platform <triple>` across all 14 single-crate and 3 composite manifests.
  - `support/crate-footprints-x86_64-linux.json`: Exact JSON snapshot recorded on `2026-12-10` under `rustc 1.102.0-nightly` / `cargo 1.102.0-nightly` on `x86_64-unknown-linux-gnu`.

## Revalidation

1. **Re-run the Anti-Rollback / Forward-Transition Probe (Python 3 stdlib, zero external dependencies):**
   Verifies the exact failure of stateless `ApprovedSet` checks under rollback and mix-and-match attacks versus the stateful forward-transition + revocation invariant from Section 2.3:
   ```bash
   python3 - <<'EOF'
   import hashlib

   def tree_hash(files: dict[str, bytes]) -> str:
       h = hashlib.sha256()
       for path in sorted(files):
           h.update(f"{path}\0".encode() + hashlib.sha256(files[path]).digest())
       return h.hexdigest()

   # TCB v1 (later found buggy) -> TCB v2 (patched)
   tcb_v1 = {"sem.lean": b"v1_buggy", "driver.rs": b"v1_ok"}
   tcb_v2 = {"sem.lean": b"v2_fixed", "driver.rs": b"v2_ok"}
   tcb_mix = {"sem.lean": b"v2_fixed", "driver.rs": b"v1_ok"}  # mix-and-match

   h1, h2, h_mix = tree_hash(tcb_v1), tree_hash(tcb_v2), tree_hash(tcb_mix)

   # 1. Naive stateless allowlist fails to stop rollback from h2 back to h1
   approved_set = {h1, h2}
   naive_allows_rollback = h1 in approved_set
   assert naive_allows_rollback is True

   # 2. Stateful directed forward-transition + atomic tree hash + revocation set
   signed_transitions = {(None, h1), (h1, h2)}  # strictly directed forward
   revoked = set()  # even BEFORE h1 is added to revoked!

   def verify_tcb(h_base: str, h_cur: str) -> bool:
       if h_cur in revoked:
           return False
       return h_cur == h_base or (h_base, h_cur) in signed_transitions

   assert verify_tcb(h2, h2) is True       # unchanged TCB passes
   assert verify_tcb(h1, h2) is True       # authorized forward transition passes
   assert verify_tcb(h2, h1) is False      # rollback h2 -> h1 rejected even without revocation!
   assert verify_tcb(h2, h_mix) is False   # mix-and-match rejected by atomic tree hash
   print("anti_rollback_probe_ok=True")
   EOF
   ```
   Expected output: `anti_rollback_probe_ok=True` (exit `0`).
2. **Re-measure Rust Crate Footprints on Current `crates.io` / Toolchain:**
   Run the preserved script (requires network access to `crates.io` or a pre-populated Cargo cache):
   ```bash
   python3 support/measure_crate_footprints.py --target x86_64-unknown-linux-gnu
   ```
   Compare `transitive_crates`, `custom_build_count`, and `proc_macro_count` against `support/crate-footprints-x86_64-linux.json`.
3. **Targeted Upstream Diff Checks:**
   - In `verus-lang/verus`, diff `source/rust_verify/src/config.rs` around `OPT_NO_CHEATING` and `source/docs/guide/src/tcb.md` to check whether a dedicated `verus --audit` / report-generation command or cross-crate trusted-closure mode has been added past `c2e19315`.
   - In `gittuf/gittuf`, diff `internal/policy/verify.go` around `getApproverAttestationAndKeyIDsForIndex` and `docs/gaps/6/README.md` to check whether GAP-6 is marked implemented or whether subtree-scoped (merge-queue-resilient) attestations have been introduced past `f05be50b`.
   - In `creusot-rs/creusot`, diff `cargo-creusot/src/main.rs` around `CARGO_INCREMENTAL` and `creusot/src/lints/trusted.rs` to check whether `creusot::TRUSTED_CODE` default severity or closure-callback behavior has changed past `3e9a5bf8`.
