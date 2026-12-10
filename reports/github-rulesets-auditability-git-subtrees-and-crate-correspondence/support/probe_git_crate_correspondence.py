#!/usr/bin/env python3
"""Self-contained revalidation probe for Git subtree hash stability,
`cargo package` symlink dereferencing & `.cargo_vcs_info.json` drift, and
strict offline `.crate`-to-Git-tree correspondence checking.
"""
import argparse
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path


def run(cmd, cwd=None, env=None, check=True):
    p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)
    if check and p.returncode != 0:
        raise RuntimeError(
            f"command failed rc={p.returncode}: {' '.join(cmd)}\nstdout={p.stdout}\nstderr={p.stderr}"
        )
    return p


def clean_env(extra=None):
    keep = ["PATH", "HOME", "USER", "LANG", "LC_ALL", "TERM", "TMPDIR", "RUSTUP_HOME", "CARGO_HOME"]
    env = {k: os.environ[k] for k in keep if k in os.environ}
    if extra:
        env.update(extra)
    return env


def init_git(repo: Path):
    run(["git", "init", "-b", "main"], cwd=repo)
    run(["git", "config", "user.name", "Probe"], cwd=repo)
    run(["git", "config", "user.email", "probe@example.com"], cwd=repo)


def canonical_tcb_digest(repo: Path, rev: str, paths: list[str]) -> str:
    raw = subprocess.run(
        ["git", "ls-tree", "-r", "-z", rev, "--"] + paths,
        cwd=repo,
        capture_output=True,
        check=True,
    ).stdout
    entries = sorted(rec.decode() for rec in raw.split(b"\x00") if rec)
    return hashlib.sha256("\n".join(entries).encode()).hexdigest()


def verify_crate_against_git_tree(crate_path: Path, repo_dir: Path, rev: str, subpath: str):
    """Compare `.crate` entries directly against Git subtree `<rev>:<subpath>`,
    refusing `120000` symlinks, tar links/symlinks, extra/missing files, and
    `Cargo.toml.orig`/source blob mismatches without trusting `.cargo_vcs_info.json`.
    """
    issues = []
    ls = subprocess.run(
        ["git", "ls-tree", "-r", "-z", rev, "--", subpath],
        cwd=repo_dir,
        capture_output=True,
        check=True,
    ).stdout
    prefix = subpath.rstrip("/") + "/"
    git_files = {}
    for rec in ls.split(b"\x00"):
        if not rec:
            continue
        meta, rel = rec.split(b"\t", 1)
        mode, otype, sha = meta.decode().split()
        rel_str = rel.decode()
        if not rel_str.startswith(prefix):
            issues.append(f"unexpected_git_path:{rel_str}")
            continue
        inner = rel_str[len(prefix):]
        if mode == "120000":
            issues.append(f"git_tree_contains_symlink:{inner}")
        if otype != "blob":
            issues.append(f"git_non_blob:{inner}:{otype}")
        blob = subprocess.run(
            ["git", "cat-file", "blob", sha], cwd=repo_dir, capture_output=True, check=True
        ).stdout
        git_files[inner] = blob

    crate_files = {}
    top_prefix = None
    with tarfile.open(crate_path, "r:gz") as tf:
        for m in tf.getmembers():
            if m.issym() or m.islnk() or not (m.isfile() or m.isdir()):
                issues.append(f"tar_non_regular_member:{m.name}")
                continue
            if not m.isfile():
                continue
            parts = m.name.split("/", 1)
            if len(parts) != 2:
                issues.append(f"tar_unexpected_top:{m.name}")
                continue
            if top_prefix is None:
                top_prefix = parts[0]
            elif parts[0] != top_prefix:
                issues.append(f"tar_multiple_tops:{parts[0]}")
            inner = parts[1]
            crate_files[inner] = tf.extractfile(m).read()

    if "Cargo.toml.orig" in crate_files:
        if git_files.get("Cargo.toml") != crate_files["Cargo.toml.orig"]:
            issues.append("cargo_toml_orig_mismatch")
    else:
        issues.append("missing_cargo_toml_orig")

    for inner, content in crate_files.items():
        if inner in (".cargo_vcs_info.json", "Cargo.toml", "Cargo.toml.orig"):
            continue
        if inner == "Cargo.lock" and "Cargo.lock" not in git_files:
            continue
        if inner not in git_files:
            issues.append(f"extra_file_in_crate:{inner}")
        elif git_files[inner] != content:
            issues.append(f"content_mismatch:{inner}")

    for inner in git_files:
        if inner != "Cargo.toml" and inner not in crate_files:
            issues.append(f"missing_file_from_crate:{inner}")

    return {"ok": len(issues) == 0, "issues": issues}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--toolchain", default=None, help="Optional rustup toolchain selector, e.g. +1.100.0")
    args = parser.parse_args()
    cargo_prefix = ["cargo"] + ([args.toolchain] if args.toolchain else [])

    with tempfile.TemporaryDirectory(prefix="probe_git_crate_") as td:
        root = Path(td)

        # 1. Subtree digest invariance across branch, unrelated commit, merge-tree, and squash merge
        mrepo = root / "monorepo"
        (mrepo / "crates" / "tcb_a" / "src").mkdir(parents=True)
        (mrepo / "specs" / "core").mkdir(parents=True)
        (mrepo / "crates" / "other" / "src").mkdir(parents=True)
        (mrepo / "crates" / "tcb_a" / "Cargo.toml").write_text('[package]\nname="tcb_a"\nversion="0.1.0"\nedition="2021"\n')
        (mrepo / "crates" / "tcb_a" / "src" / "lib.rs").write_text("pub fn v() -> u32 { 1 }\n")
        (mrepo / "specs" / "core" / "spec.txt").write_text("v1\n")
        (mrepo / "crates" / "other" / "Cargo.toml").write_text('[package]\nname="other"\nversion="0.1.0"\nedition="2021"\n')
        (mrepo / "crates" / "other" / "src" / "lib.rs").write_text("pub fn o() -> u32 { 0 }\n")
        init_git(mrepo)
        run(["git", "add", "."], cwd=mrepo)
        run(["git", "commit", "-m", "base"], cwd=mrepo)
        c_base = run(["git", "rev-parse", "HEAD"], cwd=mrepo).stdout.strip()
        d_base = canonical_tcb_digest(mrepo, c_base, ["crates/tcb_a", "specs/core"])

        run(["git", "checkout", "-b", "feat"], cwd=mrepo)
        (mrepo / "crates" / "tcb_a" / "src" / "lib.rs").write_text("pub fn v() -> u32 { 2 }\n")
        run(["git", "add", "."], cwd=mrepo)
        run(["git", "commit", "-m", "update tcb"], cwd=mrepo)
        c_feat = run(["git", "rev-parse", "HEAD"], cwd=mrepo).stdout.strip()
        d_feat = canonical_tcb_digest(mrepo, c_feat, ["crates/tcb_a", "specs/core"])

        run(["git", "checkout", "main"], cwd=mrepo)
        (mrepo / "crates" / "other" / "src" / "lib.rs").write_text("pub fn o() -> u32 { 1 }\n")
        run(["git", "add", "."], cwd=mrepo)
        run(["git", "commit", "-m", "unrelated main PR"], cwd=mrepo)
        c_main2 = run(["git", "rev-parse", "HEAD"], cwd=mrepo).stdout.strip()
        d_main2 = canonical_tcb_digest(mrepo, c_main2, ["crates/tcb_a", "specs/core"])

        mt_tree = run(["git", "merge-tree", "--write-tree", c_main2, c_feat], cwd=mrepo).stdout.strip()
        d_mt = canonical_tcb_digest(mrepo, mt_tree, ["crates/tcb_a", "specs/core"])

        run(["git", "merge", "--squash", "feat"], cwd=mrepo)
        run(["git", "commit", "-m", "squash tcb PR"], cwd=mrepo)
        c_squash = run(["git", "rev-parse", "HEAD"], cwd=mrepo).stdout.strip()
        d_squash = canonical_tcb_digest(mrepo, c_squash, ["crates/tcb_a", "specs/core"])

        assert d_base == d_main2, "unrelated commit changed base TCB digest"
        assert d_feat == d_mt == d_squash, "merge-tree/squash changed feat TCB digest"
        assert d_base != d_feat, "TCB change did not alter digest"

        # 2. Escaping symlink packaging behavior
        srepo = root / "sym_repo"
        crate_sym = srepo / "c"
        (crate_sym / "src").mkdir(parents=True)
        outside = root / "outside_secret.rs"
        outside.write_text("pub fn secret() -> u32 { 77 }\n")
        (crate_sym / "Cargo.toml").write_text(
            '[package]\nname="symp"\nversion="0.1.0"\nedition="2021"\nlicense="MIT"\ndescription="s"\n'
        )
        (crate_sym / "src" / "lib.rs").write_text("pub mod esc;\n")
        (crate_sym / "src" / "esc.rs").symlink_to(outside)
        init_git(srepo)
        run(["git", "add", "."], cwd=srepo)
        run(["git", "commit", "-m", "add escaping symlink"], cwd=srepo)
        run(cargo_prefix + ["package", "--no-verify", "--offline"], cwd=crate_sym, env=clean_env())
        sym_crate = next((crate_sym / "target" / "package").glob("*.crate"))
        with tarfile.open(sym_crate, "r:gz") as tf:
            esc_m = tf.getmember("symp-0.1.0/src/esc.rs")
            assert esc_m.isfile() and not esc_m.issym(), f"expected dereferenced regular file, got {esc_m.type}"
        sym_check = verify_crate_against_git_tree(sym_crate, srepo, "HEAD", "c")
        assert not sym_check["ok"] and "git_tree_contains_symlink:src/esc.rs" in sym_check["issues"], sym_check

        # 3. Workspace inheritance, .cargo_vcs_info.json drift, and offline verifier
        wrepo = root / "ws_origin"
        (wrepo / "crates" / "tcb" / "src").mkdir(parents=True)
        (wrepo / "crates" / "other" / "src").mkdir(parents=True)
        (wrepo / "Cargo.toml").write_text(
            '[workspace]\nmembers=["crates/tcb","crates/other"]\nresolver="2"\n'
            '[workspace.package]\nversion="0.3.0"\nedition="2021"\nlicense="MIT"\n'
        )
        (wrepo / "crates" / "tcb" / "Cargo.toml").write_text(
            '[package]\nname="tcb"\nversion.workspace=true\nedition.workspace=true\nlicense.workspace=true\ndescription="t"\n'
        )
        (wrepo / "crates" / "tcb" / "src" / "lib.rs").write_text("pub fn ok() -> bool { true }\n")
        (wrepo / "crates" / "other" / "Cargo.toml").write_text(
            '[package]\nname="other"\nversion.workspace=true\nedition.workspace=true\nlicense.workspace=true\ndescription="o"\n'
        )
        (wrepo / "crates" / "other" / "src" / "lib.rs").write_text("pub fn o() {}\n")
        init_git(wrepo)
        run(cargo_prefix + ["generate-lockfile", "--offline"], cwd=wrepo, env=clean_env())
        run(["git", "add", "."], cwd=wrepo)
        run(["git", "commit", "-m", "v1"], cwd=wrepo)
        rev1 = run(["git", "rev-parse", "HEAD"], cwd=wrepo).stdout.strip()
        sub1 = run(["git", "rev-parse", "HEAD:crates/tcb"], cwd=wrepo).stdout.strip()

        run(cargo_prefix + ["package", "-p", "tcb", "--locked", "--no-verify", "--offline"], cwd=wrepo, env=clean_env())
        c1_path = wrepo / "target" / "package" / "tcb-0.3.0.crate"
        c1_bytes = c1_path.read_bytes()
        sha1 = hashlib.sha256(c1_bytes).hexdigest()

        (wrepo / "crates" / "other" / "src" / "lib.rs").write_text("pub fn o() -> u32 { 9 }\n")
        run(["git", "add", "."], cwd=wrepo)
        run(["git", "commit", "-m", "non-tcb change"], cwd=wrepo)
        sub2 = run(["git", "rev-parse", "HEAD:crates/tcb"], cwd=wrepo).stdout.strip()
        assert sub1 == sub2

        run(cargo_prefix + ["package", "-p", "tcb", "--locked", "--no-verify", "--offline"], cwd=wrepo, env=clean_env())
        sha2 = hashlib.sha256(c1_path.read_bytes()).hexdigest()
        assert sha1 != sha2, "expected .cargo_vcs_info.json to alter .crate sha256 across unrelated commit"

        assert verify_crate_against_git_tree(c1_path, wrepo, rev1, "crates/tcb")["ok"]

        tampered = root / "tampered.crate"
        with tarfile.open(c1_path, "r:gz") as tin, tarfile.open(tampered, "w:gz") as tout:
            for m in tin.getmembers():
                data = tin.extractfile(m).read() if m.isfile() else b""
                if m.name.endswith("src/lib.rs"):
                    data = b"pub fn ok() -> bool { false }\n"
                    m.size = len(data)
                tout.addfile(m, io.BytesIO(data) if m.isfile() else None)
        t_res = verify_crate_against_git_tree(tampered, wrepo, rev1, "crates/tcb")
        assert not t_res["ok"] and "content_mismatch:src/lib.rs" in t_res["issues"], t_res

        print(json.dumps({
            "subtree_invariant": True,
            "escaping_symlink_dereferenced_by_cargo": True,
            "escaping_symlink_caught_by_verifier": sym_check["issues"],
            "crate_sha256_drifted_across_nontcb_commit": [sha1[:16], sha2[:16]],
            "cross_commit_verifier_ok": True,
            "tampered_blob_caught": t_res["issues"],
        }, indent=2))


if __name__ == "__main__":
    main()
