+++
# Copyright 2026 The Fuchsia Authors
#
# Licensed under a BSD-style license <LICENSE-BSD>, Apache License, Version 2.0
# <LICENSE-APACHE or https://www.apache.org/licenses/LICENSE-2.0>, or the MIT
# license <LICENSE-MIT or https://opensource.org/licenses/MIT>, at your option.
# This file may not be copied, modified, or distributed except according to
# those terms.

title = "Try to Cheat the Proof Checker"
description = "Test sorry and custom-axiom smuggling against Lean 4."
weight = 7

[extra]
chapter = "Live Lean 4"
tier = 2
specimen_id = "tour-07-try-to-cheat"
+++

Notice that moving from Stop 6 to Stop 7 keeps the Lean 4 verifier warm in
memory for immediate re-checking.

Even with full write access to the proof file, Anneal wraps your buffer in the
locked specification preamble and `#print axioms` audit before invoking Lean.
Any `sorry`, custom `axiom`, deleted theorem, or invalid tactic fails closed.

<div class="tour-task-box">
  <strong>Try It</strong>
  Click <em>Verify</em> on the starter buffer to trigger
  <code>REJECTED_AXIOM (forged_axiom)</code>, click <em>+ Insert sorry</em> to
  trigger <code>TAINTED_SORRY</code>, and then prove <code>AddZeroSpec</code>
  honestly with <code>intro n; simp</code>.
</div>
