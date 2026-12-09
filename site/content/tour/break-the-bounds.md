+++
# Copyright 2026 The Fuchsia Authors
#
# Licensed under a BSD-style license <LICENSE-BSD>, Apache License, Version 2.0
# <LICENSE-APACHE or https://www.apache.org/licenses/LICENSE-2.0>, or the MIT
# license <LICENSE-MIT or https://opensource.org/licenses/MIT>, at your option.
# This file may not be copied, modified, or distributed except according to
# those terms.

title = "Break the Bounds, Watch MIR Catch UB"
description = "Run zerocopy::split_at_unchecked MIR and trigger UB."
weight = 2

[extra]
chapter = "MIR Semantics"
tier = 1
specimen_id = "tour-02-break-bounds"
+++

Here is unmodified production code from `google/zerocopy`:
`<&[u8] as SplitByteSlice>::split_at_unchecked`. It compiles cleanly with
`rustc`, and its safety depends on callers upholding `mid <= self.len()`.

This stop uses the exact MIR captured from `zerocopy` and runs Anneal's
concrete MIR evaluator (`anneal-mir-eval`) directly in your browser. Keep the
evidence boundary in mind: concrete evaluation is a fast bug-finder on specific
inputs, not a universal proof over all inputs.

<div class="tour-task-box">
  <strong>Try It</strong>
  Drag the <code>mid</code> slider past <code>len = 4</code> (or click
  <em>Break it: OOB</em>). Watch <code>anneal-mir-eval</code> pinpoint
  <code>slice_get_unchecked_out_of_bounds</code> at MIR
  <code>block_idx=0, stmt_idx=9</code> — then switch to <em>Safe checked_split</em>.
</div>
