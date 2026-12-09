+++
# Copyright 2026 The Fuchsia Authors
#
# Licensed under a BSD-style license <LICENSE-BSD>, Apache License, Version 2.0
# <LICENSE-APACHE or https://www.apache.org/licenses/LICENSE-2.0>, or the MIT
# license <LICENSE-MIT or https://opensource.org/licenses/MIT>, at your option.
# This file may not be copied, modified, or distributed except according to
# those terms.

title = "Three Artifacts & A Receipt"
description = "Meet Anneal's three inputs and inspect a live receipt."
weight = 1

[extra]
chapter = "Foundations"
tier = 1
specimen_id = "tour-01-three-artifacts"
+++

Anneal checks three artifacts against each other: your Rust **program**
(captured as real `rustc` MIR), your **specification** of intended behavior,
and an untrusted **proof** in Lean 4.

Rather than returning a bare pass/fail exit code, Anneal emits a structured
**Receipt Schema v3** audit record. The receipt separates what was *proven*,
what axioms or preconditions are being *assumed*, and whether any taint flags
apply. Notice that you never have to trust `Proof.lean` — only the tiny
specification and the receipt's explicit trust boundary.

<div class="tour-task-box">
  <strong>Try It</strong>
  Toggle between <em>Clean Scoped Receipt</em> and
  <em>Receipt with Assumptions</em> on the right. Both carry
  <code>crate_verified</code>, yet the second surfaces taint and assumption
  obligations directly in the trust boundary.
</div>
