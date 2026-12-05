#!/usr/bin/env python3
"""Revalidate GitHub/GitLab repository metrics and kernel LOC counts for FV tools.

Stdlib-only Python 3.10+ probe. Uses GH_TOKEN or GITHUB_TOKEN if present in the
environment (recommended to avoid unauthenticated 60 req/hr GitHub limits).
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.parse
import urllib.request

GITHUB_REPOS = [
    ("verus", "verus-lang/verus"),
    ("kani", "model-checking/kani"),
    ("creusot", "creusot-rs/creusot"),
    ("aeneas", "AeneasVerif/aeneas"),
    ("charon", "AeneasVerif/charon"),
    ("prusti", "prusti/prusti"),
    ("prusti-pcg", "prusti/pcg"),
    ("flux", "flux-rs/flux"),
    ("crux-mir-crucible", "GaloisInc/crucible"),
    ("mirai", "facebookexperimental/MIRAI"),
    ("miri", "rust-lang/miri"),
    ("dafny", "dafny-lang/dafny"),
    ("boogie", "boogie-org/boogie"),
    ("fstar", "FStarLang/FStar"),
    ("karamel", "FStarLang/karamel"),
    ("pulse", "FStarLang/pulse"),
    ("frama-c-snapshot", "Frama-C/Frama-C-snapshot"),
    ("verifast", "verifast/verifast"),
    ("viper-silver", "viperproject/silver"),
    ("viper-silicon", "viperproject/silicon"),
    ("viper-carbon", "viperproject/carbon"),
    ("spark2014", "AdaCore/spark2014"),
    ("cbmc", "diffblue/cbmc"),
    ("saw-script", "GaloisInc/saw-script"),
    ("cryptol", "GaloisInc/cryptol"),
    ("lean4", "leanprover/lean4"),
    ("lean3", "leanprover/lean"),
    ("mathlib4", "leanprover-community/mathlib4"),
    ("rocq", "rocq-prover/rocq"),
    ("hol4", "HOL-Theorem-Prover/HOL"),
    ("hol-light", "jrh13/hol-light"),
    ("s2n-bignum", "awslabs/s2n-bignum"),
    ("agda", "agda/agda"),
    ("acl2", "acl2/acl2"),
    ("pvs", "SRI-CSL/PVS"),
    ("compcert", "AbsInt/CompCert"),
    ("cakeml", "CakeML/cakeml"),
    ("sel4", "seL4/seL4"),
    ("sel4-l4v", "seL4/l4v"),
    ("fscq", "mit-pdos/fscq"),
    ("ironfleet", "microsoft/Ironclad"),
    ("hacl-star", "hacl-star/hacl-star"),
    ("cedar-spec", "cedar-policy/cedar-spec"),
    ("verify-rust-std", "model-checking/verify-rust-std"),
    ("z3", "Z3Prover/z3"),
    ("cvc5", "cvc5/cvc5"),
    ("tlaplus", "tlaplus/tlaplus"),
    ("apalache", "apalache-mc/apalache"),
    ("alloy", "AlloyTools/org.alloytools.alloy"),
]

KERNEL_TARGETS = [
    ("hol-light/fusion.ml", "jrh13/hol-light", "fusion.ml", (".ml",)),
    ("lean4/src/kernel", "leanprover/lean4", "src/kernel/", (".cpp", ".h")),
    ("rocq/kernel", "rocq-prover/rocq", "kernel/", (".ml", ".mli")),
    ("hol4/src/0", "HOL-Theorem-Prover/HOL", "src/0/", (".sml", ".sig")),
]


def _headers() -> dict[str, str]:
    hdr = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "fv-history-revalidator",
    }
    tok = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if tok:
        hdr["Authorization"] = f"Bearer {tok}"
    return hdr


def _fetch_json(url: str, headers: dict[str, str]) -> tuple[object, str]:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8")), resp.headers.get("Link", "")


def _parse_last_page(link: str) -> int | None:
    m = re.search(r'[?&]page=(\d+)>;\s*rel="last"', link or "")
    return int(m.group(1)) if m else None


def _count_raw_lines(repo: str, sha: str, path: str) -> tuple[int, int]:
    url = f"https://raw.githubusercontent.com/{repo}/{sha}/{path}"
    req = urllib.request.Request(url, headers={"User-Agent": "fv-history-revalidator"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        lines = resp.read().decode("utf-8", errors="replace").splitlines()
    return len(lines), sum(1 for ln in lines if ln.strip())


def main() -> int:
    hdr = _headers()
    heads: dict[str, str] = {}
    for key, repo in GITHUB_REPOS:
        info, _ = _fetch_json(f"https://api.github.com/repos/{repo}", hdr)
        assert isinstance(info, dict)
        branch = urllib.parse.quote(str(info["default_branch"]), safe="")
        commits, link = _fetch_json(
            f"https://api.github.com/repos/{repo}/commits?sha={branch}&per_page=1", hdr
        )
        assert isinstance(commits, list) and commits
        sha = commits[0]["sha"]
        heads[repo] = sha
        total_commits = _parse_last_page(link) or len(commits)
        _, clink = _fetch_json(
            f"https://api.github.com/repos/{repo}/contributors?per_page=1&anon=false", hdr
        )
        contribs = _parse_last_page(clink)
        print(
            f"[GH] {key:18s} {repo:34s} head={sha[:12]} commits={total_commits:6d} "
            f"linked_contribs={str(contribs):>4s} stars={info['stargazers_count']:6d} "
            f"archived={info['archived']}"
        )

    print("\n--- Kernel LOC Checks ---")
    for label, repo, prefix, exts in KERNEL_TARGETS:
        sha = heads[repo]
        if not prefix.endswith("/"):
            tot, ne = _count_raw_lines(repo, sha, prefix)
            print(f"[KERNEL] {label:20s} @ {sha[:12]}: 1 file, {tot} total ({ne} non-empty)")
            continue
        tree, _ = _fetch_json(
            f"https://api.github.com/repos/{repo}/git/trees/{sha}?recursive=1", hdr
        )
        assert isinstance(tree, dict)
        files = [
            it["path"]
            for it in tree.get("tree", [])
            if it.get("type") == "blob"
            and it["path"].startswith(prefix)
            and any(it["path"].endswith(ext) for ext in exts)
        ]
        tot = ne = 0
        for path in files:
            lt, lne = _count_raw_lines(repo, sha, path)
            tot += lt
            ne += lne
        print(f"[KERNEL] {label:20s} @ {sha[:12]}: {len(files)} files, {tot} total ({ne} non-empty)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
