# crates.io Trusted Publishing, GitHub Deployment Environments, and Release Provenance Gates

## Summary

- **`crates.io` Trusted Publishing (RFC 3691) validates `workflow_ref` filename only — not `job_workflow_ref`, branch/tag ref, or workflow SHA.** In `rust-lang/crates.io`, GitHub OIDC token exchange validates `iss`, `aud`, `exp`/`nbf`/`iat`, one-time `jti` replay protection, `event_name` (rejecting only `pull_request_target` and `workflow_run`), `repository`, immutable `repository_owner_id`, the bare `.yml`/`.yaml` filename extracted from `workflow_ref` (discarding both the repository prefix and `@<ref>`), and an optional case-insensitive `environment` name. Without a configured GitHub Deployment Environment, any branch or same-repository pull request invoking a workflow with that filename can mint a 30-minute publish token (`cio_tp_...`) scoped to every matching crate.
- **Per-crate `trustpub_only` blocks legacy and scoped API-token publishing, but any single individual user owner can still disable it or add another publisher.** `crates.io` exposes `trustpub_only: bool` publicly on `GET /api/v1/crates/{name}` and `trustpub_data` (`provider`, `repository`, `run_id`, `sha`) on versions, while hiding the crate's configured Trusted Publishing rules behind owner-only authentication. GitHub team owners (`Rights::Publish`) can publish (when `trustpub_only = false`) and yank/unyank, whereas individual user owners (`Rights::Full`) retain unilateral authority (no M-of-N owner quorum) to toggle `trustpub_only`, add/remove owners, add up to 5 GitHub Trusted Publishing configs, or delete eligible crates.
- **GitHub Deployment Environments bind human release approval into the OIDC JWT and are publicly auditable, with two subtle gaps.** On public repositories (all GitHub plans), an Environment with `required_reviewers` (up to 6 users/teams; 1 approval suffices; `prevent_self_review` enforces two-person approval; 30-day gate timeout) withholds job execution, environment secrets, and the OIDC `environment` claim until approval passes. Editing the workflow YAML to drop `environment: <name>` drops the JWT claim and fails `crates.io` Trusted Publishing and Sigstore Fulcio policy checks (OID `1.3.6.1.4.1.57264.1.23`). However: (1) GitHub's native approval UI does not render a code diff unless workflow/PR links provide one, and (2) `gh attestation verify` has no built-in `--environment` flag, requiring policy inspection of the Fulcio X.509 certificate extension or JSON output.
- **External public auditability on GitHub splits cleanly between modern public-read APIs and admin-only settings.** Unauthenticated `GET` probes against public repositories return HTTP 200 for `/rulesets`, `/rulesets/{id}`, `/rules/branches/{branch}`, `/pulls/{n}/reviews`, `/environments`, `/environments/{env}/deployment-branch-policies`, `/deployments`, `/actions/runs/{id}/approvals` (exposing approver `user.id`, `user.login`, `state`, and `comment`, though omitting an approval timestamp), `/releases/latest` (`immutable` flag and per-asset `sha256` digests), and `/attestations/{digest}` (`bundle_url` with `initiator: "github"` and/or `"user"`). Conversely, `bypass_actors` is silently omitted from `/rulesets/{id}` for non-writers, and both classic `/branches/{branch}/protection` and `/immutable-releases` return HTTP 401 unauthenticated / HTTP 404 authenticated non-admin.
- **Rust + Lean verifier distribution cannot rely on `crates.io` alone for end-to-end provenance or `rustc_private`/Lean hermetism.** `crates.io` caps compressed `.crate` archives at 10 MiB, performs zero server-side verification of `.cargo_vcs_info.json`, cannot auto-select `rust-toolchain.toml` or `rustc-dev`/`llvm-tools` during `cargo install` (and `rustc_private` binaries dynamically link against a matching nightly `librustc_driver-<hash>.so`), and `cargo install --git` defaults to `GitReference::DefaultBranch` (`main`), bypassing release-only gates. Upstream `rustup` verifies HTTPS + SHA-256 only (GPG removed in 1.26.0), `elan` performs HTTPS-only downloads with zero hash or signature verification (and `leanprover/lean4` v4.36.0 ships neither signatures nor GitHub attestations), and `cargo-binstall` supports only `minisign` (no Sigstore/GitHub attestations). Digest-pinned OCI images (`@sha256:...`) with GitHub/Sigstore attestations or Nix flakes with fixed-output hashes are the only channels that hermetically pin `rustc` + `rustc_private` + Lean 4 + verifier artifacts together.

## Applicability

These findings apply to public GitHub-hosted Rust projects and combined Rust + Lean verification toolchains designing human-gated release and distribution pipelines targeting `crates.io`, GitHub Releases, OCI registries, Nix flakes, or reusable GitHub Actions.

Subject relationships:
- `rust-lang/crates.io` (`cbbc11ac14747909a2ca3a390e192f80190e0f4c`) and `rust-lang/crates-io-auth-action` (`1c0b74064207b121c656e503307dd9efbf11d4b3`) provide the concrete server and CI client implementation of `rust-lang/rfcs` RFC 3691 (`text/3691-trusted-publishing-cratesio.md`).
- `github/docs` (`e43a105eb84144fe80372af4121f633069a54327`, REST OpenAPI schema `fpt-2026-03-10`) provides normative platform documentation and API permission rules, empirically cross-checked on `2026-12-10` against live `https://api.github.com` (`X-GitHub-Api-Version: 2022-11-28`) on public repositories (`rust-lang/rust`, `rust-lang/crates.io`, `rust-lang/rustup`, `cli/cli`, `leanprover/lean4`) both unauthenticated and as an authenticated non-maintainer.
- `sigstore/fulcio` (`1f2ca20735273e08fa82da1b88029cdc1733d88d`) specifies the X.509 OID mapping from GitHub Actions OIDC claims to Fulcio code-signing certificates consumed by `gh attestation verify` and Sigstore verifiers.
- `rust-lang/cargo` (`6aa769575247f8c55684fae33885e457205174a4`), `cargo-bins/cargo-binstall` (`d8bad1897aea8d5fad40a74b8b94a7d9c3cd8b6a`), `rust-lang/rustup` (`94b41dce054ce89dfdea06d639df6a33f0b5c01a`), `leanprover/elan` (`a39a93da45933cf1244b1cda1a300b5804366a15`), `leanprover/lean4` (`v4.36.0`), and `rust-secure-code/cargo-auditable` (`74ae287406c16070a2410bd0b9791cd515ca9e16`) characterize consumer installation, binary auditing, and upstream toolchain authentication behavior.

Behavior specific to private GitHub repositories (where Environment protection rules require GitHub Enterprise, and `allowsPublicRead` does not grant unauthenticated access) or GitHub Enterprise Server (GHES) is out of scope except where explicitly noted from GitHub documentation.

## Findings

### 1. `crates.io` Trusted Publishing (RFC 3691) Mechanics and Hard Constraints

#### 1.1 Supported OIDC Providers and Exact Claims Validated

Basis: source (`rust-lang/crates.io` @ `cbbc11ac14747909a2ca3a390e192f80190e0f4c`) + documentation (`svelte/src/routes/docs/trusted-publishing/+page.svelte`).

`crates.io` supports two OIDC issuers in `src/controllers/trustpub/tokens/exchange/mod.rs` (`POST /api/v1/trusted_publishing/tokens`):
1. **GitHub Actions** (`https://token.actions.githubusercontent.com`) — GA.
2. **GitLab CI/CD** (`https://gitlab.com`) — documented as Public Beta.

For GitHub Actions, `crates/crates_io_trustpub/src/github/claims.rs` (`GitHubClaims`) decodes an `RS256` JWT using GitHub's JWKS with `JWT_LEEWAY = 60s` (`crates/crates_io_trustpub/src/lib.rs`) applied to `exp`, `nbf`, and `iat` (requiring `iss`, `exp`, `aud` where `aud == "crates.io"` as a single string, and `jti`). `handle_github_token_inner` in `src/controllers/trustpub/tokens/exchange/mod.rs` enforces the following exact checks in order:

1. **Replay protection (`jti`):** Inserts `jti` into `trustpub_used_jtis` with `expires_at = exp + JWT_LEEWAY` (`60s`), preventing replay across the entire clock-skew leeway window.
2. **Event trigger blocklist (`event_name`):** Rejects **only** `pull_request_target` and `workflow_run`. Other triggers (`push`, `release`, `workflow_dispatch`, and notably `pull_request` on same-repository branches if `id-token: write` is granted) are not rejected by `crates.io`.
3. **Repository match (`repository` + `repository_owner_id`):** Splits `repository` on `/` and matches `repository_owner` and `repository_name` case-insensitively (`lower(...)`) against `trustpub_configs_github`. Enforces exact equality against the immutable numeric `repository_owner_id` captured from GitHub's API when the config was created (`src/controllers/trustpub/github_configs/create.rs`), preventing account-resurrection attacks. (GitLab configs perform lazy `namespace_id` pinning on first token exchange.)
4. **Workflow filename match (`workflow_ref`, NOT `job_workflow_ref`):** Extracts the filename via `crates/crates_io_trustpub/src/github/workflows.rs`:
   ```rust
   let workflow_ref_re = regex!(r"([^/]+\.(yml|yaml))(@.+)");
   ```
   Two critical consequences follow directly from this source:
   - **`workflow_ref` vs. `job_workflow_ref`:** `crates.io` inspects `workflow_ref` (the top-level/caller workflow ref), **not** `job_workflow_ref` (the reusable workflow ref). Furthermore, `extract_workflow_filename` strips everything before the final `/` and everything from `@` onward.
   - **No branch, tag, or workflow-SHA pinning:** `crates.io` does **not** check `ref`, `workflow_sha`, `job_workflow_sha`, or the `@refs/...` suffix of `workflow_ref`. Any branch, tag, or commit in the repository that contains `.github/workflows/<matching-filename>` can exchange an OIDC token unless constrained on the GitHub side by a configured `environment` with deployment branch/tag policies and required reviewers.
5. **Optional environment match (`environment`):** Case-insensitive equality (`config_env.to_lowercase() != signed_env.to_lowercase()`). If the `crates.io` config specifies `environment = Some("release")`, any JWT lacking `environment` or carrying a different environment is rejected. If the `crates.io` config leaves `environment = None`, any JWT (with or without an environment claim) matches.

GitLab CI/CD (`crates/crates_io_trustpub/src/gitlab/workflows.rs`) differs slightly: it extracts the full relative workflow filepath between `//` and the final `@` from `ci_config_ref_uri` (rather than basename-only), still discarding the `@<ref>` suffix.

#### 1.2 Token Exchange Flow, TTL, Multi-Crate Scoping, and New-Crate Restriction

Basis: source (`rust-lang/crates.io`, `rust-lang/crates-io-auth-action`).

- **Token format & TTL:** `AccessToken::generate()` produces `cio_tp_<31 alphanumeric chars><1-char XOR checksum>` (`crates/crates_io_trustpub/src/access_token.rs`), stored SHA-256 hashed in `trustpub_tokens` with `ACCESS_TOKEN_LIFETIME = 30 minutes` (`src/controllers/trustpub/tokens/exchange/mod.rs`).
- **Multi-crate scoping:** A single OIDC exchange collects **all** `crate_id`s whose `GitHubConfig` matches `(repository_owner, repository_name, repository_owner_id, workflow_filename, environment)` into `trustpub_tokens.crate_ids`. A workspace release workflow therefore receives one 30-minute token authorized for all crates configured with that workflow and environment.
- **Explicit revocation:** `DELETE /api/v1/trusted_publishing/tokens` (`src/controllers/trustpub/tokens/revoke/mod.rs`) immediately deletes the hashed token row. `rust-lang/crates-io-auth-action` (`1c0b74064207b121c656e503307dd9efbf11d4b3`, `action.yml` + `src/post.ts`) automatically runs this `DELETE` in its `post` hook at job teardown.
- **No initial crate creation:** `src/controllers/krate/publish.rs` rejects Trusted Publishing tokens when `existing_crate` is `None` (`403 Forbidden`: `"Trusted Publishing tokens do not support creating new crates. Publish the crate manually, first"`). Initial crate registration requires a regular user API token (`publish-new` scope), after which Trusted Publishing and `trustpub_only` can be enabled and the bootstrap token revoked.
- **Provenance recorded on published versions:** `publish.rs` persists `TrustpubData::GitHub { repository, run_id, sha }` (or `GitLab { project_path, job_id, sha }`) in `versions.trustpub_data` (`crates/crates_io_database/src/models/trustpub/data.rs`), publicly exposed as `trustpub_data` (marked `Status: Unstable`) in `EncodableVersion` (`crates/crates_io_api_types/src/lib.rs`). Note that `trustpub_data` omits `workflow_ref`, `environment`, and `event_name`, requiring an external auditor to cross-reference `repository` + `run_id` via the GitHub API.

#### 1.3 `trustpub_only` Lockout and Individual vs. GitHub-Team Crate Owner Powers

Basis: source (`rust-lang/crates.io` `src/auth.rs`, `src/controllers/krate/{publish,update,owners,delete}.rs`, `src/controllers/trustpub/github_configs/{create,list,delete}.rs`, `src/controllers/version/update.rs`, `src/controllers/helpers/authorization.rs`).

| Capability on `crates.io` | Individual User Owner (`OwnerKind::User`, `Rights::Full`) | GitHub Team Owner (`OwnerKind::Team`, `Rights::Publish`) | Trusted Publishing Token (`cio_tp_...`) | Public / External Auditor |
|---|---|---|---|---|
| Publish new version when `trustpub_only = false` | Yes (cookie / API token) | Yes (API token + active GH team membership) | Yes (if crate in `crate_ids`) | No |
| Publish new version when `trustpub_only = true` | **Blocked** (`AuthRejection::TrustpubRequired` rejects cookie, legacy token, and scoped token) | **Blocked** (`AuthRejection::TrustpubRequired`) | **Yes** | No |
| Publish brand-new crate | Yes (`publish-new`) | N/A (not yet owned) | **No** (`403`) | No |
| Toggle `trustpub_only` (`PATCH /api/v1/crates/{name}`) | **Yes (unilaterally, on or off)**; requires verified email + cookie or scoped token (`trusted-publishing`, legacy tokens rejected); emails all user owners | **No** (`403`, checks `OwnerKind::User` only) | No | Read-only via `GET /api/v1/crates/{name}` (`trustpub_only: bool`) |
| Create / list / delete Trusted Publishing configs (max 5 GitHub configs/crate) | **Yes (unilaterally)**; requires verified email + linked GH account + cookie or scoped `trusted-publishing` token (legacy tokens rejected); emails all user owners on create/delete | **No** (`400`/`403`, checks `OwnerKind::User` only) | No | **No** (`GET /api/v1/trusted_publishing/github_configs` requires `OwnerKind::User` auth) |
| Add / remove crate owners | **Yes (unilaterally)** (`Rights::Full`) | **No** (`403`: team members cannot modify owners) | No | Read-only via `/api/v1/crates/{name}/owners` |
| Yank / unyank version | Yes (`Rights::Publish` or `Full`, even when `trustpub_only = true`) | Yes (`Rights::Publish`, even when `trustpub_only = true`) | No (`authenticate` uses `AuthCheck` without `cio_tp_`) | Read-only via version metadata / index |
| Delete eligible crate (`<72h` old, or single owner + `<1000` dl/mo + no rev-deps) | Yes (cookie-only, `Rights::Full`) | **No** (`403`) | No | No |

Basis: derived from source above.
- **Governance asymmetry:** Enabling `trustpub_only = true` completely eliminates API-token publish paths for all owners, **but does not create an immutable lockout** because any single compromised `OwnerKind::User` account (with a browser session or a `trusted-publishing`-scoped API token) can disable `trustpub_only` or register a second attacker-controlled GitHub repo/workflow (up to 5 configs per crate). `crates.io` has no multi-owner quorum for settings changes; email notifications to other `OwnerKind::User` accounts are detective, not preventive. Minimizing the number of `OwnerKind::User` accounts (or restricting them to hardware-MFA-protected accounts) is therefore critical even with `trustpub_only = true`.

#### 1.4 `crates.io` Hard Limits, Immutability, `cargo yank`, and `.cargo_vcs_info.json`

Basis: source (`rust-lang/crates.io` `src/config/publish_limits.rs`, `crates/crates_io_tarball/src/vcs_info.rs`, `src/controllers/krate/publish.rs`, `src/controllers/version/yank.rs`; `rust-lang/cargo` `src/ops/common_for_install_and_uninstall.rs`).

- **Archive and metadata limits (`PublishLimitsConfig::default`):**
  - Compressed `.crate` upload size: `10 * 1024 * 1024` bytes (**10 MiB**; per-crate DB override `crates.max_upload_size` requires crates.io team intervention).
  - Decompressed unpack size: `512 * 1024 * 1024` bytes (**512 MiB**, or `max(512 MiB, max_upload_size)`).
  - Maximum tarball entries: **30,000** (`DEFAULT_TARBALL_ENTRIES`).
  - Metadata file size (`Cargo.toml` and `.cargo_vcs_info.json`): **1 MiB**; publish JSON request payload: **1 MiB**.
  - Maximum dependencies: **500**; maximum features (and entries per feature): **300** (features overridable per crate).
- **Immutability and `cargo yank`:** Published version tarballs are immutable and cannot be overwritten (`UniqueViolation` on version save). Individual version deletion is not supported; whole-crate deletion is tightly bounded (`<72h` or single owner + `<1000` downloads/month + no reverse dependencies). `cargo yank` sets `versions.yanked = true` in the index without deleting the tarball:
  - **Existing `Cargo.lock` builds** (and transitive dependencies pinned inside a published binary crate's bundled `Cargo.lock`) **continue to resolve and download yanked versions**.
  - **Fresh top-level `cargo install <crate>@<yanked_ver>` (even with `--locked`) is blocked:** `rust-lang/cargo` (`src/ops/common_for_install_and_uninstall.rs:614-684`) filters `source.query_vec(&dep, QueryKind::Exact)` to `IndexSummary::Candidate` only and bails with `"cannot install package ..., it has been yanked"` if only `IndexSummary::Yanked` matches.
- **`.cargo_vcs_info.json` has zero server-side verification:** `crates/crates_io_tarball/src/vcs_info.rs` deserializes **only** `path_in_vcs: String` (ignoring `git.sha1` and `dirty` completely), and `src/controllers/krate/publish.rs:681` uses `pkg_path_in_vcs` solely to resolve relative links during README rendering. `crates.io` never verifies that `.cargo_vcs_info.json` exists, matches the uploaded source files, or matches `trustpub_data.sha`.

---

### 2. GitHub Deployment Environments (`required_reviewers`) as a Human Release Gate

Basis: normative documentation (`github/docs` @ `e43a105eb84144fe80372af4121f633069a54327`, `deployments-and-environments.md`, `manage-environments.md`, `review-deployments.md`, `limits.md`, `openid-connect.md`, `oidc.md`) + source (`sigstore/fulcio` @ `1f2ca20735273e08fa82da1b88029cdc1733d88d`, `docs/oid-info.md`).

- **Plan availability on public repositories:** On public repositories, all Environment protection rules — `required_reviewers`, `prevent_self_review`, `wait_timer`, `deployment_branch_policy`, `can_admins_bypass` (`Allow administrators to bypass configured protection rules`), custom deployment protection rules, and environment secrets/variables — are available on **GitHub Free, Pro, Team, and Enterprise** plans. (On private repositories, required reviewers, wait timers, admin-bypass toggle, and custom rules require GitHub Enterprise.)
- **Reviewer and timeout constraints:**
  - **Required reviewers:** Up to **6 users or teams** (with at least read access to the repository). **Only 1 approval** from that set is required to unblock the job (no native 2-of-N approval quorum; multi-approver release gates require either `prevent_self_review` for 2-person initiator+approver separation, or a custom deployment protection rule GitHub App).
  - **`prevent_self_review`:** Blocks the user who initiated the workflow run from approving the deployment even if listed in `required_reviewers`, enforcing two-person ("four-eyes") release authorization.
  - **`can_admins_bypass`:** Defaults to `true` (repository admins can click *Start all waiting jobs* to bypass protection rules). Must be explicitly set to `false` (`Allow administrators to bypass configured protection rules` unchecked) to prevent single-admin bypass of the pending job (note: a repository admin still has Settings write access to edit the environment configuration itself prior to triggering a run).
  - **`deployment_branch_policy`:** Supports *No restriction*, *Protected branches only* (note: if no branch protection rules exist, all branches can deploy; tags and fork branches matching a protected branch name are excluded), or *Selected branches and tags* (separate branch and tag `File.fnmatch` patterns matched against `GITHUB_REF`, where `*` does not cross `/`).
  - **Timeouts (`limits.md`):** Pending environment gate approval times out and cancels after **30 days** (hard limit, non-increasable); total workflow run duration including wait/approval time is capped at **35 days**. Optional `wait_timer` delays execution by `1` to `43,200` minutes (30 days).
- **Cryptographic OIDC binding (`environment` claim):**
  - GitHub evaluates all environment protection rules **before** dispatching the job to a runner and before exposing environment secrets or minting an OIDC token containing `"environment": "<name>"` (and `"sub": "repo:<owner>/<repo>:environment:<name>"` or immutable-ID subject format for repos created after July 15, 2026).
  - Consequently, if an attacker or unreviewed PR modifies `.github/workflows/release.yml` to remove `environment: release` (or rename it to an unprotected environment), the job runs without the `"environment": "release"` OIDC claim, and both:
    1. **`crates.io` Trusted Publishing** (when configured with `environment: Some("release")`), and
    2. **Sigstore Fulcio policy checks** checking X.509 extension OID `1.3.6.1.4.1.57264.1.23` (`Deployment Environment`, DER UTF8String populated from GitHub's `environment` claim)
    reject the token/certificate.
  - **CLI tooling gap (`gh attestation verify`):** Live inspection of `gh attestation verify --help` confirms flags for `--signer-workflow`, `--signer-repo`, `--signer-digest`, `--source-ref`, `--source-digest`, `--deny-self-hosted-runners`, and `--cert-identity`, but **no `--environment` flag**. Enforcing the Deployment Environment claim on Sigstore/GitHub attestations requires evaluating the verified certificate's OID `1.3.6.1.4.1.57264.1.23` (via `--format json` post-processing or a Fulcio-aware policy engine).
- **Human reviewer UI visibility gap:** In GitHub's Environment approval flow (`review-deployments.md`), the reviewer navigates to the workflow run summary and clicks *Review deployments* -> selects environments -> optionally enters a comment -> clicks *Approve and deploy*. The approval modal shows the environment name(s), workflow run context (branch/tag, commit SHA, actor), and run link — **not a native source diff** of changes since the previous release. Unless an upstream step in the workflow (or a linked release PR/tag comparison URL in the workflow summary) renders the exact diff and artifact digests before the approval gate, the reviewer is approving an opaque commit SHA.

---

### 3. Public External Auditability of GitHub Governance, Approval, and Release APIs

Basis: normative OpenAPI specification (`github/docs` @ `e43a105eb84144fe80372af4121f633069a54327`, `src/rest/data/fpt-2026-03-10/*.json`) + live execution (`support/probe_github_public_auditability.py` unauthenticated and `gh api` authenticated non-maintainer on `2026-12-10`).

| REST API Endpoint (`https://api.github.com`) | Spec `allowsPublicRead` | Unauthenticated Status (Live) | Authenticated Non-Maintainer Status (Live) | External Auditor Visibility & Critical Caveats |
|---|---|---|---|---|
| `GET /repos/{owner}/{repo}/rulesets` | `true` | **200** | **200** | Lists active rulesets (`id`, `name`, `target`, `enforcement`, `source_type`). |
| `GET /repos/{owner}/{repo}/rulesets/{ruleset_id}` | `true` | **200** | **200** | Exposes `conditions` and `rules`, **but silently omits `bypass_actors`** (`has_bypass_actors: false`) unless the caller has write access to the ruleset (`descriptionHTML`: *"To prevent leaking sensitive information, the `bypass_actors` property is only returned if the user making the API request has write access to the ruleset"*). `current_user_can_bypass` is `null` (unauth) or `"never"` (non-maintainer). |
| `GET /repos/{owner}/{repo}/rules/branches/{branch}` | `true` | **200** | **200** | Returns effective active rules (repo + org) for `branch`. Omits `bypass_actors` and rulesets in `evaluate`/`disabled` mode. |
| `GET /repos/{owner}/{repo}/branches/{branch}` | `true` | **200** | **200** | Exposes `"protected": true/false` boolean only. |
| `GET /repos/{owner}/{repo}/branches/{branch}/protection` | **absent (`false`)** | **401** (`Requires authentication`) | **404** (`Not Found`) | Requires `"Administration": read`. Completely unreadable by external auditors even when `protected: true`; authenticated `404` is indistinguishable from "no classic branch protection configured". |
| `GET /repos/{owner}/{repo}/pulls/{pull_number}/reviews` | `true` | **200** | **200** | Publicly exposes review `id`, `state` (`APPROVED`, `COMMENTED`, etc.), 40-hex `commit_id`, `submitted_at`, mutable `user.login`, and immutable numeric `user.id` + `user.type` (`User`/`Bot`). |
| `GET /repos/{owner}/{repo}/environments` | `true` | **200** | **200** | Publicly exposes every environment's `name`, `can_admins_bypass`, `deployment_branch_policy`, and `protection_rules` — including `prevent_self_review` and full `reviewers` entries (immutable `id`, `slug`/`login`, `type`: `Team`/`User`). |
| `GET /repos/{owner}/{repo}/environments/{env}/deployment-branch-policies` | `true` | **200** | **200** | Publicly exposes exact allowed branch/tag patterns (`name`, `type: "branch" \| "tag"`). |
| `GET /repos/{owner}/{repo}/deployments` | `true` | **200** | **200** | Publicly exposes deployment history (`environment`, `sha`, `ref`, `creator.id`/`login`, `created_at`). |
| `GET /repos/{owner}/{repo}/actions/runs/{run_id}/approvals` | `true` | **200** | **200** | **Yes — anonymous auditors can see who approved a Deployment Environment.** Exposes `state` (`"approved"`/`"rejected"`), immutable numeric `user.id`, `user.login`, `user.type`, `comment`, and `environments` (`id`, `name`, `can_admins_bypass`). **Caveat:** the approval object has **no `created_at` / approval timestamp** field (`has_created_at: false`). |
| `GET /repos/{owner}/{repo}/actions/runs/{run_id}/pending_deployments` | `true` | **200** | **200** | Publicly exposes currently waiting environment gates on a run. |
| `GET /repos/{owner}/{repo}/releases/latest` (and `/releases`) | `true` | **200** | **200** | Publicly exposes per-release `"immutable": true/false` and per-asset `"digest": "sha256:..."`. |
| `GET /repos/{owner}/{repo}/immutable-releases` | **absent (`false`)** | **401** (`Requires authentication`) | **404** (`Not Found`) | Requires `"Administration": read`. External auditors cannot query the repo-wide *future* policy setting, only `"immutable": true` on already-published releases. |
| `GET /repos/{owner}/{repo}/attestations/{subject_digest}` | `true` | **200** (or **404** if none) | **200** (or **404** if none) | Publicly readable for public repos despite prose mentioning *"authenticated user"* in `descriptionHTML`. Returns Sigstore bundle pointers (`bundle: null`, short-lived signed `bundle_url` on Azure Blob Storage) and `initiator` (`"github"` for Immutable Release attestations, `"user"` for workflow attestations). |

#### GitHub Immutable Releases Mechanics

Basis: documentation (`github/docs` `immutable-releases.md`, `verify-release-integrity.md`, `prevent-release-changes.md`) + live execution (`gh release verify -R cli/cli v2.107.0 --format json`).

- **Guarantees:** When enabled at repository or organization level (applies to future releases only), publishing a release permanently locks (1) the Git tag to its commit SHA (cannot be moved or deleted while the release exists; even if the release or entire repository is deleted and recreated, the tag name cannot be reused — preventing repository resurrection attacks) and (2) all uploaded release assets (no additions, edits, or deletions). Title, release notes, pre-release, and `latest` flags remain editable. Recommended workflow: create draft release -> upload all assets -> publish draft.
- **Automatic Release Attestation vs. Build Provenance:** Publishing an immutable release automatically emits an `initiator: "github"` Sigstore attestation (`predicateType: "https://in-toto.io/attestation/release/v0.2"`, certificate issuer `CN=Fulcio Intermediate l1,O=GitHub\, Inc.`, SAN `https://dotcom.releases.github.com`) binding tag, commit SHA, and asset digests, verified via `gh release verify <tag>` and `gh release verify-asset <tag> <file>` (auto-generated source tarballs/zips are excluded). Crucially, this proves **post-publish tag/asset immutability by GitHub**, *not* CI build provenance — verifying that a specific CI workflow and Deployment Environment built the binary still requires a separate `initiator: "user"` SLSA provenance attestation (`https://slsa.dev/provenance/v1`).

---

### 4. Distribution-Channel and Upstream-Toolchain Provenance Matrix for Rust + Lean Verifiers

#### 4.1 Distribution-Channel Comparison

Basis: source (`rust-lang/crates.io`, `rust-lang/cargo`, `cargo-bins/cargo-binstall`) + documentation (`github/docs`) + derived architectural comparison.

| Distribution Channel | Cryptographic Artifact Authentication | Hermetic `rustc_private` (`librustc_driver`) + Lean 4 Packaging | Size & Operational Limits | Primary Bypass / Failure Modes |
|---|---|---|---|---|
| **`crates.io` source crate** (`cargo install [--locked]`) | HTTPS + sparse-index SHA-256 `cksum` only (no publisher-to-consumer signature; Trusted Publishing secures CI -> registry upload only). | **Poor.** `cargo install` ignores crate-internal `rust-toolchain.toml` and local `.cargo/config.toml`; consumer must pre-install matching nightly + `rustc-dev` + `llvm-tools` and invoke `cargo +nightly-YYYY-MM-DD install`. Resulting binary dynamically links against nightly sysroot `librustc_driver-<hash>.so` (breaks if sysroot moves/updates or lacks `rpath`/`LD_LIBRARY_PATH`). Cannot bundle Lean 4 toolchain or large `.olean` artifacts. | **10 MiB** compressed `.crate` cap (512 MiB unpack, 30k entries). | (1) Single `OwnerKind::User` can disable `trustpub_only` or add rogue workflow config. (2) `.cargo_vcs_info.json` is unverified. (3) Top-level `cargo install <crate>@<yanked>` fails after yank, though existing `Cargo.lock` survives. (4) Separate unauthenticated `elan` fetch for Lean 4. |
| **Prebuilt GitHub Releases + `gh attestation verify` + Immutable Releases** | **Strong (with dual verification):** `gh release verify-asset` (`release/v0.2`, tag+asset immutability) + `gh attestation verify` (`slsa/v1`, `--signer-workflow`, `--source-ref`, `--deny-self-hosted-runners`) + Fulcio OID `1.3.6.1.4.1.57264.1.23` check for Deployment Environment. | **Moderate to Good** if release archive bundles `librustc_driver-<hash>.so`/sysroot + Lean 4 checker/oleans with relative `$ORIGIN` `rpath` (multi-hundred MiB archive); **Poor** if shipping only the verifier binary expecting local nightly sysroot. | 2 GiB per GitHub Release asset; cross-platform build matrix required (`linux-x86_64`, `linux-aarch64`, `darwin-arm64`, etc.). | (1) `gh attestation verify` lacks `--environment` flag; omitting OID `.1.23` check weakens Environment binding. (2) If consumed via `cargo-binstall`, **zero** Sigstore/GitHub attestation verification occurs — `cargo-binstall` (`d8bad189...`) supports **only `minisign`** (`[package.metadata.binstall.signing]`) and silently falls back to TLS-only `SignatureVerifier::Noop` if omitted; ephemeral minisign keys anchor trust in `crates.io` `Cargo.toml` and fail/skip under `--git`. |
| **Digest-pinned OCI container** (`ghcr.io/org/img@sha256:...`) | **Strong:** Immutable OCI manifest/index digest (`@sha256:...`) verifiable via `gh attestation verify oci://...` (`--bundle-from-oci` or GitHub API) or `cosign verify` (with Fulcio OID `.1.23` policy). | **Best-in-class.** Hermetically bundles exact `rustc` nightly + `rustc-dev` (`librustc_driver-<hash>.so`) + Lean 4 binary + compiled `.olean` theory libraries + verifier binary + OS libs in one content-addressed rootfs. | Hundreds of MiB to multi-GiB image layers; requires OCI runtime (Docker/Podman/containerd). | (1) Pulling by mutable tag (`:v1.0` / `:latest`) defeats digest pinning. (2) Image build itself still trusts upstream Rust/Lean downloads unless pinned by SHA-256 during image build. (3) Local filesystem/UID ergonomics vs. native CLI. |
| **Nix flake** (`flake.lock` NAR hashes) | **Strong:** `flake.lock` pins exact Git revisions and NAR SHA-256 hashes; fixed-output derivations pin exact SHA-256/SRI hashes for upstream `rustc`/`rustc-dev` and `leanprover/lean4` tarballs. | **Strong.** Native binaries with immutable `/nix/store/<hash>-...` `RPATH` directly to pinned `librustc_driver-<hash>.so` and Lean 4 store paths; no container daemon required. | Linux & macOS only (no native Windows); requires Nix with flakes enabled; binary cache (Hydra/Cachix) requires trusting cache signing keys if not building locally. | (1) Overriding inputs (`--override-input`) or trusting an unvetted binary cache key undermines provenance. (2) Maintenance cost for nightly `rustc_private` + Lake/Lean derivations. |
| **SHA-pinned reusable GitHub Action / workflow** (`uses: org/repo/...@<40-hex>`) | **Strong for CI entrypoints:** 40-hex commit SHA prevents mutable tag rewrites (further hardened when paired with GitHub Immutable Releases for action tags). Can internally invoke digest-pinned OCI image or verified release binary. | Inherits hermetism of the inner artifact (OCI image or verified release bundle) it invokes. | **CI-only** (not a local developer install channel). | (1) Transitive `uses:` inside the action/workflow remain vulnerable if pinned by mutable tags (`@v4`) instead of 40-hex SHAs. (2) Reusable workflows bind OIDC `job_workflow_ref` (not `workflow_ref`). |

#### 4.2 Upstream Toolchain Authentication Reality, `cargo-auditable`, and `cargo install --git`

- **`rustup` (`rust-lang/rustup` @ `94b41dce054ce89dfdea06d639df6a33f0b5c01a`):**
  Basis: source (`CHANGELOG.md`, `Cargo.toml`, `src/dist/download.rs`).
  - `rustup` **removed experimental GPG signature verification** and `rustup show keys` in **v1.26.0** (`CHANGELOG.md`, PR #3277) because validation was warning-only, non-enforcing, and suffered recurring key/time bugs.
  - Current `rustup` has **no PGP, Sigstore, or TUF signature verification** (`Cargo.toml` contains only `rustls` / `reqwest` + `sha2`). It authenticates `channel-rust-*.toml` and component tarballs exclusively via **HTTPS TLS** to `static.rust-lang.org` plus **same-origin SHA-256** (`channel-rust-*.toml.sha256` and per-component hashes inside the TOML manifest). Compromise of the distribution CDN/origin defeats `rustup` unless the consumer independently pins expected SHA-256 hashes (e.g., in an OCI Dockerfile or Nix fixed-output derivation).
- **`leanprover/lean4` + `elan` (`leanprover/elan` @ `a39a93da45933cf1244b1cda1a300b5804366a15`; `leanprover/lean4` @ `v4.36.0`):**
  Basis: source (`elan` `Cargo.toml`, `src/elan-dist/src/download.rs`, `src/elan-dist/src/dist.rs`) + live execution (`probe_github_public_auditability.py`).
  - `elan` performs **HTTPS-only** downloads (`utils::download_file_with_headers`) with **zero SHA-256 checksum verification and zero cryptographic signature verification** (`Cargo.toml` includes no hash or signature crates).
  - Live inspection of `leanprover/lean4` `v4.36.0` (published `2026-11-16`) shows `"immutable": false`, 10 `.tar.zst`/`.zip` archives, **zero** `.asc`/`.sig`/`.sha256`/`.sigstore` assets, and **HTTP 404** on `GET /repos/leanprover/lean4/attestations/<asset-digest>`. GitHub Releases API returns a GitHub-computed `digest` (`sha256:...`), which authenticates storage transit integrity only if independently pinned by downstream build recipes.
- **`cargo-auditable` (`rust-secure-code/cargo-auditable` @ `74ae287406c16070a2410bd0b9791cd515ca9e16`):**
  Basis: source (`README.md`, `cargo-auditable.schema.json`).
  - Embeds Zlib-compressed `VersionInfo` JSON into a read-only linker section `.dep-v0` (zero runtime overhead; **<4 KiB** even for 400+ crate graphs, ~0.01%–0.1% of binary size).
  - **Determinism:** Explicitly engineered for reproducible builds — contains no timestamps, strips all URLs and filesystem paths, and sorts packages deterministically.
  - **Accuracy & `rustc_private` limits:** Formats `0`/`1`/`2` derive from `cargo metadata` (stable Rust) and can over-approximate workspace dependencies; Format `8` uses nightly Cargo's native SBOM precursor (`CARGO_BUILD_SBOM=true cargo +nightly auditable build -Z sbom`) for exact resolved dependencies. However, `.dep-v0` records only Cargo-managed crate names/versions/sources (`CratesIo`, `Git`, `Local`, `Registry`) — it does **not** record exact Git commit SHAs, crate checksums, Lean dependencies, or `rustc_private` sysroot crates (though `rustc >= 1.73` embeds the compiler version string separately), and aggressive post-build `strip`/`objcopy` passes can remove `.dep-v0`.
- **`cargo install --git` default-branch bypass (`rust-lang/cargo` @ `6aa769575247f8c55684fae33885e457205174a4`):**
  Basis: source (`src/bin/cargo/commands/install.rs:186-197`, `doc/man/cargo-install.md`).
  - Running `cargo install --git <url> [crate]` without `--branch`, `--tag`, or `--rev` resolves to `GitReference::DefaultBranch` (typically `main`). Any consumer following a `--git` install instruction directly pulls un-released default-branch commits, **completely bypassing** release-time-only human gates (such as a GitHub Deployment Environment gating `crates.io` Trusted Publishing or GitHub Release creation). Even `--tag` is mutable unless locked by GitHub Immutable Releases or a tag-protection ruleset; only `--rev <40-hex-sha>` pins an immutable commit.
  - Current Cargo honors a package's bundled `Cargo.lock` by default during `cargo install` (`--locked` preserves compatibility with older Cargo releases and emits a warning if no lockfile is bundled).

## Boundaries

- **GitHub Enterprise / private repositories (`known not to apply` / `not examined`):** Live API probes and `allowsPublicRead` observations apply to **public** repositories on `github.com` (`fpt`). On private repositories, `allowsPublicRead` does not grant anonymous access, and Environment protection rules (`required_reviewers`, `wait_timer`, admin-bypass toggle, custom rules) require GitHub Enterprise; private-repo and GHES behaviors were `not examined` empirically.
- **`bypass_actors` enumeration on public repositories (`unsupported` for external auditors):** GitHub intentionally strips `bypass_actors` from `GET /repos/{owner}/{repo}/rulesets/{ruleset_id}` for callers without write access to the ruleset. An external non-maintainer auditor therefore **cannot** prove from the GitHub REST API alone that a public repository's branch or tag ruleset has zero bypass actors (e.g., an automated app or admin role able to force-push or merge without review).
- **Classic branch protection and repository-wide immutable-release policy (`unsupported` for external auditors):** Both `GET /repos/{owner}/{repo}/branches/{branch}/protection` and `GET /repos/{owner}/{repo}/immutable-releases` require `"Administration": read` and fail with HTTP 401 (unauthenticated) / HTTP 404 (authenticated non-admin). External auditors can observe `"immutable": true` on *already published* releases, but cannot verify via API that future releases are locked.
- **`crates.io` Trusted Publishing rule visibility (`unsupported` for external auditors):** While `trustpub_only: bool` and per-version `trustpub_data` (`repository`, `run_id`, `sha`) are publicly exposed, `GET /api/v1/trusted_publishing/github_configs` requires `OwnerKind::User` authentication. An external auditor **cannot** directly query whether a crate's `crates.io` Trusted Publishing configuration enforces an `environment` name or whether multiple (up to 5) configs exist; the auditor can only inspect the GitHub Actions run referenced by `trustpub_data.run_id` and check its `/approvals` and workflow YAML at `trustpub_data.sha`.
- **Approval timestamp on `/actions/runs/{id}/approvals` (`unsupported`):** Live inspection of `cli/cli` run `48656664694` showed no `created_at` / timestamp field on individual approval objects returned by `GET /repos/{owner}/{repo}/actions/runs/{run_id}/approvals`. Whether approval timestamps are exposed via the GraphQL API or timeline events was `not examined`.
- **GitHub Environment approval UI exact DOM (`not examined` interactively):** UI visibility findings rely on official `github/docs` (`review-deployments.md`) rather than interactive browser DOM inspection of a live pending approval modal.
- **Unauthenticated rate limits (`known not to apply` to high-volume polling):** Anonymous GitHub API requests are IP rate-limited (60 requests/hour); high-volume auditing requires an authenticated non-maintainer token (5,000 requests/hour) which yields identical visibility on public-read endpoints (except `404` vs `401` on admin-only endpoints and `"never"` vs `null` on `current_user_can_bypass`).
- **TUF/Sigstore roadmaps for `rustup` and `elan` (`unknown`):** Future timelines for cryptographic signature verification in `rustup` or `elan` are `unknown`; findings reflect only the exact inspected commits on `2026-12-10`.

## Evidence

All primary sources and live probes were acquired on `2026-12-10`:

1. **`rust-lang/crates.io` @ `cbbc11ac14747909a2ca3a390e192f80190e0f4c`:**
   - `crates/crates_io_trustpub/src/lib.rs` (`JWT_LEEWAY = 60s`).
   - `crates/crates_io_trustpub/src/github/claims.rs` (`GitHubClaims`: `aud`, `iat`, `exp`, `jti`, `repository_owner_id`, `repository`, `workflow_ref`, `environment`, `event_name`, `run_id`, `sha`).
   - `crates/crates_io_trustpub/src/github/workflows.rs` (`extract_workflow_filename`: `regex!(r"([^/]+\.(yml|yaml))(@.+)")`).
   - `crates/crates_io_trustpub/src/gitlab/{claims.rs,workflows.rs}` (`GitLabClaims`, `extract_workflow_filepath`).
   - `crates/crates_io_trustpub/src/access_token.rs` (`cio_tp_` prefix, 31-char alphanumeric + 1-char XOR checksum, SHA-256 DB storage).
   - `src/controllers/trustpub/tokens/exchange/mod.rs` (`ACCESS_TOKEN_LIFETIME = 30m`, `insert_jti`, `pull_request_target`/`workflow_run` rejection, case-insensitive repo & environment matching, multi-crate `crate_ids` aggregation).
   - `src/controllers/trustpub/tokens/revoke/mod.rs` (`DELETE /api/v1/trusted_publishing/tokens`).
   - `src/controllers/trustpub/github_configs/{create.rs,list.rs,delete.rs}` (`MAX_CONFIGS_PER_CRATE = 5`, `OwnerKind::User` + verified email + `EndpointScope::TrustedPublishing` + `.reject_legacy_tokens()`).
   - `src/controllers/krate/publish.rs` (lines 207–258: `trustpub_only` enforcement via `AuthCheck::require_trustpub` and rejection of new-crate creation for `cio_tp_` tokens; line 681: `pkg_path_in_vcs` used only for README rendering).
   - `src/controllers/krate/update.rs` (`PATCH /api/v1/crates/{name}` `trustpub_only`, `OwnerKind::User` only, audit log + owner emails).
   - `src/controllers/krate/{owners.rs,delete.rs}`, `src/controllers/version/{yank.rs,update.rs}`, `src/controllers/helpers/authorization.rs` (`Rights::{None, Publish, Full}` matrix).
   - `src/config/publish_limits.rs` (`10 MiB` upload, `512 MiB` unpack, `30_000` entries, `1 MiB` metadata file, `500` deps, `300` features).
   - `crates/crates_io_tarball/src/vcs_info.rs` (`CargoVcsInfo` parses `path_in_vcs` only).
   - `crates/crates_io_database/src/models/trustpub/data.rs` & `crates/crates_io_api_types/src/lib.rs` (public `EncodableCrate.trustpub_only` and `EncodableVersion.trustpub_data`).
   - `svelte/src/routes/docs/trusted-publishing/+page.svelte` (official docs; GitLab marked Public Beta).
2. **`rust-lang/crates-io-auth-action` @ `1c0b74064207b121c656e503307dd9efbf11d4b3`:** `action.yml`, `src/post.ts` (automatic `DELETE` token revocation in `post` step).
3. **`rust-lang/rfcs`:** `text/3691-trusted-publishing-cratesio.md` (blob `469e9f7675abe4f6ac1b69885b189988ea82b5f6`).
4. **`github/docs` @ `e43a105eb84144fe80372af4121f633069a54327`:**
   - `content/actions/reference/workflows-and-actions/deployments-and-environments.md` (6 reviewer cap, `prevent_self_review`, `wait_timer` 1–43,200 min, `deployment_branch_policy`, `can_admins_bypass`, public-repo plan availability).
   - `content/actions/reference/limits.md` (30-day gate approval timeout, 35-day total workflow run cap).
   - `content/actions/how-tos/deploy/configure-and-manage-deployments/{manage-environments.md,review-deployments.md}`.
   - `content/actions/concepts/security/openid-connect.md`, `content/actions/reference/security/oidc.md`, `data/reusables/actions/workflow-ref-description.md`.
   - `content/code-security/concepts/supply-chain-security/immutable-releases.md`, `content/code-security/how-tos/secure-your-supply-chain/secure-your-dependencies/verify-release-integrity.md`, `content/code-security/how-tos/secure-your-supply-chain/establish-provenance-and-integrity/prevent-release-changes.md`.
   - `src/rest/data/fpt-2026-03-10/{branches,deployments,repos,actions,pulls,releases}.json` (`progAccess.allowsPublicRead`, required fine-grained permissions, `descriptionHTML`).
5. **`sigstore/fulcio` @ `1f2ca20735273e08fa82da1b88029cdc1733d88d`:** `docs/oid-info.md` (OID `1.3.6.1.4.1.57264.1.9`–`.1.24`, specifically `.1.23` `Deployment Environment` mapped from GitHub `environment`, `.1.9`/`.1.10` `job_workflow_ref`/`sha`, `.1.18`/`.1.19` `workflow_ref`/`sha`).
6. **Live GitHub REST API & CLI execution (`2026-12-10`):**
   - Preserved runnable script `support/probe_github_public_auditability.py` executed unauthenticated at `2026-12-10T22:49:54Z` (16 endpoints across `rust-lang/rust`, `rust-lang/crates.io`, `rust-lang/rustup`, `cli/cli`, `leanprover/lean4`), cross-checked against authenticated non-maintainer `gh api` calls.
   - `gh release verify -R cli/cli v2.107.0 --format json` verified `predicateType: "https://in-toto.io/attestation/release/v0.2"`, issuer `CN=Fulcio Intermediate l1,O=GitHub\, Inc.`, SAN `https://dotcom.releases.github.com`.
   - `gh attestation verify --help` confirmed available CLI policy flags and absence of `--environment`.
7. **Consumer & upstream toolchain sources:**
   - `rust-lang/cargo` @ `6aa769575247f8c55684fae33885e457205174a4`: `src/ops/common_for_install_and_uninstall.rs:614-684`, `src/bin/cargo/commands/install.rs:186-197`, `doc/man/cargo-install.md` (blob `81cdb435e17c0cc7071c7b92cef6338e9f05ae46`).
   - `cargo-bins/cargo-binstall` @ `d8bad1897aea8d5fad40a74b8b94a7d9c3cd8b6a`: `SIGNING.md`, `crates/binstalk-fetchers/src/signing.rs`.
   - `rust-lang/rustup` @ `94b41dce054ce89dfdea06d639df6a33f0b5c01a`: `CHANGELOG.md` (v1.26.0 GPG removal), `Cargo.toml`, `src/dist/download.rs`.
   - `leanprover/elan` @ `a39a93da45933cf1244b1cda1a300b5804366a15`: `Cargo.toml`, `src/elan-dist/src/download.rs`, `src/elan-dist/src/dist.rs`.
   - `leanprover/lean4` release `v4.36.0` (published `2026-11-16`): 10 `.tar.zst`/`.zip` assets, `"immutable": false`, 0 signature assets, HTTP 404 on `/attestations/{digest}`.
   - `rust-secure-code/cargo-auditable` @ `74ae287406c16070a2410bd0b9791cd515ca9e16`: `README.md`, `cargo-auditable.schema.json`.

## Revalidation

1. **GitHub public API auditability & upstream Lean 4 release checks (~3 s):** Run the preserved zero-dependency script against live `api.github.com` (unauthenticated by default; pass `--token-env GITHUB_TOKEN` to compare authenticated non-maintainer behavior):
   ```console
   python3 support/probe_github_public_auditability.py
   ```
   Check whether `branch_protection_classic` or `immutable_releases_repo_setting` changes from `401`/`404` to `200`, whether `ruleset_detail` begins exposing `has_bypass_actors: True`, whether `workflow_run_approvals` adds `has_created_at: True`, or whether `release_latest_lean4` gains `"immutable": True`, signature assets, or a `200` attestation response.
2. **`crates.io` Trusted Publishing claim/owner rules:** Diff `rust-lang/crates.io` from `cbbc11ac14747909a2ca3a390e192f80190e0f4c` to `HEAD` on:
   - `crates/crates_io_trustpub/src/github/{claims.rs,workflows.rs}` (check if `job_workflow_ref`, `ref`, or `workflow_sha` validation was added);
   - `src/controllers/trustpub/tokens/exchange/mod.rs` (check `ACCESS_TOKEN_LIFETIME`, supported issuers, event blocklist);
   - `src/controllers/krate/{publish.rs,update.rs}` and `src/controllers/trustpub/github_configs/list.rs` (check whether new-crate creation, multi-owner quorum, or public listing of Trusted Publishing configs was added);
   - `crates/crates_io_tarball/src/vcs_info.rs` and `src/config/publish_limits.rs`.
3. **CLI & toolchain provenance drift:**
   - Run `gh attestation verify --help` to check whether a native `--environment` flag has been added.
   - Check `cargo-bins/cargo-binstall` `crates/binstalk-fetchers/src/signing.rs` for new `SigningAlgorithm` variants (Sigstore/GitHub attestations).
   - Check `rust-lang/rustup` `Cargo.toml` / `src/dist/download.rs` and `leanprover/elan` `src/elan-dist/src/download.rs` for TUF/Sigstore/SHA-256 verification additions.
