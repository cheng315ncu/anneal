#!/usr/bin/env python3
"""Read-only probe of GitHub REST API public auditability for governance and release gates.

Issues read-only GET requests against public GitHub repositories to classify which
governance, approval, deployment, attestation, and immutable-release endpoints are
readable by an external non-maintainer auditor (unauthenticated by default, or
optionally using a bearer token from an environment variable).

Usage:
    python3 support/probe_github_public_auditability.py
    python3 support/probe_github_public_auditability.py --json
    python3 support/probe_github_public_auditability.py --token-env GITHUB_TOKEN
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any

API_BASE = "https://api.github.com"
API_VERSION = "2022-11-28"
USER_AGENT = "reference-corpus-github-auditability-probe/1.0"


def http_get_json(path: str, token: str | None = None, timeout: int = 20) -> dict[str, Any]:
    url = f"{API_BASE}{path}"
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": API_VERSION,
        "User-Agent": USER_AGENT,
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                body = json.loads(raw)
            except json.JSONDecodeError:
                body = raw[:300]
            return {
                "path": path,
                "status": resp.status,
                "rate_limit_remaining": resp.headers.get("X-RateLimit-Remaining"),
                "body": body,
            }
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(raw)
        except json.JSONDecodeError:
            body = raw[:300]
        return {
            "path": path,
            "status": err.code,
            "rate_limit_remaining": err.headers.get("X-RateLimit-Remaining"),
            "body": body,
        }


def summarize_probe(name: str, res: dict[str, Any], detail_fn: Any) -> dict[str, Any]:
    out = {
        "probe": name,
        "path": res["path"],
        "status": res["status"],
        "rate_limit_remaining": res["rate_limit_remaining"],
    }
    if res["status"] == 200:
        out["detail"] = detail_fn(res["body"])
    elif isinstance(res["body"], dict):
        out["error_message"] = res["body"].get("message")
    else:
        out["error_message"] = str(res["body"])[:200]
    return out


def run_probes(token: str | None) -> dict[str, Any]:
    results: list[dict[str, Any]] = []

    # 1. Repository rulesets list & single ruleset detail (checks bypass_actors visibility)
    rs_list = http_get_json("/repos/rust-lang/crates.io/rulesets", token)
    results.append(
        summarize_probe(
            "rulesets_list",
            rs_list,
            lambda b: {
                "count": len(b) if isinstance(b, list) else None,
                "first_id": b[0].get("id") if isinstance(b, list) and b else None,
            },
        )
    )
    if rs_list["status"] == 200 and isinstance(rs_list["body"], list) and rs_list["body"]:
        rs_id = rs_list["body"][0]["id"]
        rs_detail = http_get_json(f"/repos/rust-lang/crates.io/rulesets/{rs_id}", token)
        results.append(
            summarize_probe(
                "ruleset_detail",
                rs_detail,
                lambda b: {
                    "has_rules": isinstance(b.get("rules"), list),
                    "has_bypass_actors": "bypass_actors" in b,
                    "current_user_can_bypass": b.get("current_user_can_bypass"),
                },
            )
        )

    # 2. Effective branch rules
    br_rules = http_get_json("/repos/rust-lang/rust/rules/branches/main", token)
    results.append(
        summarize_probe(
            "branch_rules",
            br_rules,
            lambda b: {
                "rule_count": len(b) if isinstance(b, list) else None,
                "rule_types": sorted({r.get("type") for r in b if isinstance(r, dict)})
                if isinstance(b, list)
                else None,
            },
        )
    )

    # 3. Classic branch protection (expected 404/403 for non-admins even when protected=true)
    br_meta = http_get_json("/repos/rust-lang/crates.io/branches/main", token)
    results.append(
        summarize_probe(
            "branch_metadata",
            br_meta,
            lambda b: {"protected": b.get("protected")},
        )
    )
    br_prot = http_get_json("/repos/rust-lang/crates.io/branches/main/protection", token)
    results.append(
        summarize_probe(
            "branch_protection_classic",
            br_prot,
            lambda b: {"keys": sorted(b.keys()) if isinstance(b, dict) else None},
        )
    )

    # 4. PR reviews (checks immutable user.id vs mutable user.login, state, commit_id)
    pr_reviews = http_get_json("/repos/cli/cli/pulls/15310/reviews", token)
    results.append(
        summarize_probe(
            "pull_request_reviews",
            pr_reviews,
            lambda b: {
                "review_count": len(b) if isinstance(b, list) else None,
                "sample": (
                    {
                        "state": b[0].get("state"),
                        "commit_id_len": len(b[0].get("commit_id") or ""),
                        "has_numeric_user_id": isinstance(
                            (b[0].get("user") or {}).get("id"), int
                        ),
                        "has_submitted_at": bool(b[0].get("submitted_at")),
                    }
                    if isinstance(b, list) and b
                    else None
                ),
            },
        )
    )

    # 5. Environments & deployment branch policies
    envs = http_get_json("/repos/cli/cli/environments", token)
    results.append(
        summarize_probe(
            "environments_list",
            envs,
            lambda b: {
                "total_count": b.get("total_count"),
                "environments_with_required_reviewers": [
                    e.get("name")
                    for e in b.get("environments", [])
                    if any(
                        r.get("type") == "required_reviewers"
                        for r in e.get("protection_rules", [])
                    )
                ],
                "exposes_can_admins_bypass": any(
                    "can_admins_bypass" in e for e in b.get("environments", [])
                ),
            },
        )
    )
    branch_pols = http_get_json(
        "/repos/rust-lang/rustup/environments/github-pages/deployment-branch-policies",
        token,
    )
    results.append(
        summarize_probe(
            "environment_deployment_branch_policies",
            branch_pols,
            lambda b: {
                "total_count": b.get("total_count"),
                "policies": [
                    {"name": p.get("name"), "type": p.get("type")}
                    for p in b.get("branch_policies", [])
                ],
            },
        )
    )

    # 6. Deployments & workflow run approval history
    deploys = http_get_json("/repos/rust-lang/crates.io/deployments?per_page=1", token)
    results.append(
        summarize_probe(
            "deployments_list",
            deploys,
            lambda b: {
                "count": len(b) if isinstance(b, list) else None,
                "sample_environment": b[0].get("environment")
                if isinstance(b, list) and b
                else None,
            },
        )
    )
    approvals = http_get_json(
        "/repos/cli/cli/actions/runs/48656664694/approvals", token
    )
    results.append(
        summarize_probe(
            "workflow_run_approvals",
            approvals,
            lambda b: {
                "approval_count": len(b) if isinstance(b, list) else None,
                "sample": (
                    {
                        "state": b[0].get("state"),
                        "has_numeric_user_id": isinstance(
                            (b[0].get("user") or {}).get("id"), int
                        ),
                        "has_created_at": "created_at" in b[0],
                        "environment_names": [
                            e.get("name") for e in b[0].get("environments", [])
                        ],
                    }
                    if isinstance(b, list) and b
                    else None
                ),
            },
        )
    )
    pending = http_get_json(
        "/repos/cli/cli/actions/runs/48656664694/pending_deployments", token
    )
    results.append(
        summarize_probe(
            "workflow_run_pending_deployments",
            pending,
            lambda b: {"count": len(b) if isinstance(b, list) else None},
        )
    )

    # 7. Releases (immutable flag + asset digest), immutable-releases repo setting, and attestations
    cli_rel = http_get_json("/repos/cli/cli/releases/latest", token)
    results.append(
        summarize_probe(
            "release_latest_cli",
            cli_rel,
            lambda b: {
                "tag_name": b.get("tag_name"),
                "immutable": b.get("immutable"),
                "first_asset_has_digest": bool(
                    b.get("assets") and b["assets"][0].get("digest")
                ),
            },
        )
    )
    imm_setting = http_get_json("/repos/cli/cli/immutable-releases", token)
    results.append(
        summarize_probe(
            "immutable_releases_repo_setting",
            imm_setting,
            lambda b: b if isinstance(b, dict) else None,
        )
    )
    if (
        cli_rel["status"] == 200
        and isinstance(cli_rel["body"], dict)
        and cli_rel["body"].get("assets")
    ):
        assets = cli_rel["body"]["assets"]
        # Prefer a binary release artifact over a checksums file to observe both
        # GitHub-initiated release attestations and workflow-initiated provenance.
        chosen = next(
            (
                a
                for a in assets
                if a.get("digest") and not (a.get("name") or "").endswith("checksums.txt")
            ),
            assets[0],
        )
        digest = chosen.get("digest")
        if digest:
            att = http_get_json(f"/repos/cli/cli/attestations/{digest}", token)
            results.append(
                summarize_probe(
                    "attestations_by_digest_cli",
                    att,
                    lambda b: {
                        "asset_name": chosen.get("name"),
                        "count": len(b.get("attestations", [])),
                        "initiators": [
                            a.get("initiator") for a in b.get("attestations", [])
                        ],
                        "uses_bundle_url": any(
                            bool(a.get("bundle_url")) for a in b.get("attestations", [])
                        ),
                    },
                )
            )

    # 8. Upstream toolchain release check: leanprover/lean4
    lean_rel = http_get_json("/repos/leanprover/lean4/releases/latest", token)
    results.append(
        summarize_probe(
            "release_latest_lean4",
            lean_rel,
            lambda b: {
                "tag_name": b.get("tag_name"),
                "immutable": b.get("immutable"),
                "asset_count": len(b.get("assets", [])),
                "has_signature_or_checksum_asset": any(
                    any(
                        (a.get("name") or "").endswith(ext)
                        for ext in (".asc", ".sig", ".minisig", ".sha256", ".sigstore")
                    )
                    for a in b.get("assets", [])
                ),
            },
        )
    )
    if (
        lean_rel["status"] == 200
        and isinstance(lean_rel["body"], dict)
        and lean_rel["body"].get("assets")
        and lean_rel["body"]["assets"][0].get("digest")
    ):
        lean_digest = lean_rel["body"]["assets"][0]["digest"]
        lean_att = http_get_json(
            f"/repos/leanprover/lean4/attestations/{lean_digest}", token
        )
        results.append(
            summarize_probe(
                "attestations_by_digest_lean4",
                lean_att,
                lambda b: {"count": len(b.get("attestations", []))},
            )
        )

    return {
        "observed_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "authenticated": bool(token),
        "api_version": API_VERSION,
        "results": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--token-env",
        default=None,
        help="Optional environment variable containing a GitHub bearer token. "
        "When omitted, all requests are sent unauthenticated.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit full structured JSON report to stdout.",
    )
    args = parser.parse_args()

    token = os.environ.get(args.token_env) if args.token_env else None
    report = run_probes(token)

    if args.json:
        json.dump(report, sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")
    else:
        mode = "authenticated" if report["authenticated"] else "unauthenticated"
        print(f"GitHub Public Auditability Probe ({mode}, {report['observed_utc']}):")
        for r in report["results"]:
            extra = r.get("detail") if "detail" in r else r.get("error_message")
            print(f"  [{r['status']}] {r['probe']:38s} {r['path']} -> {extra}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
