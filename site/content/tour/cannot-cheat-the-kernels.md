+++
# Copyright 2026 The Fuchsia Authors
#
# Licensed under a BSD-style license <LICENSE-BSD>, Apache License, Version 2.0
# <LICENSE-APACHE or https://www.apache.org/licenses/LICENSE-2.0>, or the MIT
# license <LICENSE-MIT or https://opensource.org/licenses/MIT>, at your option.
# This file may not be copied, modified, or distributed except according to
# those terms.

title = "Can an AI Cheat? (2-Kernel Quorum)"
description = "Test independent CIC kernels against proof attacks."
weight = 4

[extra]
chapter = "Trust Boundary"
tier = 1
specimen_id = "tour-04-kernel-quorum"
+++

What if an AI agent writing `Proof.lean` cheats with `sorry`, invents an axiom
named `propext` with a fake type, or submits a valid proof of the *wrong*
theorem?

Anneal treats `Proof.lean` as **zero-TCB untrusted input** and replays the
exported proof term inside two independent WebAssembly kernels (`con-ron` and
`nanoda`), paired with a Stage-1 structural anchor audit that binds the proven
theorem back to your exact Rust MIR and specification.

<div class="tour-task-box">
  <strong>Try It</strong>
  Click <em>Attack: Spoof propext</em> to watch real quorum divergence live:
  <code>nanoda</code> trusts axiom names alone and passes, while
  <code>con-ron</code> catches the fake axiom type! Then try
  <em>Smuggle sorryAx</em> (triggering automatic <code>nanoda</code> Worker
  respawn) and <em>zc03 Statement Swap</em>.
</div>
