# GitHub Rulesets External Auditability, Git Subtree Stability, and `.crate` Correspondence

## Summary

1. **External non-admin auditors cannot audit GitHub ruleset bypass lists, edit histories, or rule-evaluation logs:** Both `fpt-2026-03-10` and `ghec-2026-03-10` REST schemas mark only `GET /rulesets`, `GET /rulesets/{id}`, and `GET /rules/branches/{branch}` as `allowsPublicRead: true`, and `GET /rulesets/{id}` explicitly omits `bypass_actors` unless the caller has write access to the ruleset. `GET /rulesets/{id}/history` (requires `Administration: write`) and `GET /rulesets/rule-suites` (requires `Administration: read` or `Rulesets: read`) return `HTTP 404` to non-admin public callers (`rust-lang/rust`, `astral-sh/uv`). A repository administrator can therefore temporarily relax a rule or rely on a hidden bypass actor without any externally auditable ruleset-history or rule-suite record.
2. **GitHub rulesets cannot target custom Git refs, cannot block pre-PR branch pushes on public repos via `push` rulesets, and weaken human cryptographic attribution across squash merges:** Ruleset `target` is restricted to `["branch", "tag", "push"]` (`refs/notes/*`, `refs/gittuf/*`, or custom attestation refs cannot be protected by rulesets), while `push` rulesets apply only to private or internal repositories. Tag rulesets (`target: "tag"`) do enforce immutability (`deletion`, `update`, `non_fast_forward`) and `required_deployments` (verified live on `astral-sh/uv`). Under squash merges (verified live on `google/anneal` pull request `1002`), the approving review's `commit_id` names the PR head commit whereas the commit landed on `main` is signed only by GitHub's `web-flow` GPG key; meanwhile `required_signatures` permits `"Partially verified"` commits in vigilant mode and records persistent push-time verification that survives later key revocation.
3. **Git subtree digests (`rev-parse <rev>:<subdir>` and multi-path `ls-tree`) remain invariant across squash merges, rebases, and `git merge-tree --write-tree`, whereas `.crate` archives break byte-determinism across unrelated commits and dereference escaping symlinks:** On `cargo 1.100.0` and `1.102.0-nightly`, `cargo package` preserves workspace-inherited manifests intact in `Cargo.toml.orig`, emits identical tarballs across clone paths and mtimes of the same commit, **changes** the `.crate` SHA-256 on unrelated non-crate commits solely because `.cargo_vcs_info.json` embeds the repo-wide commit SHA, and silently **dereferences** escaping file and directory `120000` symlinks into regular tar files (`type='file'`) while succeeding (`rc=0`).
4. **Offline `.crate`-to-Git-tree correspondence closes symlink and `.cargo_vcs_info.json` gaps without trusting `HEAD`:** An offline checker (`support/probe_git_crate_correspondence.py`) comparing `.crate` entries directly against `git ls-tree -r -z <rev> -- <subpath>` (rejecting `120000` symlinks, tar links/symlinks, missing `Cargo.toml.orig`, `Cargo.toml.orig` mismatches, extra/missing files, and blob mismatches while disregarding `.cargo_vcs_info.json`'s commit SHA) succeeds across unrelated non-crate commits and detects symlink escapes and single-blob tampering.

## Applicability

- **GitHub REST API & Ruleset rules:** Applies to `GitHub Free` (`fpt-2026-03-10`) and `GitHub Enterprise Cloud` (`ghec-2026-03-10`) documentation and live REST behavior observed on `2026-12-10` for public organization repositories (`google/anneal`, `rust-lang/rust`, `astral-sh/uv`). Where feature gating differs between `fpt` and `ghec` (organization rulesets, metadata restrictions, `merge_queue`, and `workflows` rules are gated to `ghec`/`ghes` in `github/docs`), differences are noted explicitly below.
- **Git & Cargo behavior:** Observed on Linux `x86_64` with `git 2.56.1` and `cargo 1.100.0` / `1.102.0-nightly`. Windows NTFS symlink/junction behavior and macOS APFS case-folding differences are outside this environment.
- **Relationship among subjects:** The report relates GitHub repository governance auditability, Git tree-hash stability across merge workflows, and `cargo package` archive verification as sequential stages of source-to-artifact provenance.

## Findings

### 1. GitHub Rulesets External Auditability & Plan/Target Limits

Basis: normative (`github/docs` OpenAPI JSON) + documentation (`github/docs` Markdown & YAML feature gates) + execution (live `gh api` calls).

| Capability / API Surface | `fpt` vs `ghec` Availability (`github/docs`) | Non-Admin Public Caller Behavior (Live `gh api`) | Security / Audit Implication |
| :--- | :--- | :--- | :--- |
| `GET /repos/{owner}/{repo}/rulesets` & `/rules/branches/{branch}` | Both `fpt` & `ghec` (`allowsPublicRead: true`) | `HTTP 200 OK` on `google/anneal`, `rust-lang/rust`, `astral-sh/uv`; returns active rule bodies | External auditor can inspect the **instantaneous** branch/tag rule set only. |
| `GET /repos/{owner}/{repo}/rulesets/{ruleset_id}` (`bypass_actors`) | Both `fpt` & `ghec` (`allowsPublicRead: true`) | `HTTP 200 OK`, **omits `bypass_actors`** when caller lacks write access (`rust-lang/rust`, `astral-sh/uv`); included only with write access (`google/anneal`) | External third-party auditors cannot verify *who* can bypass branch/tag protections. |
| `GET /repos/{owner}/{repo}/rulesets/{id}/history` & `/history/{version_id}` | Both specs require `"Administration": write` (no `allowsPublicRead`) | **`HTTP 404`** on `rust-lang/rust/rulesets/15300143/history`; `HTTP 200` for admin on `google/anneal/rulesets/28448234/history` | Temporary rule relaxation or deletion leaves no API-visible audit trail to outsiders. |
| `GET /repos/{owner}/{repo}/rulesets/rule-suites` & `/{suite_id}` | Both specs require `"Administration": read` or `"Rulesets": read` | **`HTTP 404`** on `rust-lang/rust` and `astral-sh/uv`; `HTTP 200` for admin on `google/anneal` | External auditors cannot query which commits triggered bypasses or failed evaluations. |
| Ruleset `target` enum & custom Git refs | Strictly `["branch", "tag", "push"]` in both `fpt` and `ghec` | Not expressible for `refs/notes/*`, `refs/gittuf/*`, or custom `refs/*` namespaces | Custom attestation or policy refs require out-of-band verification (such as cryptographic chains), not ruleset enforcement. |
| `push` rulesets (`file_path_restriction`, `file_extension_restriction`, `max_file_size`, `max_file_path_length`) | Team (`fpt`) & `ghec` for **private or internal** repos and their fork networks only | Documented unsupported on public repositories (`creating-rulesets-for-a-repository.md:88`) | Cannot block pushing restricted paths to unprotected topic branches or forks of a public repo. |
| Tag rulesets (`target: "tag"`) | Both `fpt` & `ghec` | Live on `astral-sh/uv`: `14390475` (`deletion`, `update`, `non_fast_forward`) & `14390571` (`non_fast_forward`, `required_deployments: ["release"]`) | Immutable release tags can require deployment environment gates (`environments`) natively. |
| Org-level rulesets, `merge_queue`, `workflows`, commit metadata regex rules | `ghec: "*"` (and `ghes`), **absent** from `fpt` (`repo-rules-{enterprise,merge-queue,required-workflows}.yml`) | Live on `google/anneal` (`merge_queue` + `required_linear_history` on `GHEC` org `google`) | Architectures relying on native `merge_queue` or ruleset `workflows` must account for `ghec` org gating rather than `fpt` free tier. |

### 2. Review `commit_id` Divergence and Commit Signature Semantics Under Squash Merge

Basis: documentation + execution.

- **Squash-merge review/commit separation:** On live `google/anneal` pull request `1002` (`https://github.com/google/anneal/pull/1002`), the approving review records `"state": "APPROVED"` against PR head commit `0178c9046e13a517587520de6e19f19763aad42b`, whereas the landed squash commit on `main` (`f63dd962dcc1297e6cb68469443e1fe09df8414b`) has `committer: GitHub <noreply@github.com>` signed with GitHub's `web-flow` GPG key (`verification.verified: true`). Verifying reviewer sign-off solely from local `git verify-commit` on `main` validates GitHub's platform key rather than any human reviewer signature; recovering which commit a human approved requires querying pull-request metadata or storing detached content/tree attestations.
- **Vigilant-mode `"Partially verified"` and persistent signature records:** `available-rules-for-rulesets.md:97` documents that when a user enables vigilant mode, GitHub's `required_signatures` rule accepts commits whose verification badge is `"Partially verified"`. `about-commit-signature-verification.md:48-68` documents that signature verification records are persisted once on push across the repository network and remain `"Verified"` even if the signing key is subsequently revoked or expired.

### 3. Git Subtree Hash Invariance Across Rebase, Squash Merge, and `git merge-tree`

Basis: execution (`git 2.56.1`, `support/probe_git_crate_correspondence.py`).

Across a 5-commit lifecycle in a synthetic monorepo containing `crates/tcb_a`, `specs/core`, and an unrelated `crates/other` crate:
- Initial `base` commit (`39e966...`) -> unrelated PR landing on `main` (`ca9a5d...`, modifying `crates/other` only) left the canonical multi-path digest `H_tcb` (sorted `git ls-tree -r -z <rev> -- crates/tcb_a specs/core`) identical (`1a6ccefde76acf09...`).
- After `feature_tcb` updated `crates/tcb_a` (`9bf320...`, `H_tcb = f94e78b4fbd5f622...`), computing `git merge-tree --write-tree <main2> <feature_tcb>`, landing via `git merge --squash` (`8f106d...`), and adding another unrelated `main` commit (`b729ad...`) yielded **5 distinct commit SHAs** while both `git rev-parse <rev>:crates/tcb_a` and multi-path `H_tcb` stayed byte-identical (`f94e78b4fbd5f622...`).
- **Workspace coupling boundary:** If a monorepo shares root `Cargo.toml` or `Cargo.lock` across both TCB and non-TCB crates and includes root `Cargo.toml`/`Cargo.lock` inside `H_tcb`, non-TCB dependency edits invalidate `H_tcb`; excluding non-TCB lockfile entries requires either a disjoint workspace or dependency-subset normalization.

### 4. `cargo package` Git Correspondence Hazards and Symlink Dereferencing

Basis: execution (`cargo 1.100.0` and `cargo 1.102.0-nightly`, `support/probe_git_crate_correspondence.py`).

| Test Scenario (`cargo package --no-verify --offline`) | Observed Cargo Behavior (`1.100.0` / `1.102.0-nightly`) | Git Tree State (`git ls-tree`) | Consequence for Provenance |
| :--- | :--- | :--- | :--- |
| Clean workspace crate (`tcb_lib`) packaged across two clone paths with perturbed mtimes (same commit `a5dac931...`) | `rc=0`; identical `.crate` SHA-256 (`7ac9b9b273cab256...`), normalized tar headers (`mtime=1153704088`, `uid/gid=0`, empty `uname/gname`), original manifest preserved in `Cargo.toml.orig` | Regular blobs + `HEAD:crates/tcb_lib = a6afc7658c01ffdb...` | Reproducible across clone location/mtime **within one commit**. |
| Unrelated commit modifying `crates/other` (`a5dac931...` -> `15fd4873...`) | `rc=0`; `.cargo_vcs_info.json` `"git.sha1"` updates -> `.crate` SHA-256 changes (`4d179bcefde18a23...`) | `HEAD:crates/tcb_lib` **unchanged** (`a6afc7658c01ffdb...`) | `.crate` archive hash cannot be compared directly across rebases or non-TCB commits unless `.cargo_vcs_info.json` is excluded/ignored. |
| Workspace-inherited `[package]` keys (`version.workspace = true`, `edition.workspace = true`, `license.workspace = true`) | `rc=0`; `Cargo.toml` is regenerated with resolved fields while `Cargo.toml.orig` matches Git `Cargo.toml` byte-for-byte | Git holds unexpanded `Cargo.toml` with `.workspace = true` | Comparing `.crate`'s rewritten `Cargo.toml` against Git fails; verifiers must check `Cargo.toml.orig` == Git `Cargo.toml` **and** validate that rewritten `Cargo.toml` resolves equivalently to the signed workspace manifest. |
| Escaping file symlink (`src/esc.rs -> ../../../outside/ext.rs`) committed to Git | `rc=0` on **both** `cargo 1.100.0` and `1.102.0-nightly`; tar member `src/esc.rs` stored as **`type='file'`** (`31` bytes of external file content) | Mode `120000` blob (`24` bytes link target path) | Signing Git subtree `H_tcb` without forbidding mode `120000` allows `cargo package` to inject arbitrary out-of-tree host files into the published `.crate`. |
| Escaping directory symlink (`src/subdir -> ../../../outside_dir`) committed to Git | `rc=0` (`1.100.0`); recursively packs external files as regular tar `file` entries (`src/subdir/sub.rs`) | Mode `120000` symlink blob | Same out-of-tree injection vector via directory symlinks. |
| Dangling symlink (`src/dangling.rs -> no_such_file.rs`) | `rc=101` (`No such file or directory (os error 2)`) | Mode `120000` blob | Only broken symlinks fail natively; resolvable escaping symlinks pass silently. |

An offline verifier implementing strict Git-subtree <-> `.crate` checks (`support/probe_git_crate_correspondence.py`) accepted both same-commit and cross-unrelated-commit `.crate` builds (`{'ok': True}`) and rejected escaping symlinks (`git_tree_contains_symlink:src/esc.rs`) and `1`-line blob tampering (`content_mismatch:src/lib.rs`).

## Boundaries

- **Normalized `Cargo.toml` vs `[workspace.dependencies]` rewrite verification (`not examined`):** The prototype verifier in `support/probe_git_crate_correspondence.py` verifies `Cargo.toml.orig` byte-for-byte against Git `Cargo.toml` and verifies all source blobs, but does not independently re-implement Cargo's full `Cargo.toml` normalization algorithm (expanding `workspace.dependencies`, `build = false`, `autolib/autobins/... = false`, README paths). Closing that gap requires parsing and normalizing `Cargo.toml.orig` against the Git workspace manifest before matching fields against `.crate/Cargo.toml`.
- **Signed `cargo` / crates.io Trusted Publishing OIDC claim granularity (`unknown` beyond docs):** While `crates.io` Trusted Publishing binds releases to a GitHub workflow and environment, this probe did not execute a live `crates.io` publish against a modified `.cargo_vcs_info.json` tarball.
- **Enterprise Server (`ghes`) and non-Linux hosts (`not examined`):** All GitHub schema checks covered `fpt-2026-03-10` and `ghec-2026-03-10`, and all local builds ran on Linux `x86_64`.

## Evidence

- `github/docs@e43a105e0a0072909887439042595461280982f0` (`documentation`, `normative`):
  - `src/rest/data/fpt-2026-03-10/repos.json` & `src/rest/data/ghec-2026-03-10/repos.json` (`rules` & `rule-suites` `progAccess`, 25 rule schemas, `target` enum `["branch", "tag", "push"]`).
  - `content/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/{about-rulesets,available-rules-for-rulesets,creating-rulesets-for-a-repository}.md`.
  - `data/features/repo-rules{,-enterprise,-merge-queue,-required-reviewer,-required-workflows}.yml` and `data/reusables/repositories/{required-signed-commits,push-rulesets-overview,repo-rules-reusable}.md`.
  - `content/authentication/managing-commit-signature-verification/about-commit-signature-verification.md`.
- Live GitHub REST API snapshots collected `2026-12-10` (`execution`):
  - `repos/google/anneal/rulesets/28448234`, `.../history`, `repos/google/anneal/rules/branches/main`, `repos/google/anneal/rulesets/rule-suites`, `repos/google/anneal/pulls/1002/reviews`, `repos/google/anneal/commits/f63dd962dcc1297e6cb68469443e1fe09df8414b`.
  - `repos/rust-lang/rust/rulesets/15300143` (omits `bypass_actors`), `.../history` (`404`), `repos/rust-lang/rust/rulesets/rule-suites` (`404`).
  - `repos/astral-sh/uv/rulesets/14390475`, `14390571` (`target: "tag"` with `required_deployments`), `repos/astral-sh/uv/rulesets/rule-suites` (`404`).
- Local execution harness (`execution`): `support/probe_git_crate_correspondence.py`, verified against `git 2.56.1`, `cargo 1.100.0` (`+1.100.0`), and `cargo 1.102.0-nightly` (`+nightly`). Cross-references companion corpus findings in `reports/cargo-subcommand-hijacking-config-traversal-and-delete-everything-else-builds/` (`Cargo.lock` inclusion in Cargo >= 1.84) and `reports/github-merge-group-workflow-origin-check-spoofing-and-review-deception/` (`merge_group` behavior).

## Revalidation

1. **Revalidate GitHub Ruleset auditability on any public repository without write access:**
   ```bash
   gh api repos/rust-lang/rust/rulesets/15300143 | python3 -m json.tool
   gh api repos/rust-lang/rust/rulesets/15300143/history || true
   gh api repos/rust-lang/rust/rulesets/rule-suites || true
   ```
   Expected: first command exits `0` without `bypass_actors`; second and third fail with HTTP `404`.
2. **Revalidate Git subtree stability, `cargo package` symlink dereferencing, `.cargo_vcs_info.json` drift, and offline `.crate` matching:**
   ```bash
   python3 -B support/probe_git_crate_correspondence.py
   ```
   Expected: exits `0`, demonstrating `merge-tree`/squash subtree digest equality, escaping symlink packing with `type='file'`, cross-commit `.crate` SHA-256 divergence, and pass/fail checks from the offline verifier.
