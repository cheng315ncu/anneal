+++
# Copyright 2026 The Fuchsia Authors
#
# Licensed under a BSD-style license <LICENSE-BSD>, Apache License, Version 2.0
# <LICENSE-APACHE or https://www.apache.org/licenses/LICENSE-2.0>, or the MIT
# license <LICENSE-MIT or https://opensource.org/licenses/MIT>, at your option.
# This file may not be copied, modified, or distributed except according to
# those terms.

title = "From Cell to Mutex & Local CLI"
description = "Preview inline specs and install cargo-anneal locally."
weight = 9

[extra]
chapter = "Next Steps"
tier = 1
specimen_id = "tour-09-cell-to-mutex"
+++

Anneal's inline specification surface comprises four attributes
(`#[anneal::spec]`, `#[anneal::pure]`, `#[anneal::model]`,
`#[anneal::invariant]`) and three zero-overhead in-body hint macros
(`loop_invariant!`, `proof_assert!`, `snapshot!`). Zero-dependency crates like
`zerocopy` wrap them in `#[cfg_attr(anneal, anneal::...)]`.

Today on `main`, `cargo anneal verify` proves real scalar and raw-pointer
programs like `load_u32`. Next on the roadmap, this tour will expand rung by
rung — from `MyCell` (`UnsafeCell` + Tree Borrows) and `MyRefCell` (`Drop`) to
`unsafe trait RawLock` and weak-memory `Mutex` — using the exact same specimen
plate format.

<div class="tour-task-box">
  <strong>Next Steps</strong>
  Compare the <em>Live Today</em> and <em>Roadmap: MyCell -&gt; Mutex</em> tabs
  on the right, write and verify arbitrary <code>#![no_std]</code> Rust in the
  <a href="/play/#s=live-arbitrary-rust">In-Browser Live Rust Playground</a>,
  explore all specimens (including our safe-Rust MIR soundness demo and BYO
  Receipt/NDJSON tools) in the Playground, or install <code>cargo-anneal</code>
  locally.
</div>
