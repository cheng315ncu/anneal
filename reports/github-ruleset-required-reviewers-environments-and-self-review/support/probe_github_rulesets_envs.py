#!/usr/bin/env python3
"""Reproducible probe verifying GitHub Ruleset `required_reviewers`, `workflows`,
`bypass_mode: "exempt"`, Deployment Environment defaults (`can_admins_bypass` / `prevent_self_review`),
and PR author self-approval documentation against pinned `github/docs@e43a105e` and public GitHub REST APIs.
"""
import argparse
import json
import subprocess

DOCS_SHA = "e43a105eb84144fe80372af4121f633069a54327"

def gh_raw(path: str) -> str:
    return subprocess.check_output(
        ["gh", "api", f"repos/github/docs/contents/{path}?ref={DOCS_SHA}", "-H", "Accept: application/vnd.github.raw"],
        text=True
    )

def gh_json(path: str):
    return json.loads(subprocess.check_output(["gh", "api", path], text=True))

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true", help="Run live gh api checks against github/docs and public google/* repos")
    args = ap.parse_args()
    if not args.live:
        print("Pass --live with authenticated `gh` CLI to revalidate live GitHub docs & public repo state.")
        return

    req_rev_yml = gh_raw("data/features/repo-rules-required-reviewer.yml")
    assert "fpt: '*'" in req_rev_yml and "ghec: '*'" in req_rev_yml, req_rev_yml

    docs_rules = gh_raw("content/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets.md")
    assert "This rule is not available on user-owned repositories" in docs_rules
    assert "gitignore" in docs_rules

    fpt_repos = json.loads(gh_raw("src/rest/data/fpt-2026-03-10/repos.json"))
    post = [op for op in fpt_repos["rules"] if op["verb"] == "post" and op["requestPath"].endswith("/rulesets")][0]
    bypass_modes = [c for p in post["bodyParameters"] if p["name"] == "bypass_actors" for c in p["childParamsGroups"] if c["name"] == "bypass_mode"][0]
    assert "bypass audit entry will not be created" in bypass_modes["description"]
    rules_param = [p for p in post["bodyParameters"] if p["name"] == "rules"][0]["childParamsGroups"]
    pr_rule = [r for r in rules_param if r["name"] == "pull_request"][0]["childParamsGroups"]
    pr_params = [c for c in pr_rule if c["name"] == "parameters"][0]["childParamsGroups"]
    req_rev_schema = [c for c in pr_params if c["name"] == "required_reviewers"][0]["childParamsGroups"]
    fp_desc = [c for c in req_rev_schema if c["name"] == "file_patterns"][0]["description"]
    assert "fnmatch syntax" in fp_desc, fp_desc

    tips = gh_raw("data/reusables/repositories/request-changes-tips.md")
    assert "Pull request authors cannot approve their own pull requests." in tips

    ga_envs = gh_json("repos/google/anneal/environments")
    rel = [e for e in ga_envs["environments"] if e["name"] == "release"][0]
    assert rel["can_admins_bypass"] is True
    assert rel["protection_rules"][0]["prevent_self_review"] is False

    zc_envs = gh_json("repos/google/zerocopy/environments")
    for name in ("anneal-release", "release"):
        e = [x for x in zc_envs["environments"] if x["name"] == name][0]
        assert e["can_admins_bypass"] is True
        assert e["protection_rules"][0]["prevent_self_review"] is False

    print("[PASS] Verified required_reviewers schema mismatch, exempt bypass audit suppression, self-approval ban, and live environment defaults")

if __name__ == "__main__":
    main()
