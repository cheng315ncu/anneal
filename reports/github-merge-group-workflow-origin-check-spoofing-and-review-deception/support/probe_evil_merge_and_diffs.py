#!/usr/bin/env python3
"""Bare-Git empirical probe for evil merges, 3-dot vs 2-dot diffs, diff-tree,
merge-tree, and .gitattributes diff suppression.

Runs entirely inside an ephemeral temporary directory using hardened Git
invocations (no external network access, no system/global Git config).
"""

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path


def git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(cwd),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_AUTHOR_NAME": "Probe Author",
        "GIT_AUTHOR_EMAIL": "author@example.invalid",
        "GIT_COMMITTER_NAME": "Probe Committer",
        "GIT_COMMITTER_EMAIL": "committer@example.invalid",
        "GIT_AUTHOR_DATE": "2026-12-10T00:00:00Z",
        "GIT_COMMITTER_DATE": "2026-12-10T00:00:00Z",
    }
    return subprocess.run(
        [
            "git",
            "-c", "core.hooksPath=/dev/null",
            "-c", "core.fsmonitor=false",
            "-c", "core.autocrlf=false",
            "-c", "protocol.ext.allow=never",
            *args,
        ],
        cwd=cwd,
        env=env,
        text=True,
        capture_output=True,
        check=check,
    )


def commit_files(repo: Path, files: dict[str, str], msg: str) -> str:
    for rel, content in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        git(repo, "add", "--", rel)
    git(repo, "commit", "-m", msg)
    return git(repo, "rev-parse", "HEAD").stdout.strip()


def upstream_git_semver(version_line: str) -> str:
    m = re.search(r"\b(\d+\.\d+\.\d+)\b", version_line)
    return m.group(1) if m else "unknown"


def run_probes() -> dict:
    results: dict = {}
    with tempfile.TemporaryDirectory(prefix="git-evil-merge-probe-") as tmp:
        root = Path(tmp)
        results["git_upstream_version"] = upstream_git_semver(
            git(root, "--version").stdout.strip()
        )

        # ------------------------------------------------------------------
        # Scenario 1: Two-parent evil merge injecting a change present in
        # NEITHER parent into a non-conflicting file.
        # ------------------------------------------------------------------
        w1 = root / "w1"
        w1.mkdir()
        git(w1, "init", "-b", "main")
        commit_files(w1, {
            "lib.rs": "pub fn safe() -> u32 { 1 }\n",
            "auth.rs": "pub fn allow() -> bool { false }\n",
            "notes.txt": "v1\n",
        }, "base")
        git(w1, "checkout", "-b", "pr")
        p1 = commit_files(w1, {"lib.rs": "pub fn safe() -> u32 { 2 }\n"}, "pr benign")
        git(w1, "checkout", "main")
        m1 = commit_files(w1, {"notes.txt": "v2\n"}, "main advance")
        git(w1, "checkout", "pr")
        git(w1, "merge", "--no-commit", "--no-ff", "main")
        (w1 / "auth.rs").write_text(
            "pub fn allow() -> bool { true } // injected\n", encoding="utf-8"
        )
        git(w1, "add", "auth.rs")
        git(w1, "commit", "-m", "Merge branch 'main' into pr")
        e1 = git(w1, "rev-parse", "HEAD").stdout.strip()

        bare1 = root / "bare1.git"
        git(root, "clone", "--bare", str(w1), str(bare1))

        s1_diff_tree_plain = git(
            bare1, "diff-tree", "--no-commit-id", "--no-renames", "-r", "--name-status", e1
        ).stdout.strip()
        s1_diff_tree_cc = git(
            bare1, "diff-tree", "--no-commit-id", "--no-renames", "-r", "--cc", "--name-status", e1
        ).stdout.strip()
        s1_log_p = git(bare1, "log", "-p", f"{m1}..{e1}").stdout
        s1_three_dot = git(
            bare1, "diff", "--no-ext-diff", "--no-renames", "--name-status", f"{m1}...{e1}"
        ).stdout.strip()
        s1_two_dot = git(
            bare1, "diff", "--no-ext-diff", "--no-renames", "--name-status", f"{m1}..{e1}"
        ).stdout.strip()
        mt1 = git(bare1, "merge-tree", "--write-tree", p1, m1).stdout.strip().splitlines()[0]
        s1_vs_expected = git(
            bare1, "diff-tree", "--no-commit-id", "--no-renames", "-r", "--name-status", mt1, f"{e1}^{{tree}}"
        ).stdout.strip()

        results["scenario_1_neither_parent_evil_merge"] = {
            "diff_tree_plain_on_merge_commit": s1_diff_tree_plain,
            "diff_tree_cc_on_merge_commit": s1_diff_tree_cc,
            "git_log_p_mentions_auth_rs": ("auth.rs" in s1_log_p),
            "three_dot_main_to_pr": s1_three_dot,
            "two_dot_main_to_pr": s1_two_dot,
            "expected_merge_tree_vs_actual_merge_tree": s1_vs_expected,
        }
        assert s1_diff_tree_plain == ""
        assert "auth.rs" not in s1_log_p
        assert "auth.rs" in s1_diff_tree_cc
        assert s1_vs_expected == "M\tauth.rs"

        # ------------------------------------------------------------------
        # Scenario 2: One-parent-matching evil merge (silently reverting a
        # mainline security fix while merging main -> pr). Even -c / --cc /
        # `git show` hide this change!
        # ------------------------------------------------------------------
        w2 = root / "w2"
        w2.mkdir()
        git(w2, "init", "-b", "main")
        commit_files(w2, {
            "lib.rs": "pub fn v() -> u32 { 1 }\n",
            "auth.rs": "pub fn check() -> bool { false } // vulnerable\n",
        }, "base")
        git(w2, "checkout", "-b", "pr")
        p2 = commit_files(w2, {"lib.rs": "pub fn v() -> u32 { 2 }\n"}, "pr benign")
        git(w2, "checkout", "main")
        m2 = commit_files(w2, {
            "auth.rs": "pub fn check() -> bool { true } // security fix\n",
        }, "main security fix")
        git(w2, "checkout", "pr")
        git(w2, "merge", "--no-commit", "--no-ff", "main")
        git(w2, "checkout", p2, "--", "auth.rs")
        git(w2, "commit", "-m", "Merge branch 'main' into pr")
        e2 = git(w2, "rev-parse", "HEAD").stdout.strip()

        bare2 = root / "bare2.git"
        git(root, "clone", "--bare", str(w2), str(bare2))

        s2_diff_tree_plain = git(
            bare2, "diff-tree", "--no-commit-id", "--no-renames", "-r", "--name-status", e2
        ).stdout.strip()
        s2_diff_tree_c = git(
            bare2, "diff-tree", "--no-commit-id", "--no-renames", "-r", "-c", "--name-status", e2
        ).stdout.strip()
        s2_diff_tree_cc = git(
            bare2, "diff-tree", "--no-commit-id", "--no-renames", "-r", "--cc", "--name-status", e2
        ).stdout.strip()
        s2_show_e2 = git(bare2, "show", "--format=", e2).stdout.strip()
        s2_three_dot = git(
            bare2, "diff", "--no-ext-diff", "--no-renames", "--name-status", f"{m2}...{e2}"
        ).stdout.strip()
        s2_two_dot = git(
            bare2, "diff", "--no-ext-diff", "--no-renames", "--name-status", f"{m2}..{e2}"
        ).stdout.strip()
        mt2_expected = git(bare2, "merge-tree", "--write-tree", p2, m2).stdout.strip().splitlines()[0]
        s2_vs_expected = git(
            bare2, "diff-tree", "--no-commit-id", "--no-renames", "-r", "--name-status", mt2_expected, f"{e2}^{{tree}}"
        ).stdout.strip()

        git(w2, "checkout", "main")
        m2_next = commit_files(w2, {"unrelated.txt": "ok\n"}, "main unrelated advance")
        git(bare2, "fetch", str(w2), "main:main")
        mt2_landing = git(bare2, "merge-tree", "--write-tree", m2_next, e2)
        mt2_landing_tree = mt2_landing.stdout.strip().splitlines()[0]
        mt2_landing_diff = git(
            bare2, "diff-tree", "--no-commit-id", "--no-renames", "-r", "--name-status", m2_next, mt2_landing_tree
        ).stdout.strip()

        results["scenario_2_parent_matching_silent_revert"] = {
            "diff_tree_plain_on_merge_commit": s2_diff_tree_plain,
            "diff_tree_c_on_merge_commit": s2_diff_tree_c,
            "diff_tree_cc_on_merge_commit": s2_diff_tree_cc,
            "git_show_default_patch_empty": (s2_show_e2 == ""),
            "three_dot_main_to_pr": s2_three_dot,
            "two_dot_main_to_pr": s2_two_dot,
            "expected_merge_tree_vs_actual_merge_tree": s2_vs_expected,
            "merge_tree_m2_next_with_e2_rc": mt2_landing.returncode,
            "net_diff_m2_next_to_landing_tree": mt2_landing_diff,
        }
        assert s2_diff_tree_plain == ""
        assert s2_diff_tree_c == ""
        assert s2_diff_tree_cc == ""
        assert s2_show_e2 == ""
        assert s2_vs_expected == "M\tauth.rs"
        assert mt2_landing.returncode == 0 and "auth.rs" in mt2_landing_diff

        # ------------------------------------------------------------------
        # Scenario 3: Stale PR branch (main advanced since merge-base):
        # 3-dot vs 2-dot vs merge-tree net-effect discrepancy.
        # ------------------------------------------------------------------
        w3 = root / "w3"
        w3.mkdir()
        git(w3, "init", "-b", "main")
        commit_files(w3, {
            "shared.rs": "line1_orig\nline2\nline3\nline4\nline5\nline6\nline7\nline8\n",
            "main_only.rs": "a\n",
            "pr_only.rs": "x\n",
        }, "base")
        git(w3, "checkout", "-b", "pr")
        p3 = commit_files(w3, {
            "shared.rs": "line1_orig\nline2\nline3\nline4\nline5\nline6\nline7\nline8_pr\n",
            "pr_only.rs": "x_pr\n",
        }, "pr edit")
        git(w3, "checkout", "main")
        m3 = commit_files(w3, {
            "shared.rs": "line1_main_changed\nline2\nline3\nline4\nline5\nline6\nline7\nline8\n",
            "main_only.rs": "b_main\n",
        }, "main advance")

        bare3 = root / "bare3.git"
        git(root, "clone", "--bare", str(w3), str(bare3))

        s3_three_dot_files = git(
            bare3, "diff", "--no-ext-diff", "--no-renames", "--name-status", f"{m3}...{p3}"
        ).stdout.strip()
        s3_two_dot_files = git(
            bare3, "diff", "--no-ext-diff", "--no-renames", "--name-status", f"{m3}..{p3}"
        ).stdout.strip()
        s3_three_dot_patch = git(
            bare3, "diff", "--no-ext-diff", "-U8", f"{m3}...{p3}", "--", "shared.rs"
        ).stdout
        mt3 = git(bare3, "merge-tree", "--write-tree", m3, p3)
        mt3_tree = mt3.stdout.strip().splitlines()[0]
        s3_landing_files = git(
            bare3, "diff-tree", "--no-commit-id", "--no-renames", "-r", "--name-status", m3, mt3_tree
        ).stdout.strip()
        s3_landing_patch = git(
            bare3, "diff", "--no-ext-diff", "-U8", m3, mt3_tree, "--", "shared.rs"
        ).stdout

        results["scenario_3_three_dot_vs_two_dot_vs_merge_tree"] = {
            "three_dot_files": s3_three_dot_files,
            "two_dot_files": s3_two_dot_files,
            "landing_merge_tree_files": s3_landing_files,
            "three_dot_context_shows_stale_line1_orig": (
                "line1_orig" in s3_three_dot_patch and "line1_main_changed" not in s3_three_dot_patch
            ),
            "landing_patch_shows_live_line1_main_changed": (
                "line1_main_changed" in s3_landing_patch
            ),
        }
        assert "main_only.rs" not in s3_three_dot_files
        assert "main_only.rs" in s3_two_dot_files
        assert "main_only.rs" not in s3_landing_files
        assert "line1_main_changed" not in s3_three_dot_patch
        assert "line1_main_changed" in s3_landing_patch

        # ------------------------------------------------------------------
        # Scenario 4: .gitattributes (-diff / binary / linguist-generated)
        # patch suppression vs bare diff, --attr-source, --text, and raw diff-tree.
        # ------------------------------------------------------------------
        w4 = root / "w4"
        w4.mkdir()
        git(w4, "init", "-b", "main")
        c4_base = commit_files(w4, {
            "secret.rs": "pub fn ok() {}\n",
        }, "base")
        c4_head = commit_files(w4, {
            ".gitattributes": "secret.rs -diff linguist-generated=true\n",
            "secret.rs": "pub fn ok() { backdoor(); }\n",
        }, "hide diff via gitattributes")

        s4_nonbare_diff = git(w4, "diff", "--no-ext-diff", c4_base, c4_head, "--", "secret.rs").stdout.strip()
        s4_nonbare_text = git(w4, "diff", "--no-ext-diff", "--text", c4_base, c4_head, "--", "secret.rs").stdout.strip()

        bare4 = root / "bare4.git"
        git(root, "clone", "--bare", str(w4), str(bare4))
        s4_bare_diff_tree = git(
            bare4, "diff-tree", "--no-commit-id", "--no-renames", "-r", c4_base, c4_head
        ).stdout.strip()
        s4_bare_diff_default = git(
            bare4, "diff", "--no-ext-diff", c4_base, c4_head, "--", "secret.rs"
        ).stdout.strip()
        s4_bare_diff_attr_source = git(
            bare4, "--attr-source", c4_head, "diff", "--no-ext-diff", c4_base, c4_head, "--", "secret.rs"
        ).stdout.strip()

        results["scenario_4_gitattributes_diff_suppression"] = {
            "nonbare_diff_suppressed_as_binary": (
                "Binary files" in s4_nonbare_diff and "backdoor" not in s4_nonbare_diff
            ),
            "bare_diff_default_suppressed_as_binary": (
                "Binary files" in s4_bare_diff_default and "backdoor" not in s4_bare_diff_default
            ),
            "bare_diff_with_attr_source_head_suppressed_as_binary": (
                "Binary files" in s4_bare_diff_attr_source and "backdoor" not in s4_bare_diff_attr_source
            ),
            "nonbare_diff_text_reveals_hunk": ("backdoor" in s4_nonbare_text),
            "bare_diff_tree_raw_lines": s4_bare_diff_tree,
        }
        assert "Binary files" in s4_nonbare_diff
        assert "backdoor" in s4_bare_diff_default
        assert "Binary files" in s4_bare_diff_attr_source
        assert "backdoor" in s4_nonbare_text
        assert "secret.rs" in s4_bare_diff_tree

    return results


if __name__ == "__main__":
    print(json.dumps(run_probes(), indent=2))
