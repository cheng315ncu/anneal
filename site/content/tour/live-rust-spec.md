+++
# Copyright 2026 The Fuchsia Authors
#
# Licensed under a BSD-style license <LICENSE-BSD>, Apache License, Version 2.0
# <LICENSE-APACHE or https://www.apache.org/licenses/LICENSE-2.0>, or the MIT
# license <LICENSE-MIT or https://opensource.org/licenses/MIT>, at your option.
# This file may not be copied, modified, or distributed except according to
# those terms.

title = "Edit a Live Rust Spec & Verify Real MIR"
description = "Edit a live Rust spec and verify real MIR in Lean 4."
weight = 8

[extra]
chapter = "Live Inline Spec & MIR"
tier = 2
specimen_id = "tour-08-live-rust-spec"
+++

In Stops 6–7, you edited Lean proofs against a fixed arithmetic proposition.
Real Anneal projects connect **all three artifacts** end-to-end:

1. **Pinned `rustc` MIR (`Captured.lean`)**: captured from the unmodified Rust
   function `from_elem_count(elems: usize) -> usize { elems }`. Both the
   function signature and body are locked in the editor so they match the
   captured MIR.
2. **Live inline Rust spec (`#[anneal::spec(...)]`)**: editable right in the
   Rust tab. Every edit runs Anneal's real spec lowerer, emitting inline
   diagnostics and regenerating `Spec.lean` + `Expected.lean` on the fly.
3. **Real MIR-semantics proof (`Proof.lean`)**: Lean 4 checks
   `Trusted.Framework.UnitMirEnvelopeTheorem` over `Captured.program` and your
   live `Spec.specs` — proving well-formedness, termination, and your exact
   postcondition.

<div class="tour-task-box">
  <strong>Try It — Three Live Experiments</strong>
  1. Choose <strong>Lint Error: elems + 1</strong> (or type <code>+ 1</code>):
     watch Anneal flag <code>E_ANNEAL_AMBIGUOUS_SPEC_ARITH</code> inline because
     Rust <code>+</code> is ambiguous between machine wrapping and mathematical
     integers.<br>
  2. Choose <strong>False Spec: math(ret) == math(elems) + 1</strong> and click
     <strong>Verify</strong>: <code>Spec.lean</code> regenerates cleanly, and
     Lean 4 rejects <code>Proof.verify</code> against real MIR semantics.<br>
  3. Choose <strong>Valid: ret == elems</strong> and click
     <strong>Verify</strong> again: <code>Proof.verify</code> turns
     <strong>VERIFIED</strong> (<code>[propext]</code> only).<br>
  <em>Want to edit the Rust function body itself?</em> Try the
  <a href="/play/#s=live-arbitrary-rust">Live Rust Playground</a>.
</div>
