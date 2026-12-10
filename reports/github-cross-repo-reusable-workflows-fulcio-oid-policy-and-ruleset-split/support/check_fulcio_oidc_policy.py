#!/usr/bin/env python3
"""
Offline policy verifier demonstrating Fulcio OID extensions ignored by default
`gh attestation verify` CLI flags (.1.15, .1.17, .1.18, .1.19, .1.23) plus
cli/cli signerWorkflowSANPattern anchoring semantics.
"""
import re

SIGNER_WORKFLOW_REF_RE = r"@(refs/.*|[0-9a-fA-F]+)"
SIGNER_WORKFLOW_HAS_REF = re.compile(SIGNER_WORKFLOW_REF_RE + "$")


def signer_workflow_san_pattern(workflow_url: str) -> str:
    pat = "^" + re.escape(workflow_url)
    if SIGNER_WORKFLOW_HAS_REF.search(workflow_url):
        return pat + "$"
    return pat + "(" + SIGNER_WORKFLOW_REF_RE + ")?$"


def cli_default_accepts(cert: dict, repo: str, signer_wf_prefix: str, signer_digest: str) -> bool:
    """Models cli/cli@402901da verifyCertExtensions + signerWorkflowSANPattern."""
    san = cert.get("subjectAlternativeName", "")
    if not re.match(signer_workflow_san_pattern(f"https://github.com/{signer_wf_prefix}"), san):
        return False
    if cert.get("sourceRepositoryUri", "").lower() != f"https://github.com/{repo}".lower():
        return False
    if cert.get("buildSignerDigest", "").lower() != signer_digest.lower():
        return False
    return True


def strict_policy_accepts(
    cert: dict,
    *,
    repo: str,
    repo_id: str,
    owner_id: str,
    signer_wf: str,
    signer_digest: str,
    caller_wf_prefix: str,
    deployment_env: str,
) -> tuple[bool, str]:
    if not cli_default_accepts(cert, repo, signer_wf, signer_digest):
        return False, "cli_baseline_mismatch"
    if cert.get("sourceRepositoryIdentifier") != repo_id:
        return False, "repo_id_mismatch"
    if cert.get("sourceRepositoryOwnerIdentifier") != owner_id:
        return False, "owner_id_mismatch"
    if not cert.get("buildConfigUri", "").startswith(f"https://github.com/{caller_wf_prefix}@"):
        return False, "caller_workflow_mismatch"
    if cert.get("deploymentEnvironment") != deployment_env:
        return False, "deployment_environment_mismatch"
    return True, "ok"


def main():
    trusted_sha = "a" * 40
    # 1. signerWorkflowSANPattern closes suffix/branch-at-ref spoofing
    pat_unpinned = signer_workflow_san_pattern("https://github.com/org/tcb/.github/workflows/release.yml")
    assert re.match(pat_unpinned, f"https://github.com/org/tcb/.github/workflows/release.yml@{trusted_sha}")
    assert not re.match(pat_unpinned, f"https://github.com/org/tcb/.github/workflows/release.yml.attacker.yml@{trusted_sha}")
    pat_pinned = signer_workflow_san_pattern("https://github.com/org/tcb/.github/workflows/release.yml@refs/heads/main")
    assert re.match(pat_pinned, "https://github.com/org/tcb/.github/workflows/release.yml@refs/heads/main")
    assert not re.match(pat_pinned, "https://github.com/org/tcb/.github/workflows/release.yml@refs/heads/main@refs/heads/attacker")

    # 2. Synthetic certificate from an unapproved caller workflow + non-release env + squatted repo_id
    base = {
        "subjectAlternativeName": f"https://github.com/org/tcb/.github/workflows/verify.yml@{trusted_sha}",
        "buildSignerUri": f"https://github.com/org/tcb/.github/workflows/verify.yml@{trusted_sha}",
        "buildSignerDigest": trusted_sha,
        "sourceRepositoryUri": "https://github.com/org/app",
        "sourceRepositoryIdentifier": "9999999",
        "sourceRepositoryOwnerIdentifier": "1342004",
        "buildConfigUri": "https://github.com/org/app/.github/workflows/pr_untrusted.yml@refs/heads/evil",
        "deploymentEnvironment": "staging",
    }
    assert cli_default_accepts(base, "org/app", "org/tcb/.github/workflows/verify.yml", trusted_sha)
    ok, reason = strict_policy_accepts(
        base,
        repo="org/app",
        repo_id="1234567",
        owner_id="1342004",
        signer_wf="org/tcb/.github/workflows/verify.yml",
        signer_digest=trusted_sha,
        caller_wf_prefix="org/app/.github/workflows/release.yml",
        deployment_env="release",
    )
    assert not ok and reason == "repo_id_mismatch"

    bad_caller = dict(base, sourceRepositoryIdentifier="1234567")
    assert cli_default_accepts(bad_caller, "org/app", "org/tcb/.github/workflows/verify.yml", trusted_sha)
    ok, reason = strict_policy_accepts(
        bad_caller,
        repo="org/app",
        repo_id="1234567",
        owner_id="1342004",
        signer_wf="org/tcb/.github/workflows/verify.yml",
        signer_digest=trusted_sha,
        caller_wf_prefix="org/app/.github/workflows/release.yml",
        deployment_env="release",
    )
    assert not ok and reason == "caller_workflow_mismatch"

    bad_env = dict(bad_caller, buildConfigUri="https://github.com/org/app/.github/workflows/release.yml@refs/heads/main")
    ok, reason = strict_policy_accepts(
        bad_env,
        repo="org/app",
        repo_id="1234567",
        owner_id="1342004",
        signer_wf="org/tcb/.github/workflows/verify.yml",
        signer_digest=trusted_sha,
        caller_wf_prefix="org/app/.github/workflows/release.yml",
        deployment_env="release",
    )
    assert not ok and reason == "deployment_environment_mismatch"

    good = dict(bad_env, deploymentEnvironment="release")
    ok, reason = strict_policy_accepts(
        good,
        repo="org/app",
        repo_id="1234567",
        owner_id="1342004",
        signer_wf="org/tcb/.github/workflows/verify.yml",
        signer_digest=trusted_sha,
        caller_wf_prefix="org/app/.github/workflows/release.yml",
        deployment_env="release",
    )
    assert ok and reason == "ok"
    print("OK: Fulcio OID .1.15/.1.17/.1.18/.1.23 policy & SAN anchoring assertions passed")


if __name__ == "__main__":
    main()
