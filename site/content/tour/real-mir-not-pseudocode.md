+++
# Copyright 2026 The Fuchsia Authors
#
# Licensed under a BSD-style license <LICENSE-BSD>, Apache License, Version 2.0
# <LICENSE-APACHE or https://www.apache.org/licenses/LICENSE-2.0>, or the MIT
# license <LICENSE-MIT or https://opensource.org/licenses/MIT>, at your option.
# This file may not be copied, modified, or distributed except according to
# those terms.

title = "Real Compiler MIR, Not Pseudocode"
description = "See how Anneal evaluates lowered rustc MIR directly."
weight = 3

[extra]
chapter = "MIR Semantics"
tier = 1
specimen_id = "tour-03-real-mir"
+++

Many verification tools translate surface Rust syntax into a cleaner toy
language — risking silent drift from what `rustc` actually compiles. Anneal
captures `rustc`'s lowered `Runtime(PostCleanup)` MIR directly and validates
its operational semantics against Miri's undefined-behavior corpus.

Because Anneal models MIR rather than trusting `rustc`'s surface borrow
checker, low-level UB — signed `unchecked_add` overflow, division by zero, and
reading a stack local after `StorageDead` — fails closed at the exact MIR
statement.

<div class="tour-task-box">
  <strong>Try It</strong>
  Switch across the three UB captures and the clean scalar control on the right.
  Open the collapsed <em>MIR</em> tab to inspect the exact basic blocks that the
  evaluator runs.
</div>
