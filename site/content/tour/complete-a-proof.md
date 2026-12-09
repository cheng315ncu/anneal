+++
# Copyright 2026 The Fuchsia Authors
#
# Licensed under a BSD-style license <LICENSE-BSD>, Apache License, Version 2.0
# <LICENSE-APACHE or https://www.apache.org/licenses/LICENSE-2.0>, or the MIT
# license <LICENSE-MIT or https://opensource.org/licenses/MIT>, at your option.
# This file may not be copied, modified, or distributed except according to
# those terms.

title = "Complete a Proof Live in Lean 4"
description = "Run Lean 4 in the browser to complete a proof."
weight = 6

[extra]
chapter = "Live Lean 4"
tier = 2
specimen_id = "tour-06-complete-proof"
+++

Now step across from concrete MIR execution to **universal formal proof** for
every possible `len` and `mid` simultaneously.

Clicking *Verify* runs the real `Lean 4 v4.35.0` typechecker locally in your
browser. The specification `SplitLenSpec` and `#print axioms` audit are locked
around your editor; only the untrusted proof body is editable. Available
foundation tactics include `exact`, `rfl`, `simp`, `decide`, and `induction`.

<div class="tour-task-box">
  <strong>Try It</strong>
  Click <em>Verify</em> to observe <code>TAINTED_SORRY</code> on the starter
  buffer, then replace <code>sorry</code> with
  <code>exact Nat.add_sub_of_le h</code> and press <code>Ctrl/⌘+Enter</code>
  (or click <em>Show Solution</em>).
</div>
