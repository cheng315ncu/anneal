# GitHub Cross-Repo Reusable Workflows, Fulcio OID Verification Policy, and Org-vs-Repo Ruleset Authority Split

## Summary

1. **GitHub rulesets split administrative immutability from required features across repository and organization scopes:** Repository administrators (or custom roles with `"edit repository rules"`) can edit or delete **repository-level** rulesets even when `bypass_actors` is empty (`current_user_can_bypass: "never"` blocks PR/branch merge bypass only, not ruleset administration). **Organization-level** rulesets block repository-admin edits and deletions (requiring Organization Owners or custom org ruleset managers), **but** GitHub explicitly excludes both **`merge_queue`** and **`deployments`** (`Require deployments to succeed before merging`) from organization-level rulesets, leaving zero-admin-editable merge-queue protection unachievable via org rulesets alone. Furthermore, any collaborator with write permissions can dismiss a blocking `"Request changes"` review unless `Restrict who can dismiss pull request reviews` is enabled.
2. **Cross-repo `workflow_call` decouples caller `github` / `environment` / `crates.io` identity from OIDC `job_workflow_ref`:** When a caller repository invokes `org/trusted-repo/.github/workflows/ci.yml@<sha>`, `github.repository`, `github.token`, runner allocation/billing, workflow caches, and `environment` secrets stay bound to the **caller** repository (secrets in the called repository are not exposed to callers, and `environment` must be set inside the called job rather than the caller job). In GitHub OIDC tokens, `workflow_ref`/`workflow_sha` describe the caller (Fulcio OID `.1.18`/`.1.19` `BuildConfigURI`/`Digest`) while `job_workflow_ref`/`job_workflow_sha` describe the reusable workflow (Fulcio OID `.1.9`/`.1.10` `BuildSignerURI`/`Digest` + SAN). Federated verifiers that check `job_workflow_ref` (such as GCP/Sigstore) verify the reusable workflow, whereas registries checking caller `workflow_ref` filename (such as `crates.io` Trusted Publishing) remain bound to caller repository workflow identity.
3. **`gh attestation verify` validates only a subset of Fulcio certificate OIDs unless callers inspect `--format json`:** Inspection of `cli/cli` (`pkg/cmd/attestation/{verify/policy.go,verification/{extensions.go,policy.go}}`) establishes that `--signer-workflow`, `--signer-digest`, `--repo`, `--owner`, `--source-digest`, `--source-ref`, and `--deny-self-hosted-runners` enforce Fulcio OIDs `.1.9`, `.1.10`, `.1.11`, `.1.12`, `.1.13`, `.1.14`, `.1.16` (comparing URIs/digests via case-insensitive `strings.EqualFold` except case-sensitive `SourceRepositoryRef`, and anchoring `--signer-workflow` against `@(refs/.*|[0-9a-fA-F]+)?$`), while **silently ignoring** `.1.18`/`.1.19` (`BuildConfigURI`/`Digest`), `.1.15`/`.1.17` (`SourceRepositoryIdentifier` / `OwnerIdentifier`), and `.1.23` (`Deployment Environment`). Downstream verifiers must therefore inspect `verificationResult.signature.certificate` (`--format json`) to distinguish caller workflows, approved deployment environments, or numeric repository IDs across renames/offline bundles.

## Applicability

- Applies to GitHub documentation (`github/docs@6c6156e23d1f3cd3a4425a4d1b0575c101895c78`), GitHub CLI `gh` (`cli/cli@402901daf95f1035868ff9b3ca73ed4e5a9c9e5c`, host `v2.103.3`), and Sigstore Fulcio X.509 extension mapping (`sigstore/fulcio@1f2ca20735273e08fa82da1b88029cdc1733d88d`), cross-checked against live public repository ruleset/environment queries (`google/zerocopy`, `google/anneal`) on `2026-12-10`.
- Companion context: complements prior corpus findings on `bypass_actors` API hiding (`GET /rulesets/{id}`), `crates.io` Trusted Publishing (`workflow_ref` filename + `OwnerKind::User`), and `merge_group` candidate execution.

## Findings

### 1. Repository-vs-Organization Ruleset Authority and Feature Split

Basis: normative documentation (`github/docs@6c6156e2`) + live REST observation (`google/zerocopy`, `google/anneal`).

| Protection Property | Repository-Level Ruleset | Organization-Level Ruleset | Security / Governance Consequence |
| --- | --- | --- | --- |
| Who can edit or delete the ruleset | **Repository Admins** (and custom roles with `"edit repository rules"`, `repo-rules-permissions.md`) | **Org Owners** and users with `"Manage organization ref update rules and rulesets"` (`org-rulesets.md:8`) | Setting `bypass_actors: []` (`current_user_can_bypass: "never"` on live `google/zerocopy` rulesets `28148024`, `26220845`) prevents bypassing PR merges but does **not** prevent a repo admin from relaxing or deleting a repo ruleset. |
| `Require merge queue` (`merge_queue`) | Supported (`ghec` / `ghes`) | **Unavailable** (`available-rules-for-rulesets.md:48`) | Org-enforced rulesets cannot lock `merge_queue`; locking merge queues away from repo admins requires either keeping repo admins narrowly bounded or out-of-band org/custom-app verification. |
| `Require deployments to succeed before merging` | Supported | **Unavailable** (`available-rules-for-rulesets.md:74`) | Deployment gates on branch rulesets live at repo scope (unlike `workflows`). |
| `Require workflows to pass before merging` (`workflows`) | **Unavailable** | **Org/Enterprise GHEC only** (`available-rules-for-rulesets.md:293`) | Centrally mandated CI checks on all PRs/merge groups come from org rulesets targeting PR/merge-queue branches (`workflows:311-313`). |
| `Request changes` dismissal guard | Write users can dismiss unless `Restrict who can dismiss` enabled | Same | Blocking `"Request changes"` does not lock against any write collaborator unless review dismissal is explicitly restricted (`available-rules-for-rulesets.md:120,128`). |
| Repo Deployment Environments | `required_reviewers`, `prevent_self_review`, `can_admins_bypass` (`branch_policy`) | Same model scoped per repo | Live `google/anneal/environments` (`release`) illustrates that `prevent_self_review` is explicit (`false` unless set `true`). |

### 2. Cross-Repo `workflow_call` Identity, Context, and Secret Scoping

Basis: documentation (`github/docs@6c6156e2`: `reuse-workflows.md`, `reusing-workflow-configs.md`, `oidc-reusable.md`).

When `caller-org/caller-repo` executes `jobs.verify.uses: trusted-org/tcb-repo/.github/workflows/verify.yml@<40-char-sha>`:
- **Context & execution billing ownership:** `github` context (including `github.repository`, `github.token` / `secrets.GITHUB_TOKEN`), GitHub-hosted runner assignment/billing, self-hosted runner eligibility, and Actions caches belong to `caller-repo` (`reusing-workflow-configs.md:90-120`). Caller workflow-level `env` does **not** propagate to the called workflow.
- **Permission monotonicity & cache clamping:** `GITHUB_TOKEN` permissions can only be equal or downgraded in called workflows (`reusing-workflow-configs.md:91,110`). However, `cache-mode` propagates downstream only if explicitly set on the caller job/workflow; otherwise a called workflow may request `write` cache access (`reuse-workflows.md:318-320`).
- **Environment & secret asymmetry:** Environment gates on reusable workflows must be placed on the job **inside** the reusable workflow (`reuse-workflows.md:75`), while the caller must still pass secrets via `secrets:` or `secrets: inherit` (`reuse-workflows.md:77-82`); secrets stored inside `trusted-org/tcb-repo` are not automatically shared out to caller repositories via `workflow_call`.
- **OIDC claim split (`oidc-reusable.md:40-76`):** The GitHub OIDC token preserves caller identity in `repository`, `workflow`, `ref`, `sha`, `workflow_ref`, and `workflow_sha`, while setting `job_workflow_ref` and `job_workflow_sha` to the called reusable workflow. External consumers such as GCP/Vault can require `job_workflow_ref`, whereas consumers matching only `repository` + `workflow_ref` filename (including `crates.io` Trusted Publishing) evaluate the caller workflow rather than the reusable workflow.

### 3. Exact Fulcio OID Coverage and Ignored Fields in `gh attestation verify`

Basis: normative/source (`sigstore/fulcio@1f2ca207:docs/oid-info.md`, `cli/cli@402901da:pkg/cmd/attestation/{verification/{extensions.go,policy.go},verify/policy.go}`) + execution (`gh attestation verify --help`, `support/check_fulcio_oidc_policy.py`).

Mapping between GitHub OIDC claims, Fulcio OIDs (`1.3.6.1.4.1.57264.1.*`), and `cli/cli` `verifyCertExtensions` / `buildCertificateIdentityOption`:

| Fulcio OID | Extension Name (`oid-info.md`) | GitHub OIDC Source | Enforced by `gh attestation verify` (`cli/cli`)? | Matching Rule / Security Gap |
| --- | --- | --- | --- | --- |
| `.1.8` / SAN | Issuer (V2) & SAN | `iss`, `server_url + job_workflow_ref` | **Yes** (`--cert-oidc-issuer`, `--signer-workflow`, `--signer-repo`, `--san`) | `--signer-workflow` regex uses `^<url>(@(refs/.*|[0-9a-fA-F]+))?$` if unpinned or `^<url>@<ref>$` if pinned, closing `.attacker.yml` / `main@refs/heads/attacker` prefix bypasses (`verify/policy.go:46-52`); `--signer-repo` uses case-insensitive prefix regex `(?i)^https://github.com/<owner>/<repo>/`. |
| `.1.9` | Build Signer URI | `server_url + job_workflow_ref` | Implicit via SAN | Points to **called** reusable workflow under `workflow_call`. |
| `.1.10` | Build Signer Digest | `job_workflow_sha` | **Optional (`--signer-digest`)** | Case-insensitive `strings.EqualFold` (`extensions.go:62-64`). |
| `.1.11` | Runner Environment | `runner_environment` | **Optional (`--deny-self-hosted-runners`)** | Enforces `"github-hosted"` exact value (`policy.go:15,158`). |
| `.1.12` | Source Repository URI | `server_url + repository` | **Required (`--repo`)** | Case-insensitive `strings.EqualFold`; note `--bundle` offline verification cannot detect repo rename/re-registration (`--help`). |
| `.1.13` | Source Repository Owner URI | `server_url + repository_owner` | **Always required (`--repo` or `--owner`)** | Case-insensitive `strings.EqualFold`. |
| `.1.14` | Source Repository Digest | `sha` | **Optional (`--source-digest`)** | Case-insensitive `strings.EqualFold`. |
| `.1.15` / `.1.17` | Source Repo / Owner Numeric ID | `repository_id`, `repository_owner_id` | **Ignored by CLI flags** | Must be checked in `--format json` (`verificationResult.signature.certificate`) to prevent offline `--bundle` name-squatting. |
| `.1.16` | Source Repository Ref | `ref` | **Optional (`--source-ref`)** | Case-sensitive exact comparison (`extensions.go:68-71`). |
| `.1.18` / `.1.19` | Build Config URI / Digest | `server_url + workflow_ref`, `workflow_sha` | **Ignored by CLI flags** | Points to **caller** workflow under cross-repo `workflow_call`; `--signer-workflow` alone ignores which caller invoked the reusable workflow unless inspected in `--format json`. |
| `.1.23` | Deployment Environment | `environment` | **Ignored by CLI flags** | Cannot distinguish approved `release` environment vs unapproved job via CLI flags alone; exposed only in `--format json`. |

Notice an architectural corollary (`cli/cli` `--help` & `verify.go`): even with `--signer-workflow` + `--signer-digest` enforced, **`statement.predicate` remains attacker-controllable** if the reusable workflow parses untrusted caller inputs (`with:`) or unpinned caller workspace files; verifying exact caller workflow (`.1.18`/`.1.19`), deployment environment (`.1.23`), and numeric repository IDs (`.1.15`/`.1.17`) requires post-processing `--format json` output or using standalone `sigstore-go` policy rules.

## Boundaries

- **Enterprise Server (`ghes`) and non-GitHub OIDC providers (`not examined`):** All docs checks targeted GitHub Free (`fpt`) / Enterprise Cloud (`ghec`), and Fulcio mapping targeted GitHub Actions OIDC claims.
- **Enterprise custom ruleset policies / org enterprise-level rules (`not examined` live):** Live API verification could inspect public repository rulesets and environments (`google/zerocopy`, `google/anneal`), not private organization-level ruleset endpoints (which require org-member/owner credentials).
- **Live Sigstore bundle generation (`not run live`):** The offline policy checker in `support/check_fulcio_oidc_policy.py` verifies synthetic `--format json` structures derived directly from `cli/cli` `certificate.Summary` and `sigstore/fulcio` field definitions rather than minting a new live Fulcio certificate via CI.

## Evidence

- `github/docs@6c6156e23d1f3cd3a4425a4d1b0575c101895c78` (`normative`, `documentation`):
  - `content/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/{about-rulesets,available-rules-for-rulesets,creating-rulesets-for-a-repository}.md` (exact `available-rules-for-rulesets.md` blob commit `1e6ab0ef577d59a6aff3adc5b171487d555b2c8f`), `data/reusables/repositories/repo-rules-permissions.md`.
  - `content/organizations/managing-organization-settings/{creating,managing}-rulesets-for-repositories-in-your-organization.md`.
  - `content/actions/how-tos/reuse-automations/reuse-workflows.md`, `content/actions/reference/workflows-and-actions/reusing-workflow-configs.md`, `content/actions/how-tos/security-for-github-actions/using-openid-connect-with-reusable-workflows.md`.
- `cli/cli@402901daf95f1035868ff9b3ca73ed4e5a9c9e5c` (`source`) & `gh 2.103.3` (`execution`):
  - `pkg/cmd/attestation/verification/{extensions.go,policy.go}`, `pkg/cmd/attestation/verify/policy.go`; live `gh attestation verify --help`.
- `sigstore/fulcio@1f2ca20735273e08fa82da1b88029cdc1733d88d` (`normative`): `docs/oid-info.md` lines 60–226.
- Live REST queries (`2026-12-10`, `execution`): `repos/google/zerocopy/rulesets/{28148024,26220845}`, `repos/google/anneal/environments`.
- Companion `support/check_fulcio_oidc_policy.py`.

## Revalidation

```bash
python3 -B reports/github-cross-repo-reusable-workflows-fulcio-oid-policy-and-ruleset-split/support/check_fulcio_oidc_policy.py
gh attestation verify --help | grep -E 'signer-digest|source-digest|environment'
```

Expected: Python script exits `0` demonstrating strict JSON-policy enforcement across Fulcio `.1.15`/`.1.17`/`.1.18`/`.1.23` and `signerWorkflowSANPattern` edge cases; `gh attestation verify --help` lists `--signer-digest` and `--source-digest` and omits `--environment`.
