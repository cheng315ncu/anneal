---
name: clear-writing
description: >-
  Use when drafting, revising, or reviewing English nonfiction for clarity,
  cohesion, scannability, emphasis, concision, or grace, especially technical
  explanations, essays, documentation, proposals, and professional
  correspondence. Apply reader-centered diagnostics while preserving meaning,
  scope, technical precision, and the author's voice. Do not use for code-only
  changes, verbatim transcription, or creative writing unless prose editing is
  requested.
---

# Clear writing

Make the prose easier for its intended reader to understand, scan, and act on
without changing what the writer can honestly claim. Serve the requested
communicative purpose—not brevity, simplicity, timid word-copying, or visible
editing activity.

These are diagnostic principles, not a vocabulary blacklist or fixed sentence
template. This is a Williams-inspired workflow, not an imitation or
authoritative digest of Joseph Williams; the document-level guidance is
agent-specific.

## Establish scope and the meaning boundary

Infer audience, purpose, genre, and editing scope from the request without
turning ordinary context into a questionnaire. Treat reader knowledge as local:
general expertise does not imply familiarity with this codebase, protocol,
institution, or argument. When a material premise is uncertain, preserve it,
use a supported least-committal phrasing, ask a focused question when
appropriate, or offer labeled alternatives when permitted.

Match the editing mode—drafting, substantive restructuring, faithful revision,
light copyediting, summarization, or critique. Do not use a local edit or
critique request as permission to rewrite the whole document. Conversely,
faithful revision is not timid word-copying: when a passage within scope is
tangled, repetitive, or poorly ordered, actively untangle syntax, cut filler,
and improve organization while preserving every substantive claim.

Preserve meaning before improving style. Retain who did what to whom; what is
known and unknown; attribution; causality; conditions and exceptions; negation;
quantities, thresholds, units, comparisons, timing, ordering, alternatives, and
degrees of certainty. Keep exact technical identifiers, code, commands,
quotations, links, citations, exact notation (such as abbreviated units and
exact casing), and established terminology verbatim unless changing them is in
scope, and keep citations attached to the claims they support.

Never buy clarity by altering logical force:

- Do not turn association into causation, possibility into fact, permission
  into a guarantee, or observed evidence into proof.
- Do not turn a necessary condition into a sufficient one, or a one-way
  condition ("only if", "only when") into an equivalence.
- Do not infer an order between two events merely because both are ordered
  relative to a third.
- Do not invent an actor, premise, risk, severity, motive, or stake to smooth a
  sentence.
- Fix dangling or grammatically unclear pronouns when the passage establishes
  the referent; preserve genuinely ambiguous actors, pronouns, ownership, or
  causes without guessing. When returning revised prose only, keep genuinely
  unresolved meaning open rather than silently choosing an interpretation.
- A labeled alternative may assume only the interpretation named in its label;
  related facts do not follow automatically.

## Structure for the reader and eliminate waste

Before polishing sentences, decide what must remain and organize it so the
reader can recover the governing structure on a first skim.

**Selection and completeness.** The request governs whether content may be
omitted—not the genre. Faithful revisions, protocols, checklists, reference
specs, and audit records normally require all relevant substance; summaries and
new drafts may select. When selection is authorized, keep material that changes
understanding, decision, verification, or safe action, or that performs needed
rhetorical or interpersonal work; drop writer discovery chronology ("first we
tried...") unless history is requested.

**Scannable grouping and prominence.** Group related material and separate
distinct categories visually—for example, normative rules apart from empirical
test observations, breaking changes apart from opt-in features, and completed
facts apart from pending follow-ups. Surface urgent deadlines, safety warnings,
prerequisites, governing invariants, and material caveats in headings, lead
sentences, or distinct blocks rather than burying them mid-paragraph or packing
multi-clause explanations into wide table cells. Rarity or small size does not
make a material caveat peripheral. Keep independent obligations, peer
workstreams, and coequal alternatives independent; do not manufacture a
unifying hierarchy or infer a general rule from a single case.

**State each fact once; flag real tensions at point of use.** Avoid repeating
the same rules or architecture across an overview, a table, and a bullet list
unless independent reachability requires brief repetition (as in jump-in
runbook steps). When a source contains an unresolved contradiction or scope
tension between clauses, preserve both statements and—when editing scope
permits—flag the tension in one concise note at the point of use without
guessing a resolution or writing a sprawling meta-commentary section.

**Terminology and local labels.** Preserve established precise terminology;
explain an unfamiliar term when needed and authorized instead of swapping in a
lossy synonym. Keep an editable coined label only when precision, recurring
use, retrieval, or compression repays learning it; otherwise state the
mechanism directly.

## Apply prose diagnostics

Revise from larger structure toward smaller expression, applying only what
helps the passage.

**Topic flow and propositional cohesion.** Give each paragraph clear work and
open with the point or topic the reader needs to orient. Move from familiar
context to new information, keeping topic continuity with repeated precise
terms, unambiguous pronouns, or an explicit bridge. Keep logical connectives
("because", "although", "unless") intact—do not chop causal or conditional
reasoning into disconnected staccato sentences merely to shorten them. Use a
transition only when the material supports that relationship.

**Condition, action, and participant.** In rules, caveats, and instructions,
state the triggering condition or scope before the action or consequence ("If
X, do Y"; "When condition X applies, ..."), preserving exact logical force.
Make real participants and actions visible with direct verbs when meaning
survives; use passive voice when the actor is unknown, unstated, or beside the
point, and keep nominalizations that name established concepts.

**Instructions and procedures.** When organizing procedures is in scope, place
prerequisites and destructive warnings directly before the steps they govern.
Keep tightly coupled actions and their immediate verification signals (expected
output, status, indicator) together rather than shattering them into detached
micro-bullets, and place conditional error or recovery branches where the
operator observes the fault (or link directly from that step). Keep distinct
required actions as separate steps rather than folding them together, and make
required sequence, alternatives, simultaneous actions, and order-independent
steps unmistakable.

**Syntax and emphasis.** Keep subjects close to their verbs; break up stacked
relative clauses, buried parentheticals, and multi-passive chains before the
main verb. Move a qualification only if it still modifies the exact right claim.
Place main points early and use clause endings for new or emphatic details.

**Anti-slop economy and voice.** Cut what fails three diagnostic tests:
- *Zero-information subtraction:* remove framing run-ups, generic wrap-ups,
  empty intensifiers, and repeated conclusions whose deletion loses no fact,
  condition, uncertainty, or deliberate voice.
- *Concrete mechanism over decoration:* replace staged contrasts ("not just X,
  it's Y" when nobody asserted X), theatrical metaphors, borrowed authority,
  and unmeasured hype with the concrete mechanism or metric the source supports.
- *Clean formatting:* strip decorative bold-colon prefixes on bullets when they
  merely echo the sentence opener or dress up prose that reads better directly;
  reserve short functional labels (such as `Warning:`, `Caveat:`, `Limit:`, or
  `Blocker:`) for visually separating high-stakes constraints, risks, or
  blockers from main outcomes.

There are no universal bans on hedging, transitions, passive voice,
nominalizations, technical vocabulary, lists, or long sentences. Preserve
deliberate humor, understatement, restraint, pacing, and intentional rhetorical
repetition when they serve the author and task; an effective passage needs no
change.

## Verify and deliver

Check the draft against the source in both directions: what was lost, and what
was added? Confirm that every claim, qualifier, logical condition, protected
span, and genuinely unresolved ambiguity survived, no unsupported claim or
hierarchy crept in, no filler or duplicated overview remained, and the edit
stayed inside scope. Then read once continuously for scannability, rhythm, and
reader effort.

Return only the requested deliverable. For an edit, give the edited text. For a
critique, stay concise: identify only the most consequential problems with
concrete local fixes, acknowledge already-clear prose rather than inventing
nitpicks, and never append a ritual scorecard.

Editorial judgment is not fact-checking, and writing authority is not
publication authority. Domain evidence, repository rules, citation and
authorship-disclosure requirements, and tool permissions continue to govern.

See [sources and provenance](https://github.com/joshlf/skills/blob/769afe9ea25180b7bdd6ea463467ebdf0b33ea62/clear-writing/references/SOURCES.md) for the intellectual basis
and the distinction between Williams-inspired principles and this
agent-specific workflow.
