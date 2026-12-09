// Copyright 2026 The Fuchsia Authors
//
// Licensed under a BSD-style license <LICENSE-BSD>, Apache License, Version 2.0
// <LICENSE-APACHE or https://www.apache.org/licenses/LICENSE-2.0>, or the MIT
// license <LICENSE-MIT or https://opensource.org/licenses/MIT>, at your option.
// This file may not be copied, modified, or distributed except according to
// those terms.

// `<anneal-specimen mode="inline|tour|lab">` Custom Element.
// Unified interactive workbench grounded in Anneal's conceptual model:
// Program (Rust), Specification, Proof (Lean 4) -> Check / Verify -> Receipt.

import {
  getAnnealRuntime,
  isConstrainedDevice,
  resolveSiteUrl,
} from "./anneal-runtime.js";

function escHtml(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function shortHash(text) {
  let h = 2166136261 >>> 0;
  const str = String(text || "");
  for (let i = 0; i < str.length; i++) {
    h ^= str.charCodeAt(i);
    h = Math.imul(h, 16777619) >>> 0;
  }
  return h.toString(16).padStart(8, "0");
}

function buildSplitSliceQuery(bytes, mid) {
  return {
    args: [
      {
        kind: "slice_ptr",
        value: {
          ptr: { alloc_id: 2, offset_bytes: 0, width: "isize" },
          len: bytes.length,
        },
      },
      {
        kind: "scalar",
        value: { width: "isize", signed: false, bits: String(mid) },
      },
    ],
    caller_mem: {
      allocations: [
        {
          alloc_id: 2,
          align_log2: 0,
          mutability: "shared",
          bytes: bytes.map((b) => ({ kind: "init", byte: b & 0xff, prov: null })),
          live: true,
        },
      ],
    },
  };
}

function renderCodeWithHighlights(code, hlLines = [], okLines = []) {
  const hl = new Set(hlLines || []);
  const ok = new Set(okLines || []);
  return String(code || "")
    .split("\n")
    .map((line, i) => {
      const no = i + 1;
      const safe = escHtml(line);
      if (hl.has(no)) return `<span class="line-hl">${safe}</span>`;
      if (ok.has(no)) return `<span class="line-ok">${safe}</span>`;
      return safe;
    })
    .join("\n");
}

function simpleLineDiff(baseText, curText) {
  const a = String(baseText || "").split("\n");
  const b = String(curText || "").split("\n");
  const max = Math.max(a.length, b.length);
  const out = [];
  for (let i = 0; i < max; i++) {
    if (a[i] === b[i]) {
      if (a[i] !== undefined) out.push(`  ${escHtml(a[i])}`);
    } else {
      if (a[i] !== undefined) out.push(`<span class="diff-del">- ${escHtml(a[i])}</span>`);
      if (b[i] !== undefined) out.push(`<span class="diff-add">+ ${escHtml(b[i])}</span>`);
    }
  }
  return out.join("\n");
}

function scopeLabelForTier(tier) {
  switch (tier) {
    case "concrete_mir_eval":
      return "Concrete Check";
    case "receipt_audit":
      return "Receipt Audit";
    case "static_preview":
      return "Roadmap";
    default:
      return "Formal Proof";
  }
}

function formatDuration(ms) {
  if (ms === null || ms === undefined || Number.isNaN(Number(ms))) return "";
  const n = Number(ms);
  if (n >= 1000) return `${(n / 1000).toFixed(1)}s`;
  return `${Math.round(n)}ms`;
}

export class AnnealSpecimen extends HTMLElement {
  static get observedAttributes() {
    return ["specimen-id", "mode", "hide-presets"];
  }

  constructor() {
    super();
    this._spec = null;
    this._activeTab = "rust";
    this._generatedSubTab = "spec";
    this._activeVariantIdx = 0;
    this._activePresetIdx = 0;
    this._sliceBytes = [10, 20, 30, 40];
    this._sliceMid = 2;
    this._mirCache = null;
    this._cm6 = null;
    this._rustCm6 = null;
    this._capture = null;
    this._lastLowered = null;
    this._liveSpecText = null;
    this._liveProofBody = null;
    this._baseRustText = "";
    this._baseProofBody = "";
    this._matchedProofRustText = null;
    this._specLowerTimer = null;
    this._specLowerToken = 0;
    this._rustMountToken = 0;
    this._leanMountToken = 0;
    this._lockedToastTimer = null;
    this._preResetBuffer = null;
    this._showingDiff = false;
    this._debounceTimer = null;
    this._runToken = 0;
    this._leanBooting = false;
    this._rustcBooting = false;
    this._mobileConfirmed = false;
    this._mounted = false;
  }

  connectedCallback() {
    this._mounted = true;
    const id = this.getAttribute("specimen-id");
    if (id) this.loadSpecimen(id);
  }

  disconnectedCallback() {
    this._mounted = false;
    clearTimeout(this._debounceTimer);
    clearTimeout(this._specLowerTimer);
    clearTimeout(this._lockedToastTimer);
    this._destroyEditors();
  }

  attributeChangedCallback(name, oldVal, newVal) {
    if (!this._mounted || oldVal === newVal) return;
    if (name === "specimen-id" && newVal) {
      this.loadSpecimen(newVal);
    }
  }

  get mode() {
    return this.getAttribute("mode") || "inline";
  }

  get hidePresets() {
    return this.hasAttribute("hide-presets");
  }

  _destroyEditors() {
    if (this._cm6) {
      this._liveProofBody = this._cm6.getEditableBody();
      this._cm6.destroy();
      this._cm6 = null;
    }
    if (this._rustCm6) {
      this._liveSpecText = this._rustCm6.getEditableSpec();
      this._rustCm6.destroy();
      this._rustCm6 = null;
    }
  }

  _isBrowserRustMode() {
    return Boolean(this._spec && this._spec.capture_mode === "browser_wasm");
  }

  _isFullRustEditable() {
    const spec = this._spec;
    return Boolean(
      spec &&
        spec.tabs &&
        spec.tabs.rust &&
        spec.tabs.rust.editable_mode === "full_rust"
    );
  }

  _hasSpecPipeline() {
    const spec = this._spec;
    return Boolean(
      spec &&
        spec.spec_pipeline &&
        spec.tabs &&
        spec.tabs.rust &&
        (spec.tabs.rust.editable_mode === "spec_only" ||
          spec.tabs.rust.editable_mode === "full_rust")
    );
  }

  _isTamperLesson() {
    return Boolean(this._spec && this._spec.id === "tour-07-try-to-cheat");
  }

  _hasDistinctSolution() {
    const l = this._spec && this._spec.lean;
    if (!l || !l.solution || !l.editable_starter) return false;
    return l.solution.trim() !== l.editable_starter.trim();
  }

  _requiredOverlays() {
    const pipe = this._spec && this._spec.spec_pipeline;
    return Array.isArray(pipe && pipe.overlays) ? pipe.overlays : [];
  }

  _isLeanFullyReady() {
    const rt = getAnnealRuntime();
    return rt.isLeanReady() && rt.hasLeanOverlays(this._requiredOverlays());
  }

  _fullRustSource() {
    if (this._rustCm6) return this._rustCm6.getFullText();
    const r = (this._spec && this._spec.tabs && this._spec.tabs.rust) || {};
    if (r.editable_mode === "full_rust") {
      return this._liveSpecText !== null ? this._liveSpecText : r.code || "";
    }
    const pre = r.locked_header ? `${r.locked_header}\n` : "";
    const editable = this._liveSpecText !== null ? this._liveSpecText : r.editable_spec || "";
    const suf = r.locked_fn_body ? `\n${r.locked_fn_body}` : "";
    return `${pre}${editable}${suf}`;
  }

  _currentProofBody() {
    if (this._cm6) return this._cm6.getEditableBody();
    if (this._liveProofBody !== null) return this._liveProofBody;
    return (this._spec && this._spec.lean && this._spec.lean.editable_starter) || "";
  }

  _isBufferDirty() {
    if (this._hasSpecPipeline()) {
      const rustDirty = (this._liveSpecText ?? this._baseRustText) !== this._baseRustText;
      const proofDirty = this._currentProofBody() !== this._baseProofBody;
      return rustDirty || proofDirty;
    }
    if (this._spec && this._spec.engine === "lean4") {
      return this._currentProofBody() !== this._baseProofBody;
    }
    return false;
  }

  _rustHasAnnealSpec() {
    return /#!?\[\s*anneal(?:_spec)?\s*::/.test(this._fullRustSource());
  }

  _proofOutOfSyncWithRust() {
    if (!this._isBrowserRustMode()) return false;
    if (this._matchedProofRustText === null) return true;
    return this._fullRustSource().trim() !== this._matchedProofRustText.trim();
  }

  async loadSpecimen(id, initialVariantOrPreset = null) {
    this._destroyEditors();
    this._mirCache = null;
    this._capture = null;
    this._lastLowered = null;
    this._liveSpecText = null;
    this._liveProofBody = null;
    this._preResetBuffer = null;
    this._showingDiff = false;
    this._activePresetIdx = 0;
    this._generatedSubTab = "spec";
    const rt = getAnnealRuntime();
    try {
      const spec = await rt.getSpecimen(id);
      this._spec = spec;
      if (spec.tabs && spec.tabs.rust && spec.tabs.rust.editable_mode === "spec_only") {
        this._liveSpecText = spec.tabs.rust.editable_spec || "";
        this._baseRustText = this._liveSpecText;
      } else if (spec.tabs && spec.tabs.rust && spec.tabs.rust.editable_mode === "full_rust") {
        this._liveSpecText = spec.tabs.rust.code || "";
        this._baseRustText = this._liveSpecText;
        this._matchedProofRustText = this._liveSpecText;
      } else {
        this._baseRustText = "";
        this._matchedProofRustText = null;
      }
      if (spec.lean) {
        this._liveProofBody = spec.lean.editable_starter || "";
        this._baseProofBody = this._liveProofBody;
      } else {
        this._baseProofBody = "";
      }

      this._activeTab =
        (spec.tabs && spec.tabs.default) || (spec.engine === "lean4" ? "lean" : "rust");
      if (this._hasSpecPipeline() && (this._activeTab === "spec" || this._activeTab === "mir")) {
        this._generatedSubTab = this._activeTab;
        this._activeTab = "generated";
      }

      this._activeVariantIdx = 0;
      if (initialVariantOrPreset && Array.isArray(spec.variants)) {
        const found = spec.variants.findIndex((v) => v.id === initialVariantOrPreset);
        if (found >= 0) this._activeVariantIdx = found;
      }
      const v0 = spec.variants && spec.variants[this._activeVariantIdx];
      if (v0 && v0.params) {
        if (Array.isArray(v0.params.bytes)) this._sliceBytes = [...v0.params.bytes];
        if (typeof v0.params.mid === "number") this._sliceMid = v0.params.mid;
      }

      // Support initial preset ID for full_rust / spec_only specimens
      const presets =
        (spec.tabs && spec.tabs.rust && Array.isArray(spec.tabs.rust.spec_presets)
          ? spec.tabs.rust.spec_presets
          : []) || [];
      if (initialVariantOrPreset && presets.length > 0) {
        const pIdx = presets.findIndex((p) => p.id === initialVariantOrPreset);
        if (pIdx >= 0) {
          this._applyPresetState(pIdx);
        }
      }

      this._renderShell();
      if (this._hasSpecPipeline()) {
        await this._lowerCurrentSpec(false);
      }

      // Probe OPFS quietly on desktop so warm status reflects in size hint (0 network bytes)
      if ((this.mode === "tour" || this.mode === "lab") && spec.engine === "lean4") {
        this._probeWarmStateSilently();
      } else if (
        (this.mode === "tour" || this.mode === "lab") &&
        spec.engine !== "static_preview"
      ) {
        await this.runActive();
      }
    } catch (e) {
      this.innerHTML = `<div class="specimen-verdict" role="alert"><p class="specimen-verdict-summary">Failed to load specimen "${escHtml(id)}": ${escHtml(e.message || e)}</p></div>`;
    }
  }

  _applyPresetState(idx) {
    const presets =
      (this._spec && this._spec.tabs && this._spec.tabs.rust && this._spec.tabs.rust.spec_presets) ||
      [];
    const preset = presets[idx];
    if (!preset) return false;
    this._activePresetIdx = idx;
    const isFullRust = this._isFullRustEditable();
    const nextCode = isFullRust
      ? preset.rust_code ?? preset.editable_spec ?? ""
      : preset.editable_spec ?? "";
    this._liveSpecText = nextCode;
    this._baseRustText = nextCode;
    if (isFullRust) {
      if (typeof preset.proof_body === "string") {
        this._liveProofBody = preset.proof_body;
        this._baseProofBody = preset.proof_body;
        // Only mark proof matched if preset has a matching proof (not the deliberately mutated body)
        this._matchedProofRustText = preset.id === "mutated-body" ? null : nextCode;
      } else {
        this._matchedProofRustText = null;
      }
      this._capture = null;
    }
    return true;
  }

  async applyRustPreset(presetIdOrIdx) {
    const presets =
      (this._spec && this._spec.tabs && this._spec.tabs.rust && this._spec.tabs.rust.spec_presets) ||
      [];
    const idx =
      typeof presetIdOrIdx === "number"
        ? presetIdOrIdx
        : presets.findIndex((p) => p.id === presetIdOrIdx);
    if (idx < 0 || !this._applyPresetState(idx)) return;
    if (this._rustCm6) {
      this._rustCm6.setEditableSpec(this._liveSpecText);
    }
    if (this._cm6 && typeof presets[idx].proof_body === "string") {
      this._cm6.setEditableBody(presets[idx].proof_body);
    }
    this._updateScenarioHighlight();
    clearTimeout(this._specLowerTimer);
    await this._lowerCurrentSpec(true);
    this._renderActionBar();
  }

  async _probeWarmStateSilently() {
    if (isConstrainedDevice()) return;
    const rt = getAnnealRuntime();
    try {
      if (this._isBrowserRustMode() && !rt.isRustcReady()) {
        const pw = await rt.probeRustcWarm();
        if (pw.warm) {
          await rt.initRustc();
          this._renderActionBar();
        }
      }
      const overlays = this._requiredOverlays();
      if (!rt.isLeanReady() && overlays.length === 0) {
        const lw = await rt.probeLeanWarm();
        if (lw.warm) {
          this._updateSizeHint();
        }
      }
    } catch {
      // ignore probe errors
    }
  }

  _storageKey() {
    return `anneal.tour.v1.${this._spec.id}`;
  }

  _fixtureSha8() {
    if (!this._spec || !this._spec.lean) return "00000000";
    const l = this._spec.lean;
    return shortHash(`${l.locked_preamble}\n${l.editable_starter}\n${l.locked_epilogue}`);
  }

  _buildTabs() {
    const spec = this._spec;
    if (this._hasSpecPipeline()) {
      return [
        ["rust", "Rust"],
        ["lean", "Proof"],
        ["generated", "Generated"],
      ];
    }
    const tabs = [];
    if (spec.tabs) {
      if (spec.tabs.rust) tabs.push(["rust", spec.tabs.rust.label || "Program"]);
      if (spec.tabs.spec) tabs.push(["spec", spec.tabs.spec.label || "Specification"]);
      if (spec.tabs.receipt) tabs.push(["receipt", spec.tabs.receipt.label || "Receipt"]);
      if (spec.tabs.mir) tabs.push(["mir", spec.tabs.mir.label || "MIR"]);
    }
    if (spec.engine === "lean4") {
      tabs.push(["lean", "Proof"]);
    }
    return tabs;
  }

  _renderShell() {
    const spec = this._spec;
    const mode = this.mode;
    const scopeLabel = scopeLabelForTier(spec.evidence_tier);
    const tabs = this._buildTabs();
    const variants = Array.isArray(spec.variants) ? spec.variants : [];
    const presets =
      !this.hidePresets &&
      this._hasSpecPipeline() &&
      spec.tabs &&
      spec.tabs.rust &&
      Array.isArray(spec.tabs.rust.spec_presets)
        ? spec.tabs.rust.spec_presets
        : [];

    // Header ONLY in inline mode (tour & lab already display title in page chrome)
    const headerHtml =
      mode === "inline"
        ? `<div class="specimen-header">
            <div class="specimen-title-group">
              <span class="specimen-title">${escHtml(spec.title)}</span>
            </div>
            ${
              spec.deep_link
                ? `<a class="specimen-deeplink" href="${escHtml(resolveSiteUrl(spec.deep_link))}">Open in Tour &rarr;</a>`
                : ""
            }
          </div>`
        : "";

    // Suppress tabbar when only 1 artifact exists (fixes Stop 4 & pure-Proof stops)
    const tabBarHtml =
      tabs.length > 1
        ? `<div class="specimen-tabbar">
            <div class="specimen-tabs" role="tablist">
              ${tabs
                .map(
                  ([k, label]) =>
                    `<button type="button" class="specimen-tab" data-tab="${escHtml(k)}" aria-selected="${this._activeTab === k ? "true" : "false"}">${escHtml(label)}</button>`
                )
                .join("")}
            </div>
          </div>`
        : "";

    // Distinct scenario strip for variants OR spec_presets (never same style as tabs)
    let scenarioHtml = "";
    if (variants.length > 0) {
      scenarioHtml = `<div class="specimen-scenario-bar" aria-label="Scenarios">
        <span class="specimen-scenario-label">Scenario</span>
        ${variants
          .map(
            (v, idx) =>
              `<button type="button" class="specimen-chip" data-variant="${idx}" aria-pressed="${idx === this._activeVariantIdx ? "true" : "false"}">${escHtml(v.label)}</button>`
          )
          .join("")}
      </div>`;
    } else if (presets.length > 0) {
      scenarioHtml = `<div class="specimen-scenario-bar" aria-label="Examples">
        <span class="specimen-scenario-label">${this._isFullRustEditable() ? "Example" : "Try spec"}</span>
        ${presets
          .map(
            (p, idx) =>
              `<button type="button" class="specimen-chip" data-spec-preset="${idx}" aria-pressed="${idx === this._activePresetIdx ? "true" : "false"}">${escHtml(p.label)}</button>`
          )
          .join("")}
      </div>`;
    }

    const isInlineUnrun = mode === "inline";
    const isEditorPlate =
      (this._activeTab === "lean" && spec.engine === "lean4") ||
      (this._activeTab === "rust" && this._isFullRustEditable());

    this.innerHTML = `
      ${headerHtml}
      ${tabBarHtml}
      ${scenarioHtml}
      <div class="specimen-stale-slot"></div>
      <div class="specimen-plate ${isEditorPlate ? "specimen-plate--editor" : ""}" data-role="plate"></div>
      <div class="specimen-inputs-slot"></div>
      <div class="specimen-boot-slot" data-role="boot-slot"></div>
      <div class="specimen-actionbar" data-role="actionbar"></div>
      <div class="specimen-verdict" role="status" aria-live="polite" data-role="verdict">
        <div class="specimen-verdict-strip">
          <span class="verdict-pill tone-neutral" data-role="boundary-pill">${isInlineUnrun ? "CLICK TO RUN" : "READY"}</span>
          <span class="verdict-scope" data-role="scope-label">${escHtml(scopeLabel)}</span>
          <span class="verdict-latency" data-role="latency"></span>
        </div>
        <p class="specimen-verdict-summary" data-role="summary">${escHtml((spec.static_preview && spec.static_preview.verdict) || "")}</p>
        <div data-role="extra-out"></div>
      </div>
    `;

    this._bindTabAndScenarioEvents();
    this._renderPlate();
    this._renderInputs();
    this._renderActionBar();
  }

  _updateScenarioHighlight() {
    this.querySelectorAll(".specimen-chip[data-spec-preset]").forEach((b) => {
      const idx = Number(b.getAttribute("data-spec-preset"));
      b.setAttribute("aria-pressed", idx === this._activePresetIdx ? "true" : "false");
    });
  }

  _bindTabAndScenarioEvents() {
    this.querySelectorAll(".specimen-tab").forEach((btn) => {
      btn.addEventListener("click", async () => {
        this._activeTab = btn.getAttribute("data-tab");
        this.querySelectorAll(".specimen-tab").forEach((b) =>
          b.setAttribute("aria-selected", b === btn ? "true" : "false")
        );
        await this._renderPlate();
      });
    });

    this.querySelectorAll(".specimen-chip[data-variant]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const idx = Number(btn.getAttribute("data-variant"));
        this._activeVariantIdx = idx;
        this.querySelectorAll(".specimen-chip[data-variant]").forEach((b) =>
          b.setAttribute("aria-pressed", b === btn ? "true" : "false")
        );
        const v = this._spec.variants[idx];
        if (v && v.params) {
          if (Array.isArray(v.params.bytes)) this._sliceBytes = [...v.params.bytes];
          if (typeof v.params.mid === "number") this._sliceMid = v.params.mid;
        }
        this._mirCache = null;
        await this._renderPlate();
        this._renderInputs();
        await this.runActive();
      });
    });

    this.querySelectorAll(".specimen-chip[data-spec-preset]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const idx = Number(btn.getAttribute("data-spec-preset"));
        await this.applyRustPreset(idx);
      });
    });
  }

  async _switchToTab(tabKey) {
    if (this._activeTab === tabKey) return;
    this._activeTab = tabKey;
    this.querySelectorAll(".specimen-tab").forEach((b) =>
      b.setAttribute("aria-selected", b.getAttribute("data-tab") === tabKey ? "true" : "false")
    );
    await this._renderPlate();
  }

  async _renderPlate() {
    const plate = this.querySelector('[data-role="plate"]');
    if (!plate) return;
    const spec = this._spec;
    const v = (spec.variants && spec.variants[this._activeVariantIdx]) || null;

    const isEditor =
      (this._activeTab === "lean" && spec.engine === "lean4") ||
      (this._activeTab === "rust" && this._isFullRustEditable());
    plate.classList.toggle("specimen-plate--editor", isEditor);

    if (this._activeTab === "lean" && spec.engine === "lean4") {
      this._destroyEditors();
      const noticeHtml = this._proofOutOfSyncWithRust()
        ? `<div class="specimen-proof-notice">
             You edited the Rust function — <code>Check UB</code> works immediately on any <code>#![no_std]</code> Rust; <code>Verify Proof</code> requires updating <code>Proof.lean</code> below to match your new function.
           </div>`
        : "";
      plate.innerHTML = `
        <div class="specimen-plate-bar">
          <span>Proof.lean (editable below locked specification)</span>
          <span>⌘/Ctrl+Enter: Verify</span>
        </div>
        ${noticeHtml}
        <div class="specimen-cm-host specimen-cm-host--lean" data-role="cm-host"></div>
        <div data-role="diff-slot"></div>
      `;
      await this._mountLeanEditor();
      return;
    }

    this._destroyEditors();

    // Unified `Generated` tab for spec-pipeline specimens (Spec.lean | Expected.lean | Captured.lean)
    if (this._activeTab === "generated" && this._hasSpecPipeline()) {
      const sub = this._generatedSubTab || "spec";
      plate.innerHTML = `
        <div class="specimen-plate-bar">
          <div class="specimen-subtabs" role="group" aria-label="Generated artifacts">
            <button type="button" class="specimen-subtab" data-gen-sub="spec" aria-pressed="${sub === "spec" ? "true" : "false"}">Spec.lean</button>
            <button type="button" class="specimen-subtab" data-gen-sub="expected" aria-pressed="${sub === "expected" ? "true" : "false"}">Expected.lean</button>
            <button type="button" class="specimen-subtab" data-gen-sub="mir" aria-pressed="${sub === "mir" ? "true" : "false"}">Captured.lean</button>
          </div>
          <span>Generated contract &amp; captured MIR</span>
        </div>
        <pre class="specimen-code"><code data-role="generated-code">Loading...</code></pre>
      `;
      plate.querySelectorAll("[data-gen-sub]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          this._generatedSubTab = btn.getAttribute("data-gen-sub");
          await this._renderPlate();
        });
      });
      await this._fillGeneratedCode(plate.querySelector('[data-role="generated-code"]'));
      return;
    }

    if (this._activeTab === "mir") {
      const fid = (v && v.fixture_id) || (spec.tabs && spec.tabs.mir && spec.tabs.mir.fixture_id);
      plate.innerHTML = `
        <div class="specimen-plate-bar">
          <span>Captured rustc MIR</span>
          <span>Exact MIR evaluated by Anneal</span>
        </div>
        <pre class="specimen-code"><code>Loading captured MIR...</code></pre>
      `;
      if (fid) {
        try {
          if (!this._mirCache || this._mirCache.fid !== fid) {
            const text = await getAnnealRuntime().fetchFixtureText(fid);
            const pretty = text.trimStart().startsWith("{")
              ? JSON.stringify(JSON.parse(text), null, 2)
              : text;
            this._mirCache = { fid, pretty };
          }
          const snippet = this._mirCache.pretty.slice(0, 18000);
          plate.querySelector("code").textContent =
            this._mirCache.pretty.length > 18000
              ? `${snippet}\n... (${this._mirCache.pretty.length.toLocaleString()} bytes total)`
              : snippet;
        } catch (e) {
          plate.querySelector("code").textContent = `Could not load MIR: ${e.message || e}`;
        }
      }
      return;
    }

    if (this._activeTab === "spec" && spec.tabs && spec.tabs.spec) {
      const s = spec.tabs.spec;
      plate.innerHTML = `
        <div class="specimen-plate-bar">
          <span>${escHtml(s.label || "Specification")}</span>
          <span>Review Boundary</span>
        </div>
        <pre class="specimen-code"><code>${escHtml(s.code)}</code></pre>
      `;
      return;
    }

    if (this._activeTab === "receipt" && spec.tabs && spec.tabs.receipt) {
      const r = spec.tabs.receipt;
      plate.innerHTML = `
        <div class="specimen-plate-bar">
          <span>${escHtml(r.label || "Receipt Schema v3")}</span>
          <span>Structured Audit Record</span>
        </div>
        <pre class="specimen-code"><code>${escHtml(r.code)}</code></pre>
      `;
      return;
    }

    // Rust tab: Live editable (`spec_only` or `full_rust`) with 1-line collapsed live Spec.lean strip
    const rustTab = (spec.tabs && spec.tabs.rust) || {};
    if (this._hasSpecPipeline()) {
      const isFullRust = this._isFullRustEditable();
      plate.innerHTML = `
        <div class="specimen-plate-bar">
          <span>${escHtml(rustTab.source_ref || (isFullRust ? "lib.rs (#![no_std])" : "Program (Rust)"))}</span>
          <span>${escHtml(rustTab.badge || (isFullRust ? "Editable Rust + #[anneal::spec]" : "Editable #[anneal::spec] · Pinned body"))}</span>
        </div>
        ${
          isFullRust
            ? ""
            : `<div class="specimen-locked-toast" data-role="locked-toast" hidden>
                 Function signature &amp; body are pinned to captured MIR — edit <code>#[anneal::spec(...)]</code> above.
               </div>`
        }
        <div class="specimen-cm-host ${isFullRust ? "specimen-cm-host--full-rust" : ""}" data-role="rust-cm-host"></div>
        <div data-role="spec-strip-slot"></div>
      `;
      await this._mountRustSpecEditor();
      this._paintLoweredSpec();
      return;
    }

    // Default: Clean typographic Rust specimen plate (no boilerplate plumbing footnote)
    const code = (v && v.code) || rustTab.code || "";
    const hlLines = (v && v.highlight_lines) || rustTab.highlight_lines || [];
    const okLines = (v && v.ok_lines) || rustTab.ok_lines || [];
    const srcRef = (v && v.source_ref) || rustTab.source_ref || "";
    plate.innerHTML = `
      ${
        srcRef
          ? `<div class="specimen-plate-bar"><span>${escHtml(srcRef)}</span></div>`
          : ""
      }
      <pre class="specimen-code"><code>${renderCodeWithHighlights(code, hlLines, okLines)}</code></pre>
    `;
  }

  async _fillGeneratedCode(codeEl) {
    if (!codeEl) return;
    const sub = this._generatedSubTab || "spec";
    const low = this._lastLowered;
    if (sub === "spec") {
      if (low && low.ok && !low.noSpecs && low.spec_lean) {
        codeEl.textContent = low.spec_lean;
      } else if (low && low.noSpecs) {
        codeEl.textContent =
          "-- No #[anneal::spec(...)] attributes in the current Rust buffer.\n-- Add #[anneal::spec(ensures(...))] to generate Spec.lean.";
      } else if (low && !low.ok) {
        codeEl.textContent =
          "-- Spec lowering failed; fix the inline diagnostic on the Rust tab to regenerate Spec.lean.";
      } else {
        codeEl.textContent = "-- Spec.lean will appear here.";
      }
      return;
    }
    if (sub === "expected") {
      if (low && low.ok && low.expected_lean) {
        codeEl.textContent = low.expected_lean;
      } else {
        codeEl.textContent =
          "-- Expected.lean binds Captured.program and Spec.specs into the locked verification theorem.";
      }
      return;
    }
    // Captured.lean
    if (this._isBrowserRustMode()) {
      codeEl.textContent =
        (this._capture && this._capture.capturedLean) ||
        "-- Click \"Check UB\" or \"Verify Proof\" to compile your Rust code into Captured.lean.";
      return;
    }
    const fid =
      (this._spec && this._spec.spec_pipeline && this._spec.spec_pipeline.captured_lean_fixture_id) ||
      (this._spec && this._spec.tabs && this._spec.tabs.mir && this._spec.tabs.mir.fixture_id);
    if (fid) {
      try {
        if (!this._mirCache || this._mirCache.fid !== fid) {
          const text = await getAnnealRuntime().fetchFixtureText(fid);
          this._mirCache = { fid, pretty: text };
        }
        codeEl.textContent = this._mirCache.pretty;
      } catch (e) {
        codeEl.textContent = `-- Could not load Captured.lean: ${e.message || e}`;
      }
    }
  }

  _renderInputs() {
    const slot = this.querySelector(".specimen-inputs-slot");
    if (!slot) return;
    const spec = this._spec;
    const v = (spec.variants && spec.variants[this._activeVariantIdx]) || null;
    if (spec.engine !== "mir_eval" || !v || v.control !== "slice_split") {
      slot.innerHTML = "";
      return;
    }
    const len = this._sliceBytes.length;
    const mid = this._sliceMid;
    const oob = mid > len;
    const ribbon = this._sliceBytes
      .map((b, i) => {
        const cls = oob ? "byte-oob" : i < mid ? "byte-left" : "byte-right";
        return `<span class="specimen-byte-cell ${cls}"><span class="specimen-byte-idx">[${i}]</span>${b}</span>`;
      })
      .join("");
    const oobCell = oob
      ? `<span class="specimen-byte-cell byte-oob"><span class="specimen-byte-idx">mid=${mid}</span>OOB!</span>`
      : "";

    slot.innerHTML = `
      <div class="specimen-inputs">
        <div class="specimen-input-group">
          <label for="mid-${escHtml(spec.id)}"><strong>mid = ${mid}</strong> (len = ${len})</label>
          <input id="mid-${escHtml(spec.id)}" type="range" min="0" max="${len + 2}" value="${mid}" data-role="mid-slider">
        </div>
        <div class="specimen-input-group">
          <span>slice bytes:</span>
          <span class="specimen-byte-ribbon">${ribbon}${oobCell}</span>
        </div>
      </div>
    `;

    const slider = slot.querySelector('[data-role="mid-slider"]');
    slider.addEventListener("input", () => {
      this._sliceMid = Number(slider.value);
      this._renderInputs();
      const nextSlider = this.querySelector('[data-role="mid-slider"]');
      if (nextSlider) nextSlider.focus();
      clearTimeout(this._debounceTimer);
      this._debounceTimer = setTimeout(() => this.runActive(), 140);
    });
  }

  _computeSizeHint() {
    const spec = this._spec;
    if (!spec || spec.engine !== "lean4") return "";
    const rt = getAnnealRuntime();
    const overlays = this._requiredOverlays();
    const leanReady = this._isLeanFullyReady();
    if (this._isBrowserRustMode()) {
      const rustcReady = rt.isRustcReady();
      if (!rustcReady && !leanReady) {
        return this._rustHasAnnealSpec()
          ? "First run downloads ~25 MiB (Check UB) or ~62 MiB (Verify)"
          : "First run downloads ~25 MiB locally";
      }
      if (rustcReady && !leanReady && this._rustHasAnnealSpec()) {
        return "Verify downloads ~37 MiB locally";
      }
      return "";
    }
    if (leanReady) return "";
    const needsTrusted = overlays.includes("trusted");
    if (needsTrusted && rt.isLeanReady()) return "First run downloads ~8 MiB locally";
    if (needsTrusted) return "First run downloads ~37 MiB locally";
    return "First run downloads ~29 MiB locally";
  }

  _updateSizeHint() {
    const el = this.querySelector('[data-role="size-note"]');
    if (el) el.textContent = this._computeSizeHint();
  }

  _renderOverflowMenu(includeCache = false, includeDiff = false) {
    const spec = this._spec;
    const hasCli = Boolean(spec && spec.cli_hint);
    if (!hasCli && !includeCache && !includeDiff) return "";
    return `
      <details class="specimen-menu" data-role="more-menu">
        <summary aria-label="More options">&middot;&middot;&middot;</summary>
        <div class="specimen-menu-pop">
          ${
            includeDiff
              ? `<button type="button" class="specimen-menu-item" data-act="diff-lean">${this._showingDiff ? "Hide proof diff" : "Show proof diff"}</button>`
              : ""
          }
          ${
            includeCache
              ? `<button type="button" class="specimen-menu-item" data-act="clear-cache">Clear local cache</button>`
              : ""
          }
          ${
            hasCli
              ? `<div class="specimen-menu-section">Run locally (CLI)<code>${escHtml(spec.cli_hint)}</code></div>`
              : ""
          }
        </div>
      </details>
    `;
  }

  _renderActionBar() {
    const bar = this.querySelector('[data-role="actionbar"]');
    if (!bar) return;
    const spec = this._spec;

    if (spec.engine === "static_preview") {
      bar.innerHTML = `
        <div class="specimen-actions">
          <a class="specimen-btn specimen-btn-primary" href="${escHtml(resolveSiteUrl("play/"))}">Open Playground &rarr;</a>
          <a class="specimen-btn" href="https://github.com/google/anneal/blob/main/docs/alpha.md">Alpha Guide</a>
        </div>
      `;
      return;
    }

    if (spec.engine === "lean4") {
      const isLiveRust = this._isBrowserRustMode();
      const hasSpecs = !isLiveRust || this._rustHasAnnealSpec();
      const specOk = !this._hasSpecPipeline() || !hasSpecs || !this._lastLowered || this._lastLowered.ok;
      const dirty = this._isBufferDirty();
      const showSolution = this._hasDistinctSolution();
      const isTamperLesson = this._isTamperLesson();
      const sizeHint = this._computeSizeHint();

      let primaryButtonsHtml = "";
      if (isLiveRust) {
        if (hasSpecs) {
          primaryButtonsHtml = `
            <button type="button" class="specimen-btn specimen-btn-primary" data-act="verify-lean" ${specOk ? "" : "disabled"}>Verify Proof (⌘↵)</button>
            <button type="button" class="specimen-btn" data-act="capture-mir-eval">Check UB</button>
          `;
        } else {
          primaryButtonsHtml = `
            <button type="button" class="specimen-btn specimen-btn-primary" data-act="capture-mir-eval">Check UB (⌘↵)</button>
          `;
        }
      } else {
        primaryButtonsHtml = `
          <button type="button" class="specimen-btn specimen-btn-primary" data-act="verify-lean" ${specOk ? "" : "disabled"}>Verify (⌘↵)</button>
        `;
      }

      const tamperHtml = isTamperLesson
        ? `
          <button type="button" class="specimen-btn specimen-btn-danger" data-act="cheat-sorry">+ Insert sorry</button>
          <button type="button" class="specimen-btn specimen-btn-danger" data-act="cheat-axiom">+ Insert custom axiom</button>
        `
        : `
          <details class="specimen-menu" data-role="tamper-menu">
            <summary>Try breaking it &#9662;</summary>
            <div class="specimen-menu-pop">
              <button type="button" class="specimen-menu-item" data-act="cheat-sorry">Insert sorry (incomplete proof)</button>
              <button type="button" class="specimen-menu-item" data-act="cheat-axiom">Insert custom axiom (forged claim)</button>
            </div>
          </details>
        `;

      bar.innerHTML = `
        <div class="specimen-actions">
          ${primaryButtonsHtml}
          <button type="button" class="specimen-btn" data-act="cancel-lean" hidden>Cancel</button>
          <button type="button" class="specimen-btn specimen-btn-quiet" data-act="reset-lean" ${dirty ? "" : "disabled"}>Reset</button>
          <button type="button" class="specimen-btn specimen-btn-quiet" data-act="undo-reset" hidden>Undo</button>
          ${
            showSolution
              ? `<button type="button" class="specimen-btn" data-act="solution-lean">Show Solution</button>`
              : ""
          }
          ${tamperHtml}
        </div>
        <div class="specimen-actions">
          <span class="specimen-size-note" data-role="size-note">${escHtml(sizeHint)}</span>
          ${this._renderOverflowMenu(true, showSolution)}
        </div>
      `;

      const verifyBtn = bar.querySelector('[data-act="verify-lean"]');
      if (verifyBtn) verifyBtn.addEventListener("click", () => this.runActive());
      const mirEvalBtn = bar.querySelector('[data-act="capture-mir-eval"]');
      if (mirEvalBtn) mirEvalBtn.addEventListener("click", () => this._runBrowserMirEval());
      bar.querySelector('[data-act="cancel-lean"]').addEventListener("click", () => {
        getAnnealRuntime().cancelLean();
        this._clearBootSlot();
        this._setVerdict("CANCELLED", "tone-warn", "Verification cancelled (local cache preserved).");
        this._renderActionBar();
      });
      bar.querySelector('[data-act="reset-lean"]').addEventListener("click", () => {
        if (this._hasSpecPipeline()) {
          this._liveSpecText = this._baseRustText;
          if (this._rustCm6) this._rustCm6.setEditableSpec(this._baseRustText);
          if (this._isFullRustEditable()) {
            this._capture = null;
            this._matchedProofRustText = this._baseRustText;
          }
          this._liveProofBody = this._baseProofBody;
          if (this._cm6) this._cm6.setEditableBody(this._baseProofBody);
          this._saveLeanBuffer(this._baseProofBody, false);
          this._lowerCurrentSpec(true);
          this._renderActionBar();
          return;
        }
        if (!this._cm6) return;
        this._preResetBuffer = this._cm6.getEditableBody();
        this._cm6.setEditableBody(this._baseProofBody);
        this._liveProofBody = this._baseProofBody;
        bar.querySelector('[data-act="undo-reset"]').hidden = false;
        this._saveLeanBuffer(this._baseProofBody, false);
        this._syncResetButton();
      });
      bar.querySelector('[data-act="undo-reset"]').addEventListener("click", () => {
        if (!this._cm6 || this._preResetBuffer === null) return;
        this._cm6.setEditableBody(this._preResetBuffer);
        this._liveProofBody = this._preResetBuffer;
        this._preResetBuffer = null;
        bar.querySelector('[data-act="undo-reset"]').hidden = true;
        this._syncResetButton();
      });

      const solBtn = bar.querySelector('[data-act="solution-lean"]');
      if (solBtn) {
        solBtn.addEventListener("click", async () => {
          this._liveProofBody = spec.lean.solution;
          if (this._cm6) this._cm6.setEditableBody(spec.lean.solution);
          this._syncResetButton();
          await this.runActive();
        });
      }

      const diffBtn = bar.querySelector('[data-act="diff-lean"]');
      if (diffBtn) {
        diffBtn.addEventListener("click", () => {
          const more = bar.querySelector('[data-role="more-menu"]');
          if (more) more.open = false;
          this._showingDiff = !this._showingDiff;
          diffBtn.textContent = this._showingDiff ? "Hide proof diff" : "Show proof diff";
          const slot = this.querySelector('[data-role="diff-slot"]');
          if (!slot || !this._cm6) return;
          slot.innerHTML = this._showingDiff
            ? `<div class="specimen-diff-box">${simpleLineDiff(spec.lean.editable_starter, this._cm6.getEditableBody())}</div>`
            : "";
        });
      }

      const clearBtn = bar.querySelector('[data-act="clear-cache"]');
      if (clearBtn) {
        clearBtn.addEventListener("click", async () => {
          const rt = getAnnealRuntime();
          rt.cancelLean();
          const res = await rt.clearOpfs();
          const cleared = Boolean(
            (res && res.lean && res.lean.ok && res.lean.out && res.lean.out.cleared) ||
              (res && res.rustc && res.rustc.ok && res.rustc.out && res.rustc.out.cleared)
          );
          clearBtn.textContent = cleared ? "Cache cleared" : "No local cache";
          this._updateSizeHint();
          setTimeout(() => {
            clearBtn.textContent = "Clear local cache";
          }, 1500);
        });
      }

      const injectTamper = async (bodyText) => {
        const menu = bar.querySelector('[data-role="tamper-menu"]');
        if (menu) menu.open = false;
        this._liveProofBody = bodyText;
        // Switch to Proof tab so the user sees the injected cheat get rejected!
        if (this._activeTab !== "lean") {
          await this._switchToTab("lean");
        }
        if (this._cm6) this._cm6.setEditableBody(bodyText);
        this._syncResetButton();
        await this.runActive();
      };

      const sorryBtn = bar.querySelector('[data-act="cheat-sorry"]');
      if (sorryBtn) {
        sorryBtn.addEventListener("click", () =>
          injectTamper(spec.lean.sorry_cheat || spec.lean.editable_starter)
        );
      }
      const axBtn = bar.querySelector('[data-act="cheat-axiom"]');
      if (axBtn) {
        axBtn.addEventListener("click", () =>
          injectTamper(
            spec.lean.axiom_cheat ||
              "axiom cheat : False\ntheorem " +
                (spec.lean.target_theorem || "verify") +
                " := False.elim cheat"
          )
        );
      }
      return;
    }

    // Concrete check / Receipt / Quorum action bar
    const v = (spec.variants && spec.variants[this._activeVariantIdx]) || null;
    const isMir = spec.engine === "mir_eval";
    const runLabel = isMir
      ? "Check UB"
      : spec.engine === "receipt" || spec.engine === "receipt_diff"
      ? "Inspect Receipt"
      : "Replay in Kernels";
    bar.innerHTML = `
      <div class="specimen-actions">
        <button type="button" class="specimen-btn specimen-btn-primary" data-act="run">${runLabel}</button>
        ${isMir ? `<button type="button" class="specimen-btn" data-act="probe">Probe 32 Inputs</button>` : ""}
      </div>
      <div class="specimen-actions">
        ${this._renderOverflowMenu(false, false)}
      </div>
    `;
    bar.querySelector('[data-act="run"]').addEventListener("click", () => this.runActive());
    const probeBtn = bar.querySelector('[data-act="probe"]');
    if (probeBtn) {
      probeBtn.addEventListener("click", () => this._runMirProbe(v));
    }
  }

  _syncResetButton() {
    const resetBtn = this.querySelector('[data-act="reset-lean"]');
    if (resetBtn) resetBtn.disabled = !this._isBufferDirty();
  }

  _clearBootSlot() {
    const slot = this.querySelector('[data-role="boot-slot"]');
    if (slot) slot.innerHTML = "";
  }

  _showInlineProgress(initialText = "Loading...") {
    const slot = this.querySelector('[data-role="boot-slot"]');
    if (!slot) return { fill: null, text: null };
    slot.innerHTML = `
      <div class="specimen-inline-boot">
        <div class="specimen-progress-bar"><div class="specimen-progress-fill" data-role="progress-fill"></div></div>
        <div class="specimen-progress-text" data-role="progress-text">${escHtml(initialText)}</div>
      </div>
    `;
    return {
      fill: slot.querySelector('[data-role="progress-fill"]'),
      text: slot.querySelector('[data-role="progress-text"]'),
    };
  }

  async _confirmMobileDownloadIfNeeded(approxSizeText) {
    if (!isConstrainedDevice() || this._mobileConfirmed) return true;
    const slot = this.querySelector('[data-role="boot-slot"]');
    if (!slot) return true;
    return await new Promise((resolve) => {
      slot.innerHTML = `
        <div class="specimen-inline-boot">
          <div class="specimen-confirm-row">
            <span><strong>Mobile / low-memory device:</strong> First run downloads ${escHtml(approxSizeText)} locally (~300 MiB RAM).</span>
            <div class="specimen-actions">
              <button type="button" class="specimen-btn specimen-btn-primary" data-act="confirm-dl">Continue</button>
              <button type="button" class="specimen-btn" data-act="cancel-dl">Cancel</button>
            </div>
          </div>
        </div>
      `;
      slot.querySelector('[data-act="confirm-dl"]').addEventListener("click", () => {
        this._mobileConfirmed = true;
        slot.innerHTML = "";
        resolve(true);
      });
      slot.querySelector('[data-act="cancel-dl"]').addEventListener("click", () => {
        slot.innerHTML = "";
        resolve(false);
      });
    });
  }

  async _ensureRustcLoaded() {
    const rt = getAnnealRuntime();
    if (rt.isRustcReady()) return true;
    if (!(await this._confirmMobileDownloadIfNeeded("~25 MiB"))) return false;
    if (this._rustcBooting) return false;
    this._rustcBooting = true;
    const { fill, text } = this._showInlineProgress("Preparing local Rust compiler...");
    try {
      await rt.initRustc((p) => {
        if (fill) fill.style.width = `${p.pct}%`;
        if (text) text.textContent = p.detail || `Loading Rust compiler (${p.pct}%)`;
      });
      this._clearBootSlot();
      this._updateSizeHint();
      return true;
    } catch (e) {
      this._clearBootSlot();
      this._setVerdict("ERROR", "tone-fail", `Rust compiler boot failed: ${e.message || e}`);
      return false;
    } finally {
      this._rustcBooting = false;
    }
  }

  async _ensureLeanLoaded() {
    const rt = getAnnealRuntime();
    const overlays = this._requiredOverlays();
    if (this._isLeanFullyReady()) return true;
    const sizeText = overlays.includes("trusted")
      ? rt.isLeanReady()
        ? "~8 MiB"
        : "~37 MiB"
      : "~29 MiB";
    if (!(await this._confirmMobileDownloadIfNeeded(sizeText))) return false;
    if (this._leanBooting) return false;
    this._leanBooting = true;
    const { fill, text } = this._showInlineProgress("Preparing Lean 4 verifier...");
    try {
      await rt.initLean((p) => {
        if (fill) fill.style.width = `${p.pct}%`;
        if (text) text.textContent = p.detail || `Loading Lean 4 (${p.pct}%)`;
      }, overlays);
      this._clearBootSlot();
      this._updateSizeHint();
      return true;
    } catch (e) {
      this._clearBootSlot();
      this._setVerdict("ERROR", "tone-fail", `Lean 4 boot failed: ${e.message || e}`);
      return false;
    } finally {
      this._leanBooting = false;
    }
  }

  async _mountRustSpecEditor() {
    if (!this._hasSpecPipeline() || this._activeTab !== "rust") return;
    const host = this.querySelector('[data-role="rust-cm-host"]');
    if (!host) return;
    const token = ++this._rustMountToken;
    if (this._rustCm6) {
      this._liveSpecText = this._rustCm6.getEditableSpec();
      this._rustCm6.destroy();
      this._rustCm6 = null;
    }
    const rustTab = this._spec.tabs.rust;
    const cm6Mod = await getAnnealRuntime().loadCm6();
    if (token !== this._rustMountToken || !this._mounted || this._activeTab !== "rust") return;
    if (this._rustCm6) {
      this._rustCm6.destroy();
      this._rustCm6 = null;
    }
    host.innerHTML = "";
    const isFullRust = this._isFullRustEditable();
    this._rustCm6 = cm6Mod.createRustSpecEditor({
      parent: host,
      lockedHeader: isFullRust ? "" : rustTab.locked_header || "",
      editableSpec:
        this._liveSpecText !== null
          ? this._liveSpecText
          : isFullRust
          ? rustTab.code || ""
          : rustTab.editable_spec || "",
      lockedFnBody: isFullRust ? "" : rustTab.locked_fn_body || "",
      onRun: () => {
        if (this._isBrowserRustMode() && !this._rustHasAnnealSpec()) {
          this._runBrowserMirEval();
        } else {
          this.runActive();
        }
      },
      onChange: () => {
        if (this._rustCm6) this._liveSpecText = this._rustCm6.getEditableSpec();
        this._syncResetButton();
        clearTimeout(this._specLowerTimer);
        this._specLowerTimer = setTimeout(() => this._lowerCurrentSpec(true), 140);
      },
      onEscape: () => {
        const vBtn =
          this.querySelector('[data-act="verify-lean"]') ||
          this.querySelector('[data-act="capture-mir-eval"]');
        if (vBtn) vBtn.focus();
      },
      onLockedEdit: () => {
        const toast = this.querySelector('[data-role="locked-toast"]');
        if (!toast) return;
        toast.hidden = false;
        clearTimeout(this._lockedToastTimer);
        this._lockedToastTimer = setTimeout(() => {
          if (toast) toast.hidden = true;
        }, 3200);
      },
    });
  }

  async _lowerCurrentSpec(updateVerdict = true) {
    if (!this._hasSpecPipeline()) return null;
    const token = ++this._specLowerToken;
    const rt = getAnnealRuntime();
    const isLiveRust = this._isBrowserRustMode();
    const rustSource = this._fullRustSource();

    if (isLiveRust && !this._rustHasAnnealSpec()) {
      this._lastLowered = {
        ok: true,
        noSpecs: true,
        ms: 0,
        spec_lean: "",
        expected_lean: "",
        diagnostics: [],
      };
      this._paintLoweredSpec();
      this._renderActionBar();
      return this._lastLowered;
    }

    if (!isLiveRust && !this._capture) {
      this._capture = await rt.resolveCapture(this._spec);
    }
    const res = await rt.resolveSpec(this._spec, this._capture, rustSource);
    if (token !== this._specLowerToken || !this._mounted) return null;
    this._lastLowered = res;
    this._paintLoweredSpec();
    this._renderActionBar();

    if (updateVerdict) {
      if (!res.ok) {
        const first = (res.diagnostics && res.diagnostics[0]) || null;
        const msg = first
          ? `[${first.code}] ${first.message}${first.help ? ` — ${first.help}` : ""}`
          : res.error || "Rust specification syntax error.";
        // Single clean line in verdict (inline squiggle + 1-line strip above avoid triple error rendering!)
        this._setVerdict("SPEC ERROR", "tone-fail", msg, null, "", "Formal Proof");
      } else {
        this._setVerdict(
          "READY",
          "tone-neutral",
          "Specification updated. Click Verify to check the proof against captured MIR.",
          null,
          "",
          "Formal Proof"
        );
      }
    }
    return res;
  }

  _paintLoweredSpec() {
    const low = this._lastLowered;
    if (!low) return;
    if (this._rustCm6) {
      this._rustCm6.setSpecDiagnostics(low.ok ? [] : low.diagnostics || []);
    }
    if (this._activeTab === "generated") {
      this._fillGeneratedCode(this.querySelector('[data-role="generated-code"]'));
      return;
    }
    const slot = this.querySelector('[data-role="spec-strip-slot"]');
    if (!slot) return;

    if (low.noSpecs) {
      slot.innerHTML = `<div class="specimen-spec-strip-note">No <code>#[anneal::spec]</code> — <strong>Check UB</strong> runs on any <code>#![no_std]</code> Rust.</div>`;
      return;
    }

    const wasOpen = Boolean(slot.querySelector("details[open]"));
    if (!low.ok) {
      const first = (low.diagnostics && low.diagnostics[0]) || null;
      const summary = first
        ? `Spec error: [${first.code}] ${first.message}`
        : "Spec error — fix the highlighted Rust attribute above";
      const rendered = (low.diagnostics || []).map((d) => d.rendered || d.message).join("\n");
      slot.innerHTML = `
        <details class="specimen-spec-strip is-error" data-role="spec-strip" ${wasOpen ? "open" : ""}>
          <summary data-role="spec-strip-summary">${escHtml(summary)}</summary>
          ${rendered ? `<pre class="specimen-spec-diag">${escHtml(rendered)}</pre>` : ""}
        </details>
      `;
      return;
    }

    const fnIdx = (low.spec_lean || "").indexOf("def fn0_id");
    const nsIdx = (low.spec_lean || "").indexOf("namespace Spec");
    const cut = fnIdx >= 0 ? fnIdx : nsIdx;
    const preview = cut >= 0 ? low.spec_lean.slice(cut) : low.spec_lean || "";
    slot.innerHTML = `
      <details class="specimen-spec-strip" data-role="spec-strip" ${wasOpen ? "open" : ""}>
        <summary data-role="spec-strip-summary">Spec.lean updated &mdash; inspect generated contract</summary>
        <pre class="specimen-live-spec-code"><code data-role="live-spec-preview">${escHtml(preview)}</code></pre>
      </details>
    `;
  }

  _saveLeanBuffer(code, solved) {
    try {
      localStorage.setItem(
        this._storageKey(),
        JSON.stringify({
          fixtureSha8: this._fixtureSha8(),
          code,
          solved: Boolean(solved),
          updatedAt: Date.now(),
        })
      );
    } catch {
      // ignore storage quota errors
    }
  }

  async _mountLeanEditor() {
    const spec = this._spec;
    if (!spec || !spec.lean) return;
    const host = this.querySelector('[data-role="cm-host"]');
    if (!host) return;
    const token = ++this._leanMountToken;
    if (this._cm6) {
      this._liveProofBody = this._cm6.getEditableBody();
      this._cm6.destroy();
      this._cm6 = null;
    }

    let initialBody =
      this._liveProofBody !== null ? this._liveProofBody : spec.lean.editable_starter;
    const staleSlot = this.querySelector(".specimen-stale-slot");
    if (staleSlot) staleSlot.innerHTML = "";
    try {
      const saved = JSON.parse(localStorage.getItem(this._storageKey()) || "null");
      if (
        !this._isBrowserRustMode() &&
        saved &&
        typeof saved.code === "string" &&
        initialBody === spec.lean.editable_starter
      ) {
        initialBody = saved.code;
        this._liveProofBody = initialBody;
        if (saved.fixtureSha8 && saved.fixtureSha8 !== this._fixtureSha8() && staleSlot) {
          staleSlot.innerHTML = `
            <div class="specimen-stale-banner">
              <span>This stop was updated since your last visit. Your saved buffer is preserved.</span>
              <button type="button" class="specimen-btn" data-act="reset-latest">Reset to latest</button>
            </div>
          `;
          staleSlot.querySelector('[data-act="reset-latest"]').addEventListener("click", () => {
            this._liveProofBody = spec.lean.editable_starter;
            if (this._cm6) this._cm6.setEditableBody(spec.lean.editable_starter);
            this._saveLeanBuffer(spec.lean.editable_starter, false);
            staleSlot.innerHTML = "";
            this._syncResetButton();
          });
        }
      }
    } catch {
      // ignore
    }

    const cm6Mod = await getAnnealRuntime().loadCm6();
    if (token !== this._leanMountToken || !this._mounted || this._activeTab !== "lean") return;
    if (this._cm6) {
      this._cm6.destroy();
      this._cm6 = null;
    }
    host.innerHTML = "";
    this._cm6 = cm6Mod.createLeanEditor({
      parent: host,
      lockedPreamble: spec.lean.locked_preamble,
      editableBody: initialBody,
      lockedEpilogue: spec.lean.locked_epilogue,
      onRun: () => this.runActive(),
      onChange: (body) => {
        this._liveProofBody = body;
        this._saveLeanBuffer(body, false);
        this._syncResetButton();
        if (this._showingDiff) {
          const slot = this.querySelector('[data-role="diff-slot"]');
          if (slot) {
            slot.innerHTML = `<div class="specimen-diff-box">${simpleLineDiff(spec.lean.editable_starter, body)}</div>`;
          }
        }
      },
      onEscape: () => {
        const vBtn = this.querySelector('[data-act="verify-lean"]');
        if (vBtn) vBtn.focus();
      },
    });
    this._syncResetButton();
  }

  _setVerdict(
    boundaryText,
    toneClass,
    summaryText,
    latencyMs = null,
    extraHtml = "",
    scopeOverride = null
  ) {
    const bPill = this.querySelector('[data-role="boundary-pill"]');
    const scopeEl = this.querySelector('[data-role="scope-label"]');
    const lat = this.querySelector('[data-role="latency"]');
    const sum = this.querySelector('[data-role="summary"]');
    const extra = this.querySelector('[data-role="extra-out"]');
    if (bPill) {
      bPill.textContent = boundaryText;
      bPill.className = `verdict-pill ${toneClass}`;
    }
    if (scopeEl && scopeOverride) {
      scopeEl.textContent = scopeOverride;
    }
    if (lat) {
      lat.textContent = latencyMs !== null ? formatDuration(latencyMs) : "";
    }
    if (sum) sum.textContent = summaryText;
    if (extra) extra.innerHTML = extraHtml;
  }

  _paintRustcDiagnostics(cap) {
    if (!this._rustCm6) return;
    const mapped = (cap && cap.rustcDiagnostics ? cap.rustcDiagnostics : []).map((d) => ({
      lo_line: d.line,
      lo_col: d.col,
      hi_line: d.line,
      hi_col: d.col + (d.spanLen || 1),
      severity: d.severity,
      code: d.code,
      message: d.message,
    }));
    this._rustCm6.setSpecDiagnostics(mapped);
  }

  _formatRustcFailureSummary(cap) {
    const first = cap && cap.rustcDiagnostics && cap.rustcDiagnostics[0];
    if (first) {
      return `[${first.code}] line ${first.line}:${first.col}: ${first.message}`;
    }
    const firstErrLine = String((cap && cap.stderr) || "")
      .split(/\r?\n/)
      .find((l) => /^error/i.test(l.trim()));
    if (firstErrLine) return firstErrLine.trim();
    return (cap && cap.trapMessage) || "Rust compilation failed.";
  }

  async _runBrowserMirEval() {
    const spec = this._spec;
    const rt = getAnnealRuntime();
    if (!spec || !this._isBrowserRustMode()) return;
    if (!(await this._ensureRustcLoaded())) return;

    const token = ++this._runToken;
    const rustSource = this._fullRustSource();
    this._setVerdict("COMPILING...", "tone-neutral", "Compiling Rust to MIR...", null, "", "Concrete Check");
    try {
      const cap = await rt.resolveCapture(spec, rustSource);
      if (token !== this._runToken) return;
      if (!cap.ok) {
        this._paintRustcDiagnostics(cap);
        this._setVerdict(
          "RUSTC ERROR",
          "tone-fail",
          this._formatRustcFailureSummary(cap),
          cap.captureMs,
          `<details class="specimen-details" open><summary>Compiler diagnostics</summary><pre class="specimen-spec-diag">${escHtml(cap.stderr || cap.trapMessage || "(no stderr)")}</pre></details>`,
          "Concrete Check"
        );
        return;
      }
      this._capture = cap;
      if (this._rustCm6 && (!this._lastLowered || this._lastLowered.ok)) {
        this._rustCm6.setSpecDiagnostics([]);
      }
      if (this._activeTab === "generated") {
        await this._fillGeneratedCode(this.querySelector('[data-role="generated-code"]'));
      }

      this._setVerdict("CHECKING UB...", "tone-neutral", "Evaluating captured MIR on concrete inputs...", null, "", "Concrete Check");
      const res = await rt.probeMirText(cap.captureJson, { max_cases: 32, include_unsafe: true });
      if (token !== this._runToken) return;
      const out = res.out || {};
      if (!res.ok || !out.ok) {
        this._setVerdict("MIR EVAL ERROR", "tone-fail", out.error || res.error || "MIR probe failed", res.ms, "", "Concrete Check");
        return;
      }
      const reports = Array.isArray(out.reports) ? out.reports : [];
      const ubRep = reports.find(
        (r) =>
          r.first_replayable_undefined ||
          r.first_undefined ||
          Number(r.replayable_undefined_count || r.undefined_count || 0) > 0
      );
      const firstUb = ubRep && (ubRep.first_replayable_undefined || ubRep.first_undefined);
      const totalCases = reports.reduce((acc, r) => acc + Number(r.cases_run || 0), 0);
      const diagMeta = `Capture: ${cap.cacheHit ? "cached (0 ms)" : `${cap.captureMs} ms (${cap.usedSyncOpfs ? "SyncOPFSFile" : "mem"}, ${cap.wasmMemMiB} MiB Wasm)`} · MIR Eval: ${res.ms} ms\n\n`;
      let summary;
      if (ubRep) {
        const floc = firstUb && firstUb.fault_location;
        const fval = firstUb && firstUb.trace && firstUb.trace.outcome && firstUb.trace.outcome.value;
        const locStr = floc ? ` at MIR block_idx=${floc.block_idx}, stmt_idx=${floc.stmt_idx}` : "";
        const why = fval ? ` (${fval.ub_class || fval.kind}: ${fval.reason || ""})` : "";
        summary = `Undefined behavior caught${locStr}${why} across ${totalCases} probed input(s).`;
      } else {
        summary = `Probed ${totalCases} concrete input(s) with zero UB (bounded check — verify in Lean 4 for a universal proof).`;
      }
      this._setVerdict(
        ubRep ? "UB CAUGHT" : "PROBED CLEAN",
        ubRep ? "tone-fail" : "tone-ok",
        summary,
        +(Number(cap.captureMs || 0) + Number(res.ms || 0)).toFixed(1),
        `<details class="specimen-details"><summary>Receipt, Trace &amp; Timings</summary><pre>${escHtml(diagMeta + JSON.stringify(reports, null, 2))}</pre></details>`,
        "Concrete Check"
      );
    } catch (e) {
      if (token !== this._runToken) return;
      this._setVerdict("ERROR", "tone-fail", e.message || String(e), null, "", "Concrete Check");
    }
  }

  async _runMirProbe(variant) {
    const fid = (variant && variant.fixture_id) || this._spec.fixture_id;
    const token = ++this._runToken;
    this._setVerdict("CHECKING UB...", "tone-neutral", "Evaluating captured MIR on 32 concrete inputs...", null, "", "Concrete Check");
    try {
      const res = await getAnnealRuntime().probeMirAll(fid, {
        max_cases: 32,
        include_unsafe: true,
      });
      if (token !== this._runToken) return;
      const out = res.out || {};
      if (!res.ok || !out.ok) {
        this._setVerdict("ERROR", "tone-fail", out.error || res.error || "MIR probe failed", res.ms, "", "Concrete Check");
        return;
      }
      const rep = (out.reports && out.reports[0]) || {};
      const firstUb = rep.first_replayable_undefined || rep.first_undefined || null;
      const ubCount = Number(rep.replayable_undefined_count || rep.undefined_count || (firstUb ? 1 : 0));
      let summary;
      if (firstUb || ubCount > 0) {
        const floc = firstUb && firstUb.fault_location;
        const fval = firstUb && firstUb.trace && firstUb.trace.outcome && firstUb.trace.outcome.value;
        const locStr = floc ? ` at MIR block_idx=${floc.block_idx}, stmt_idx=${floc.stmt_idx}` : "";
        const why = fval ? ` (${fval.ub_class || fval.kind}: ${fval.reason || ""})` : "";
        summary = `Undefined behavior caught${locStr}${why} across ${rep.cases_run || 1} probed input(s).`;
      } else {
        summary = `All ${rep.cases_run || 0} concrete probe inputs completed without UB (bounded check — not a universal proof).`;
      }
      this._setVerdict(
        firstUb || ubCount > 0 ? "UB CAUGHT" : "PROBED CLEAN",
        firstUb || ubCount > 0 ? "tone-fail" : "tone-warn",
        summary,
        res.ms,
        `<details class="specimen-details"><summary>Inspect MIR probe report JSON</summary><pre>${escHtml(JSON.stringify(out.reports, null, 2))}</pre></details>`,
        "Concrete Check"
      );
    } catch (e) {
      this._setVerdict("ERROR", "tone-fail", e.message || String(e), null, "", "Concrete Check");
    }
  }

  async runActive() {
    const spec = this._spec;
    if (!spec || spec.engine === "static_preview") return;
    const token = ++this._runToken;
    const rt = getAnnealRuntime();
    const v = (spec.variants && spec.variants[this._activeVariantIdx]) || null;

    try {
      if (spec.engine === "mir_eval") {
        const fid = (v && v.fixture_id) || spec.fixture_id;
        if (v && v.mode === "probe_all") {
          await this._runMirProbe(v);
          return;
        }
        let res;
        if (v && v.control === "slice_split") {
          const query = buildSplitSliceQuery(this._sliceBytes, this._sliceMid);
          res = await rt.evalMirQuery(fid, query, 0);
        } else if (v && v.query) {
          res = await rt.evalMirQuery(fid, v.query, v.body_id ?? 0);
        } else {
          await this._runMirProbe(v);
          return;
        }
        if (token !== this._runToken) return;
        const out = res.out || {};
        if (!res.ok || !out.ok) {
          this._setVerdict("ERROR", "tone-fail", out.error || res.error || "MIR eval error", res.ms, "", "Concrete Check");
          return;
        }
        const trace = out.trace || {};
        const outcome = trace.outcome || {};
        const loc = out.fault_location || null;
        if (outcome.kind === "returned") {
          this._setVerdict(
            "RETURNED",
            "tone-ok",
            `Returned cleanly in ${(trace.events && trace.events.length) || trace.steps || 0} MIR steps (${v && v.control === "slice_split" ? `mid=${this._sliceMid} <= len=${this._sliceBytes.length}` : "in-bounds"} — bounded check, not a universal proof).`,
            res.ms,
            `<details class="specimen-details"><summary>Inspect MIR return value &amp; trace</summary><pre>${escHtml(JSON.stringify(out, null, 2))}</pre></details>`,
            "Concrete Check"
          );
        } else if (
          outcome.kind === "fault" ||
          outcome.kind === "ub" ||
          outcome.kind === "replayable_miri_ub"
        ) {
          const fv = outcome.value || outcome;
          const ubClass = fv.ub_class ? `[${fv.ub_class}] ` : "";
          const reason = fv.reason || fv.detail || JSON.stringify(outcome);
          const locStr = loc ? ` at MIR block_idx=${loc.block_idx}, stmt_idx=${loc.stmt_idx}` : "";
          this._setVerdict(
            "UB CAUGHT",
            "tone-fail",
            `Undefined behavior caught${locStr}: ${ubClass}${reason}`,
            res.ms,
            `<details class="specimen-details"><summary>Inspect faulting MIR location &amp; trace</summary><pre>${escHtml(JSON.stringify(out, null, 2))}</pre></details>`,
            "Concrete Check"
          );
        } else {
          this._setVerdict(
            String(outcome.kind || "DONE").toUpperCase(),
            "tone-warn",
            `MIR outcome: ${JSON.stringify(outcome)}`,
            res.ms,
            `<details class="specimen-details"><summary>Inspect trace JSON</summary><pre>${escHtml(JSON.stringify(out, null, 2))}</pre></details>`,
            "Concrete Check"
          );
        }
        return;
      }

      if (spec.engine === "receipt") {
        const fid = (v && v.fixture_id) || spec.fixture_id;
        const text = await rt.fetchFixtureText(fid);
        const res = await rt.inspectReceipt(text);
        if (token !== this._runToken) return;
        const out = res.out || {};
        if (!res.ok || !out.ok) {
          this._setVerdict("INVALID RECEIPT", "tone-fail", out.error || res.error || "Parse error", res.ms, "", "Receipt Audit");
          return;
        }
        const env = out.envelope || {};
        const rec = env.receipt || env;
        const taint = rec.taint_reasons || [];
        const assumptions = rec.assumptions || [];
        const axioms = rec.axioms || (rec.audit && rec.audit.axioms) || [];
        const theorem = rec.theorem || (rec.audit && rec.audit.theorem) || "unknown";
        const schemaVer = rec.schema_version ?? 3;
        const selectedCount = (rec.selected || []).length;
        const tone = taint.length > 0 ? "tone-warn" : "tone-ok";
        const badge = taint.length > 0 ? "ASSUMED / TAINTED" : "PROVEN · SCOPED";
        const grid = `
          <div class="specimen-quorum-grid">
            <div class="quorum-card"><div class="quorum-card-head"><span>Proven</span><span>${escHtml(rec.status || "verified")}</span></div><div>Theorem: ${escHtml(theorem)} · Axioms: [${escHtml(axioms.join(", "))}]</div></div>
            <div class="quorum-card"><div class="quorum-card-head"><span>Assumed</span><span>${assumptions.length}</span></div><div>${escHtml(assumptions.join("; ") || "None")}</div></div>
            <div class="quorum-card"><div class="quorum-card-head"><span>Taint</span><span>${taint.length}</span></div><div>${escHtml(taint.join(", ") || "Untainted")}</div></div>
          </div>
          <details class="specimen-details"><summary>Inspect Receipt v${escHtml(schemaVer)} JSON</summary><pre>${escHtml(JSON.stringify(env, null, 2))}</pre></details>
        `;
        this._setVerdict(
          badge,
          tone,
          `Receipt v${schemaVer} validated (${selectedCount} selected unit${selectedCount === 1 ? "" : "s"}, ${assumptions.length} assumption(s), ${taint.length} taint flag(s)).`,
          res.ms,
          grid,
          "Receipt Audit"
        );
        return;
      }

      if (spec.engine === "receipt_diff") {
        const baseId = (v && v.base_fixture_id) || spec.base_fixture_id;
        const headId = (v && v.head_fixture_id) || spec.head_fixture_id;
        const [baseText, headText] = await Promise.all([
          rt.fetchFixtureText(baseId),
          rt.fetchFixtureText(headId),
        ]);
        const res = await rt.diffReceipts(baseText, headText);
        if (token !== this._runToken) return;
        const out = res.out || {};
        if (!res.ok || !out.ok) {
          this._setVerdict("DIFF ERROR", "tone-fail", out.error || res.error || "Diff failed", res.ms, "", "Receipt Audit");
          return;
        }
        const diff = out.diff || {};
        const changes = Array.isArray(diff.changes) ? diff.changes : [];
        const tierAChanges = changes.filter((c) => c.tier === "tier_a");
        const hasNewRisk = changes.length > 0;
        const changeCards = changes
          .map(
            (c) => `<div class="quorum-card">
              <div class="quorum-card-head"><span>${escHtml(c.field)}</span><span>${escHtml(String(c.tier || "").toUpperCase())}</span></div>
              <div>${escHtml(c.note || "")}: <code>${escHtml(c.head || c.base || "")}</code></div>
            </div>`
          )
          .join("");
        this._setVerdict(
          hasNewRisk ? "ASSUMED · REVIEW REQUIRED" : "NO BOUNDARY REGRESSION",
          hasNewRisk ? "tone-warn" : "tone-ok",
          hasNewRisk
            ? `Receipt diff surfaced ${changes.length} trust-boundary change(s) (${tierAChanges.length} Tier-A taint/assumption escalation).`
            : "Base and head receipts have identical trust boundaries.",
          res.ms,
          `${changeCards ? `<div class="specimen-quorum-grid">${changeCards}</div>` : ""}<details class="specimen-details"><summary>Inspect trust-boundary diff JSON</summary><pre>${escHtml(JSON.stringify(diff, null, 2))}</pre></details>`,
          "Receipt Audit"
        );
        return;
      }

      if (spec.engine === "kernel_quorum") {
        const fid = (v && v.fixture_id) || spec.fixture_id;
        this._setVerdict("CHECKING...", "tone-neutral", "Replaying proof across independent kernels...", null, "", "Formal Proof");
        const q = await rt.runKernelQuorum(fid);
        if (token !== this._runToken) return;
        const cOut = (q.conron && q.conron.out) || {};
        const nOut = (q.nanoda && q.nanoda.out) || {};
        const sOut = (q.stage1 && q.stage1.out) || null;
        const cOk = Boolean(q.conron && q.conron.ok && cOut.ok);
        const nOk = Boolean(q.nanoda && q.nanoda.ok && nOut.ok && !q.nanoda.trapped);
        const sOk = sOut === null ? true : Boolean(q.stage1 && q.stage1.ok && sOut.ok);
        const allPass = cOk && nOk && sOk;
        const totalMs = (q.conron?.ms || 0) + (q.nanoda?.ms || 0) + (q.stage1?.ms || 0);

        const cards = [
          `<div class="quorum-card">
            <div class="quorum-card-head"><span>con-ron (v2 arena)</span><span>${cOk ? "PASS" : "REJECT"}</span></div>
            <div>${escHtml(cOk ? `Verified ${cOut.records} records (${q.conron.ms} ms)` : cOut.error || q.conron?.error)}</div>
          </div>`,
          `<div class="quorum-card">
            <div class="quorum-card-head"><span>nanoda (v0.4.33)</span><span>${nOk ? "PASS" : q.nanoda?.trapped ? "ABORTED" : "REJECT"}</span></div>
            <div>${escHtml(
              nOk
                ? `Checked ${nOut.decls} decls (${q.nanoda.ms} ms)${nOut.trusts_axioms_by_name_only ? " · name-only axiom check" : ""}`
                : q.nanoda?.error || nOut.error
            )}</div>
          </div>`,
        ];
        if (sOut !== null) {
          cards.push(`<div class="quorum-card">
            <div class="quorum-card-head"><span>Stage-1 Claim Binding</span><span>${sOk ? "PASS" : "REJECT"}</span></div>
            <div>${escHtml(sOk ? `Bound ${sOut.checked} decls; axioms: [${(sOut.axioms || []).join(", ")}]` : `${sOut.code || "mismatch"}: ${sOut.error}`)}</div>
          </div>`);
        }

        let summary;
        let boundary;
        let tone;
        if (allPass) {
          boundary = "QUORUM VERIFIED";
          tone = "tone-ok";
          summary = "All independent checkers accepted this proof artifact with zero unpermitted axioms.";
        } else if (sOut !== null && !sOk) {
          boundary = "CLAIM SWAP CAUGHT";
          tone = "tone-fail";
          summary = `Stage-1 structural anchor audit caught a claim-binding mismatch (${sOut.error || "wrong theorem"}), even though nanoda accepted the proof term.`;
        } else if (sOut !== null && sOk && nOk && !cOk && /no pin variant/i.test(String(cOut.error || ""))) {
          boundary = "STAGE-1 + NANODA VERIFIED";
          tone = "tone-ok";
          summary = "Stage-1 structural claim binding and nanoda (1,805 decls) verified this zerocopy proof (con-ron declined in --no-pins mode on Nat.div/mod).";
        } else if (nOk && !cOk) {
          boundary = "QUORUM DIVERGENCE CAUGHT";
          tone = "tone-fail";
          summary = "nanoda accepted by axiom name alone, while con-ron caught the spoofed axiom shape.";
        } else {
          boundary = "ATTACK REJECTED";
          tone = "tone-fail";
          summary = "Independent kernel replay rejected the tampered proof artifact.";
        }
        this._setVerdict(
          boundary,
          tone,
          summary,
          totalMs,
          `<div class="specimen-quorum-grid">${cards.join("")}</div>`,
          "Formal Proof"
        );
        return;
      }

      if (spec.engine === "lean4") {
        const isLiveRust = this._isBrowserRustMode();
        if (isLiveRust && !this._rustHasAnnealSpec()) {
          await this._runBrowserMirEval();
          return;
        }
        if (isLiveRust && !(await this._ensureRustcLoaded())) return;
        if (!(await this._ensureLeanLoaded())) return;

        const cancelBtn = this.querySelector('[data-act="cancel-lean"]');
        const verifyBtn = this.querySelector('[data-act="verify-lean"]');
        const mirEvalBtn = this.querySelector('[data-act="capture-mir-eval"]');
        if (cancelBtn) cancelBtn.hidden = false;
        if (verifyBtn) verifyBtn.disabled = true;
        if (mirEvalBtn) mirEvalBtn.disabled = true;

        let cap = this._capture;
        if (isLiveRust) {
          const rustSource = this._fullRustSource();
          this._setVerdict("COMPILING...", "tone-neutral", "Compiling Rust to MIR...", null, "", "Formal Proof");
          cap = await rt.resolveCapture(spec, rustSource);
          if (token !== this._runToken) return;
          if (!cap.ok) {
            if (cancelBtn) cancelBtn.hidden = true;
            if (verifyBtn) verifyBtn.disabled = false;
            if (mirEvalBtn) mirEvalBtn.disabled = false;
            this._paintRustcDiagnostics(cap);
            this._setVerdict(
              "RUSTC ERROR",
              "tone-fail",
              this._formatRustcFailureSummary(cap),
              cap.captureMs,
              `<details class="specimen-details" open><summary>Compiler diagnostics</summary><pre class="specimen-spec-diag">${escHtml(cap.stderr || cap.trapMessage || "(no stderr)")}</pre></details>`,
              "Formal Proof"
            );
            return;
          }
          this._capture = cap;
          if (this._activeTab === "generated") {
            await this._fillGeneratedCode(this.querySelector('[data-role="generated-code"]'));
          }
        }

        let lowered = null;
        if (this._hasSpecPipeline()) {
          lowered = await this._lowerCurrentSpec(false);
          if (!lowered || !lowered.ok || lowered.noSpecs) {
            if (cancelBtn) cancelBtn.hidden = true;
            if (verifyBtn) verifyBtn.disabled = false;
            if (mirEvalBtn) mirEvalBtn.disabled = false;
            await this._lowerCurrentSpec(true);
            return;
          }
        }

        this._setVerdict("VERIFYING...", "tone-neutral", "Checking proof and axioms in Lean 4...", null, "", "Formal Proof");

        const body = this._currentProofBody();
        const out = this._hasSpecPipeline()
          ? await rt.runCheck(spec, { capture: this._capture, spec: lowered, proofBody: body })
          : await rt.checkLean({
              filename: spec.lean.filename || "Proof.lean",
              lockedPreamble: spec.lean.locked_preamble || "",
              editableBody: body,
              lockedEpilogue: spec.lean.locked_epilogue || "",
              targetTheorem: spec.lean.target_theorem || "",
              allowedAxioms: spec.lean.allowed_axioms || ["propext", "Classical.choice", "Quot.sound"],
            });

        if (cancelBtn) cancelBtn.hidden = true;
        if (verifyBtn) verifyBtn.disabled = false;
        if (mirEvalBtn) mirEvalBtn.disabled = false;
        if (token !== this._runToken) return;

        if (this._cm6) {
          const diags = (out.diagnostics || [])
            .filter((d) => d.severity === "error" || d.severity === "warning")
            .map((d) => ({
              line: (d.pos && d.pos.line) || 1,
              col: (d.pos && d.pos.column) || 0,
              severity: d.severity,
              message: d.data || "",
            }));
          this._cm6.setLeanDiagnostics(diags);
        }

        const tone =
          out.verdict === "VERIFIED"
            ? "tone-ok"
            : out.verdict === "TAINTED_SORRY"
            ? "tone-warn"
            : "tone-fail";
        if (out.verdict === "VERIFIED") {
          this._saveLeanBuffer(body, true);
          this.dispatchEvent(
            new CustomEvent("anneal-specimen-solved", {
              bubbles: true,
              detail: { id: spec.id, verdict: out.verdict },
            })
          );
        }

        const captureLine = isLiveRust
          ? `Capture: ${cap.cacheHit ? "0 ms (body cache hit)" : `${cap.captureMs} ms (${cap.usedSyncOpfs ? "SyncOPFSFile" : "mem"}, ${cap.wasmMemMiB} MiB Wasm)`} · Spec Lower: ${Number(lowered.ms || 0).toFixed(1)} ms · Lean 4 Kernel: ${Number(out.elapsedMs || 0).toFixed(1)} ms\n`
          : "";
        const depLine =
          Array.isArray(out.depTimings) && out.depTimings.length > 0
            ? `Pipeline: ${out.depTimings
                .map((d) => `${d.moduleName} ${d.cached ? "cached (0 ms)" : `${d.ms} ms`}`)
                .join(" · ")} · Proof ${out.proofMs} ms\n`
            : "";
        const diagLines = (out.diagnostics || [])
          .map((d) => `[${d.severity}] line ${d.pos?.line ?? "?"}: ${d.data}`)
          .join("\n");
        const rawReason = String(out.summaryReason || "");
        const compactSummary =
          rawReason.length > 180
            ? `${rawReason.replace(/\s+/g, " ").slice(0, 176)}...`
            : rawReason.replace(/\s+/g, " ");
        const totalMs = isLiveRust
          ? +(Number(cap.captureMs || 0) + Number(lowered.ms || 0) + Number(out.elapsedMs || 0)).toFixed(1)
          : out.elapsedMs;
        this._setVerdict(
          out.verdict,
          tone,
          compactSummary,
          totalMs,
          `<details class="specimen-details" ${out.ok ? "" : "open"}><summary>Receipt, Axioms &amp; Diagnostics (${out.allAxioms.length} axiom${out.allAxioms.length === 1 ? "" : "s"})</summary><pre>${escHtml(captureLine + depLine + (diagLines || "(no diagnostics)"))}</pre></details>`,
          "Formal Proof"
        );
      }
    } catch (e) {
      if (token !== this._runToken) return;
      const cancelBtn = this.querySelector('[data-act="cancel-lean"]');
      const verifyBtn = this.querySelector('[data-act="verify-lean"]');
      const mirEvalBtn = this.querySelector('[data-act="capture-mir-eval"]');
      if (cancelBtn) cancelBtn.hidden = true;
      if (verifyBtn) verifyBtn.disabled = false;
      if (mirEvalBtn) mirEvalBtn.disabled = false;
      this._setVerdict("ERROR", "tone-fail", e.message || String(e));
    }
  }
}

if (!customElements.get("anneal-specimen")) {
  customElements.define("anneal-specimen", AnnealSpecimen);
}
