+++
# Copyright 2026 The Fuchsia Authors
#
# Licensed under a BSD-style license <LICENSE-BSD>, Apache License, Version 2.0
# <LICENSE-APACHE or https://www.apache.org/licenses/LICENSE-2.0>, or the MIT
# license <LICENSE-MIT or https://opensource.org/licenses/MIT>, at your option.
# This file may not be copied, modified, or distributed except according to
# those terms.

title = "Interactive Tour"
description = "Nine hands-on stops through Anneal's verification model."
sort_by = "weight"
template = "tour-index.html"
page_template = "tour-stop.html"
+++

Take a nine-stop walkthrough of how Anneal checks Rust programs against formal
specifications in Lean 4 — running directly in your browser.

You will start by reading an audit **Receipt** separating proven guarantees from
explicit assumptions (Stop 1), trigger real undefined behavior in captured
`rustc` MIR (Stops 2–3), test why untrusted proofs cannot fool independent
checkers (Stops 4–5), write and verify live Lean 4 proofs (Stops 6–7), and edit
a live inline Rust `#[anneal::spec(...)]` contract checked directly against
captured MIR semantics (Stops 8–9).
