+++
# Copyright 2026 The Fuchsia Authors
#
# Licensed under a BSD-style license <LICENSE-BSD>, Apache License, Version 2.0
# <LICENSE-APACHE or https://www.apache.org/licenses/LICENSE-2.0>, or the MIT
# license <LICENSE-MIT or https://opensource.org/licenses/MIT>, at your option.
# This file may not be copied, modified, or distributed except according to
# those terms.

title = "Auditing the Trust Boundary"
description = "Diff two Receipt Schema v3 files to spot assumptions."
weight = 5

[extra]
chapter = "Trust Boundary"
tier = 1
specimen_id = "tour-05-reading-receipt"
+++

A green verification run is only as strong as its assumptions. If a pull
request silently enables an experimental profile or adds an unverified FFI
assumption, a binary "CI green" checkmark hides the real review risk.

Anneal's receipt differ compares two `Receipt v3` envelopes structurally so
reviewers immediately see every added assumption, taint reason, or axiom —
turning trust-boundary review into a bounded, mechanical check.

<div class="tour-task-box">
  <strong>Try It</strong>
  Inspect the live structured diff between a clean scoped receipt and a head
  receipt that adds experimental Profile v2 assumptions. Notice how the banner
  flags <code>ASSUMED · REVIEW REQUIRED</code> even though both proofs passed.
</div>
