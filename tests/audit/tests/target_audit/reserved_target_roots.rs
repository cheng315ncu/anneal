// Copyright 2026 The Fuchsia Authors
//
// Licensed under a BSD-style license <LICENSE-BSD>, Apache License, Version 2.0
// <LICENSE-APACHE or https://www.apache.org/licenses/LICENSE-2.0>, or the MIT
// license <LICENSE-MIT or https://opensource.org/licenses/MIT>, at your option.
// This file may not be copied, modified, or distributed except according to
// those terms.

//! Role-scoped `Proof`, `IncorrectnessCheck`, and `IncorrectnessExpected`
//! target-root reservations, plus `Init.Util` pointer-primitive bans paired
//! with `deriving Repr` non-regression in `TargetRole::Specification`.

use super::*;

#[test]
fn rejects_proof_and_incorrectness_roots_in_model_and_capture_roles() {
    // Non-`Proof` `Model` and `Capture` target roles cannot declare constants
    // under `Proof`, `IncorrectnessCheck`, or `IncorrectnessExpected`.
    for reserved_root in ["Proof", "IncorrectnessCheck", "IncorrectnessExpected"] {
        let mut f_model = Fixture::new(PROOF);
        f_model.set(
            "Model",
            TargetRole::Model,
            &format!(
                "prelude\nimport Init.Data.BitVec.Basic\n\
                 def {reserved_root}.spoof : Nat := 0\n\
                 namespace Trusted.MirSemantics\n\
                 structure Crate where\n  program : BitVec 8\n  specs : BitVec 8 → Prop\n\
                 def UnitTheorem (c : Crate) : Prop := c.program.toNat = 7 ∧ c.specs c.program\n\
                 end Trusted.MirSemantics\n"
            ),
        );
        f_model.reject_audit(&format!("in reserved kernel namespace {reserved_root}"));

        let mut f_cap = Fixture::new(PROOF);
        f_cap.set(
            "Captured",
            TargetRole::Capture,
            &format!(
                "prelude\nimport Model\n\
                 def {reserved_root}.spoof : Nat := 0\n\
                 def Captured.program : BitVec 8 := BitVec.ofNat 8 7\n"
            ),
        );
        f_cap.reject_audit(&format!("in reserved kernel namespace {reserved_root}"));
    }
}

#[test]
fn rejects_proof_and_incorrectness_roots_in_expected_and_spec_roles() {
    // Non-`Proof` `Expected` and `Specification` target roles cannot declare
    // constants under `Proof`, `IncorrectnessCheck`, or
    // `IncorrectnessExpected`.
    for reserved_root in ["Proof", "IncorrectnessCheck", "IncorrectnessExpected"] {
        let mut f_exp = Fixture::new(PROOF);
        f_exp.set(
            "Expected",
            TargetRole::Expected,
            &format!(
                "prelude\nimport Captured\nimport Spec\n\
                 def {reserved_root}.spoof : Nat := 0\n\
                 def Expected.claim : Prop := \
                 Trusted.MirSemantics.UnitTheorem \
                 (Trusted.MirSemantics.Crate.mk Captured.program Spec.specs)\n"
            ),
        );
        f_exp.reject_audit(&format!("in reserved kernel namespace {reserved_root}"));

        // In `Specification`, surface `"spec-preflight"` rejects entering or
        // declaring under these roots before elaboration even runs.
        let mut f_spec = Fixture::new(PROOF);
        f_spec.set(
            "Spec",
            TargetRole::Specification,
            &format!(
                "prelude\nimport Model\n\
                 namespace {reserved_root}\n\
                 def spoof : Nat := 0\n\
                 end {reserved_root}\n\
                 def Spec.specs (p : BitVec 8) : Prop := BitVec.and p p = p\n"
            ),
        );
        let err = f_spec.run().unwrap_err();
        assert_eq!((err.code, err.phase.as_str()), (1, "spec-preflight"), "{err}");
        assert!(err.message.contains("cannot enter reserved namespace"), "{err}");
    }
}

#[test]
fn scopes_proof_root_to_authored_proof_modules_and_blocks_incorrectness_roots() {
    // Even inside `TargetRole::Proof`, `IncorrectnessCheck` and
    // `IncorrectnessExpected` are unconditionally reserved, and bundled
    // `Anneal.*` modules cannot squat `Proof.*`, whereas authored `Proof`
    // modules (`Proof` and `Proof.Helper`) legitimately populate `Proof.*`.
    for reserved_root in ["IncorrectnessCheck", "IncorrectnessExpected"] {
        let f_proof_bad = Fixture::new(&format!(
            "prelude\nimport Expected\nimport Init.Data.BitVec.Lemmas\n\
             def {reserved_root}.spoof : Prop := True\n\
             theorem Proof.verify : Expected.claim := And.intro rfl BitVec.and_self\n"
        ));
        f_proof_bad.reject_audit(&format!("in reserved kernel namespace {reserved_root}"));
    }

    let mut f_bundled_squat = Fixture::new(
        "prelude\nimport Expected\nimport Anneal.Squat\nimport Init.Data.BitVec.Lemmas\n\
         theorem Proof.verify : Expected.claim := And.intro rfl BitVec.and_self\n",
    );
    f_bundled_squat.set(
        "Anneal.Squat",
        TargetRole::Proof,
        "prelude\nimport Init.Prelude\ntheorem Proof.squatted : True := True.intro\n",
    );
    f_bundled_squat.reject_audit("in reserved kernel namespace Proof");

    let mut f_proof_helper_ok = Fixture::new(
        "prelude\nimport Expected\nimport Proof.Helper\n\
         theorem Proof.verify : Expected.claim := Proof.helperVerify\n",
    );
    f_proof_helper_ok.set(
        "Proof.Helper",
        TargetRole::Proof,
        "prelude\nimport Expected\nimport Init.Data.BitVec.Lemmas\n\
         theorem Proof.helperVerify : Expected.claim := And.intro rfl BitVec.and_self\n",
    );
    let ok_report = f_proof_helper_ok.run().unwrap();
    assert_eq!(ok_report["exactType"], true);
}

#[test]
fn rejects_init_util_ptr_primitives_in_spec_while_preserving_deriving_repr() {
    // 1. `Init.Util` pointer-identity primitives (`withPtrAddr`, `withPtrEq`,
    // `withPtrEqDecEq`, `lean_ptr_addr`) are rejected in `"spec-preflight"`.
    for (label, expr) in [
        ("withPtrAddr", "withPtrAddr p (fun _ => true) (fun _ _ => rfl) = true"),
        ("withPtrEq", "withPtrEq p p (fun _ => true) (fun _ => rfl) = true"),
        ("withPtrEqDecEq", "Decidable.decide (withPtrEqDecEq p p (fun _ => inferInstance)) = true"),
        ("lean_ptr_addr", "let lean_ptr_addr := 0; lean_ptr_addr = 0 ∧ p = p"),
    ] {
        let mut f = Fixture::new(PROOF);
        f.set(
            "Spec",
            TargetRole::Specification,
            &format!(
                "prelude\nimport Model\nimport Init.Util\n\
                 def Spec.specs (p : BitVec 8) : Prop := {expr}\n"
            ),
        );
        let err = f.run().unwrap_err();
        assert_eq!((err.code, err.phase.as_str()), (1, "spec-preflight"), "{label}: {err}");
        assert!(err.message.contains("disallowed identifier"), "{label}: {err}");
    }

    // 2. Non-regression for `isPanicSpecConst` and
    // `isForbiddenSpecTransitiveConst`: `deriving Repr` in a
    // `TargetRole::Specification` module (which transitively reaches
    // `Init.Data.String` helpers referencing `panicWithPosWithDecl`) continues
    // to pass both `"spec-preflight"` and `"target-audit"`.
    let mut f_repr = Fixture::new(
        "prelude\nimport Expected\nimport Init.Data.BitVec.Lemmas\n\
         theorem Proof.verify : Expected.claim := And.intro rfl BitVec.and_self\n",
    );
    f_repr.set(
        "Spec",
        TargetRole::Specification,
        "prelude\nimport Model\nimport Init.Data.Repr\n\
         structure SpecTag where\n  val : Nat\n  deriving Repr, DecidableEq\n\
         def Spec.renderTag (t : SpecTag) : Std.Format := repr t\n\
         def Spec.specs (p : BitVec 8) : Prop := BitVec.and p p = p\n",
    );
    let report = f_repr.run().unwrap();
    assert_eq!(report["replay"], true);
    assert_eq!(report["exactType"], true);
}

#[test]
fn rejects_captured_expected_trusted_kernel_roots_and_export_aliases() {
    // Reserved `Captured`, `Expected`, `Trusted`, `SpecPreflight`, and
    // `TrustedBoundary` declarations are refused outside their owning roles.
    let mut f_cap_in_model = Fixture::new(PROOF);
    f_cap_in_model.set(
        "Model",
        TargetRole::Model,
        "prelude\nimport Init.Data.BitVec.Basic\ndef Captured.spoof : Nat := 0\n\
         namespace Trusted.MirSemantics\nstructure Crate where\n  program : BitVec 8\n  \
         specs : BitVec 8 → Prop\ndef UnitTheorem (c : Crate) : Prop := c.program.toNat = 7 ∧ \
         c.specs c.program\nend Trusted.MirSemantics\n",
    );
    f_cap_in_model.reject_audit("in reserved kernel namespace Captured");

    let cap_tail = "def Captured.program : BitVec 8 := BitVec.ofNat 8 7\n";
    for (root, needle) in [
        ("Expected", "in reserved kernel namespace Expected"),
        ("Trusted", "in Trusted namespace"),
        ("SpecPreflight", "in reserved kernel namespace SpecPreflight"),
        ("TrustedBoundary", "in reserved kernel namespace TrustedBoundary"),
    ] {
        let mut f = Fixture::new(PROOF);
        f.set(
            "Captured",
            TargetRole::Capture,
            &format!("prelude\nimport Model\ndef {root}.spoof : Nat := 0\n{cap_tail}"),
        );
        f.reject_audit(needle);
    }

    Fixture::new(
        "prelude\nimport Expected\nimport Init.Data.BitVec.Lemmas\ndef Trusted.spoof : Prop := True\n\
         theorem Proof.verify : Expected.claim := And.intro rfl BitVec.and_self\n",
    )
    .reject_audit("in Trusted namespace");

    // Re-export aliases into reserved namespaces fail without any constant def.
    for (ns, needle) in [
        ("Trusted", "cannot export alias Trusted.Crate in Trusted namespace"),
        ("Expected", "in reserved kernel namespace Expected"),
    ] {
        let mut f = Fixture::new(PROOF);
        f.set("Captured", TargetRole::Capture, &format!("prelude\nimport Model\nnamespace {ns}\nexport Trusted.MirSemantics (Crate)\nend {ns}\n{cap_tail}"));
        f.reject_audit(needle);
    }
    let mut f_exp = Fixture::new(PROOF);
    f_exp.set(
        "Expected",
        TargetRole::Expected,
        "prelude\nimport Captured\nimport Spec\nnamespace Captured\nexport Trusted.MirSemantics (Crate)\nend Captured\n\
         def Expected.claim : Prop := Trusted.MirSemantics.UnitTheorem (Trusted.MirSemantics.Crate.mk Captured.program Spec.specs)\n",
    );
    f_exp.reject_audit("in reserved kernel namespace Captured");

    // Preflight rejects reserved namespaces in `Specification`.
    for ns in ["Captured", "Expected", "Trusted", "Anneal"] {
        let mut f = Fixture::new(PROOF);
        f.set(
            "Spec",
            TargetRole::Specification,
            &format!("prelude\nimport Model\nnamespace {ns}\ndef spoof : Nat := 0\nend {ns}\ndef Spec.specs (p : BitVec 8) : Prop := BitVec.and p p = p\n"),
        );
        let err = f.run().unwrap_err();
        assert_eq!((err.code, err.phase.as_str()), (1, "spec-preflight"), "{ns}: {err}");
        assert!(err.message.contains("cannot enter reserved namespace"), "{ns}: {err}");
    }
}

#[test]
fn rejects_remaining_ptr_unsafe_exclusivity_debug_and_include_str_in_spec() {
    // Remaining `Init.Util` pointer/exclusivity, debug, and `includeStr` ids.
    let ids = "ptrAddrUnsafe withPtrAddrUnsafe withPtrEqUnsafe ptrEq ptrEqList \
               isExclusiveUnsafe lean_is_exclusive_obj dbgTrace includeStr";
    for ident in ids.split(' ') {
        let mut f = Fixture::new(PROOF);
        f.set(
            "Spec",
            TargetRole::Specification,
            &format!("prelude\nimport Model\ndef Spec.specs (p : BitVec 8) : Prop := let {ident} := 0; {ident} = 0 ∧ p = p\n"),
        );
        let err = f.run().unwrap_err();
        assert_eq!((err.code, err.phase.as_str()), (1, "spec-preflight"), "{ident}: {err}");
        assert!(err.message.contains("disallowed identifier"), "{ident}: {err}");
    }
}
