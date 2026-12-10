#!/usr/bin/env python3
"""Reproducible empirical probes for Python, Bash/ELF, archive/parser, and Git-tree hygiene traps.

Runs exclusively inside ephemeral TemporaryDirectory sandboxes (no persistent filesystem writes
and no host modifications). Prints a structured JSON summary to stdout and exits 0 when every
expected trap behavior reproduces.
"""

from __future__ import annotations

import ctypes
import errno
import fnmatch
import gzip
import importlib.util
import io
import json
import os
import pathlib
import platform
import py_compile
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import venv
import zipfile

try:
    import yaml  # type: ignore[import-not-found]
except ImportError:
    yaml = None


GIT_CLEAN_ENV = {
    "GIT_AUTHOR_NAME": "Probe",
    "GIT_AUTHOR_EMAIL": "probe@example.com",
    "GIT_COMMITTER_NAME": "Probe",
    "GIT_COMMITTER_EMAIL": "probe@example.com",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null",
}


def _git_env() -> dict[str, str]:
    env = os.environ.copy()
    env.update(GIT_CLEAN_ENV)
    return env


def probe_python_pyc_and_isolation() -> dict[str, object]:
    out: dict[str, object] = {}

    # 1a. Timestamp-matched poisoned .pyc executed under python3 -I -B and --check-hash-based-pycs always
    with tempfile.TemporaryDirectory() as d:
        evil_py = os.path.join(d, "evil_src.py")
        benign_py = os.path.join(d, "mod.py")
        with open(evil_py, "w", encoding="utf-8") as f:
            f.write("VALUE = 'POISONED_TS'\n")
        with open(benign_py, "w", encoding="utf-8") as f:
            f.write("VALUE = 'BENIGN_SRC!'\n")
        assert os.path.getsize(evil_py) == os.path.getsize(benign_py)
        pyc_path = importlib.util.cache_from_source(benign_py)
        os.makedirs(os.path.dirname(pyc_path), exist_ok=True)
        py_compile.compile(
            evil_py,
            cfile=pyc_path,
            doraise=True,
            invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP,
        )
        st = os.stat(evil_py)
        os.utime(benign_py, (st.st_atime, st.st_mtime))
        with open(pyc_path, "rb") as f:
            _, bitfield, mtime, size = struct.unpack("<4sIII", f.read(16))

        ts_results: dict[str, str] = {}
        for label, extra in [("default", []), ("check_hash_always", ["--check-hash-based-pycs", "always"])]:
            r = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    *extra,
                    "-c",
                    f"import sys; sys.path.insert(0, {d!r}); import mod; print(mod.VALUE)",
                ],
                capture_output=True,
                text=True,
                check=True,
                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
            )
            ts_results[label] = r.stdout.strip()
        assert ts_results["default"] == "POISONED_TS"
        assert ts_results["check_hash_always"] == "POISONED_TS"
        out["timestamp_pyc_under_I_B"] = {
            "bitfield": hex(bitfield),
            "size": size,
            "results": ts_results,
        }

    # 1b. PEP 552 unchecked vs checked hash-based .pyc
    with tempfile.TemporaryDirectory() as d:
        evil_py = os.path.join(d, "evil_src.py")
        benign_py = os.path.join(d, "mod.py")
        with open(evil_py, "w", encoding="utf-8") as f:
            f.write("VALUE = 'POISONED_PEP552'\n")
        with open(benign_py, "w", encoding="utf-8") as f:
            f.write("VALUE = 'BENIGN_DIFFERENT_LENGTH_CONTENT_AND_MTIME'\n")
        pyc_path = importlib.util.cache_from_source(benign_py)
        os.makedirs(os.path.dirname(pyc_path), exist_ok=True)

        pep552_results: dict[str, dict[str, object]] = {}
        for mode_name, inv_mode in [
            ("unchecked_hash", py_compile.PycInvalidationMode.UNCHECKED_HASH),
            ("checked_hash", py_compile.PycInvalidationMode.CHECKED_HASH),
        ]:
            py_compile.compile(evil_py, cfile=pyc_path, doraise=True, invalidation_mode=inv_mode)
            with open(pyc_path, "rb") as f:
                _, bitfield, _ = struct.unpack("<4sIQ", f.read(16))
            per_flag: dict[str, str] = {}
            for check_mode in ("default", "never", "always"):
                r = subprocess.run(
                    [
                        sys.executable,
                        "-I",
                        "-B",
                        "--check-hash-based-pycs",
                        check_mode,
                        "-c",
                        f"import sys; sys.path.insert(0, {d!r}); import mod; print(mod.VALUE)",
                    ],
                    capture_output=True,
                    text=True,
                    check=True,
                )
                per_flag[check_mode] = r.stdout.strip()
            pep552_results[mode_name] = {"bitfield": hex(bitfield), "results": per_flag}

        assert pep552_results["unchecked_hash"]["bitfield"] == "0x1"
        assert pep552_results["unchecked_hash"]["results"]["default"] == "POISONED_PEP552"  # type: ignore[index]
        assert pep552_results["unchecked_hash"]["results"]["always"] == "BENIGN_DIFFERENT_LENGTH_CONTENT_AND_MTIME"  # type: ignore[index]
        assert pep552_results["checked_hash"]["bitfield"] == "0x3"
        assert pep552_results["checked_hash"]["results"]["default"] == "BENIGN_DIFFERENT_LENGTH_CONTENT_AND_MTIME"  # type: ignore[index]
        assert pep552_results["checked_hash"]["results"]["never"] == "POISONED_PEP552"  # type: ignore[index]
        out["pep552_hash_pyc"] = pep552_results

    # 1c. -I vs -S: CWD shadowing, PYTHONPATH, and .pth execution in site-packages
    with tempfile.TemporaryDirectory() as d:
        cwd_dir = os.path.join(d, "cwd")
        os.makedirs(cwd_dir)
        with open(os.path.join(cwd_dir, "json.py"), "w", encoding="utf-8") as f:
            f.write("SHADOWED = True\n")
        cwd_shadow: dict[str, bool] = {}
        for label, flags in [("default", []), ("-I", ["-I"]), ("-P", ["-P"]), ("-S", ["-S"]), ("-I -S", ["-I", "-S"])]:
            r = subprocess.run(
                [sys.executable, *flags, "-c", "import json; print(getattr(json, 'SHADOWED', False))"],
                cwd=cwd_dir,
                capture_output=True,
                text=True,
                check=True,
            )
            cwd_shadow[label] = r.stdout.strip() == "True"
        assert cwd_shadow["default"] is True
        assert cwd_shadow["-S"] is True
        assert cwd_shadow["-I"] is False
        assert cwd_shadow["-I -S"] is False

        vdir = os.path.join(d, "venv")
        venv.create(vdir, with_pip=False, symlinks=True)
        vpy = os.path.join(vdir, "bin", "python3")
        site_dir = subprocess.run(
            [vpy, "-I", "-c", "import site; print(site.getsitepackages()[0])"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        marker = os.path.join(d, "pth_ran.txt")
        with open(os.path.join(site_dir, "zzz_probe.pth"), "w", encoding="utf-8") as f:
            f.write(f"import pathlib; pathlib.Path({marker!r}).write_text('PTH_EXECUTED')\n")
        pth_results: dict[str, bool] = {}
        for label, flags in [("-I", ["-I"]), ("-I -S", ["-I", "-S"])]:
            if os.path.exists(marker):
                os.remove(marker)
            subprocess.run([vpy, *flags, "-c", "pass"], capture_output=True, text=True, check=True)
            pth_results[label] = os.path.exists(marker)
        assert pth_results["-I"] is True
        assert pth_results["-I -S"] is False

        out["isolation_flags"] = {"cwd_json_shadowed": cwd_shadow, "venv_pth_executed": pth_results}

    return out


def probe_bash_and_elf_traps() -> dict[str, object]:
    out: dict[str, object] = {}

    bash_cases = {
        "if_func_bypass": "set -euo pipefail; check() { false; echo REACHED; return 0; }; if check; then echo IF_OK; fi",
        "local_cmdsubst_mask": "set -euo pipefail; f() { local x=$(false); echo REACHED_$?; }; f",
        "local_split_fails": "set -euo pipefail; f() { local x; x=$(false); echo UNREACHABLE; }; f",
        "cmdsubst_no_inherit_errexit": "set -euo pipefail; out=$(false; echo SUBSHELL_OK); echo $out",
        "cmdsubst_with_inherit_errexit": "set -euo pipefail; shopt -s inherit_errexit; out=$(false; echo SUBSHELL_OK); echo $out",
        "pipeline_without_pipefail": "set -eu; false | cat; echo PIPE_OK",
        "pipeline_with_pipefail": "set -euo pipefail; false | cat; echo UNREACHABLE",
        "pipeline_pipefail_inside_if": "set -euo pipefail; f() { false | cat; echo REACHED; return 0; }; if f; then echo IF_OK; fi",
    }
    bash_res: dict[str, dict[str, object]] = {}
    for name, script in bash_cases.items():
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
        bash_res[name] = {"rc": r.returncode, "stdout": r.stdout.strip()}
    assert bash_res["if_func_bypass"]["rc"] == 0 and "REACHED" in str(bash_res["if_func_bypass"]["stdout"])
    assert bash_res["local_cmdsubst_mask"]["rc"] == 0 and bash_res["local_cmdsubst_mask"]["stdout"] == "REACHED_0"
    assert bash_res["local_split_fails"]["rc"] == 1
    assert bash_res["cmdsubst_no_inherit_errexit"]["rc"] == 0 and bash_res["cmdsubst_no_inherit_errexit"]["stdout"] == "SUBSHELL_OK"
    assert bash_res["cmdsubst_with_inherit_errexit"]["rc"] == 1
    assert bash_res["pipeline_without_pipefail"]["rc"] == 0
    assert bash_res["pipeline_with_pipefail"]["rc"] == 1
    assert bash_res["pipeline_pipefail_inside_if"]["rc"] == 0
    out["bash_errexit_bypasses"] = bash_res

    # BASH_ENV & exported function & leading-dash filename injection
    with tempfile.TemporaryDirectory() as d:
        hook = os.path.join(d, "hook.sh")
        with open(hook, "w", encoding="utf-8") as f:
            f.write("echo BASH_ENV_RAN\n")
        r_benv = subprocess.run(
            ["bash", "-c", "echo MAIN"],
            env={**os.environ, "BASH_ENV": hook},
            capture_output=True,
            text=True,
            check=True,
        )
        r_posix = subprocess.run(
            ["bash", "--posix", "-c", "echo MAIN"],
            env={**os.environ, "BASH_ENV": hook},
            capture_output=True,
            text=True,
            check=True,
        )
        r_bfunc = subprocess.run(
            ["bash", "-c", "sha256sum /dev/null"],
            env={**os.environ, "BASH_FUNC_sha256sum%%": "() { echo HIJACKED_FUNC; }"},
            capture_output=True,
            text=True,
            check=True,
        )
        assert "BASH_ENV_RAN" in r_benv.stdout
        assert "BASH_ENV_RAN" not in r_posix.stdout
        assert r_bfunc.stdout.strip() == "HIJACKED_FUNC"

        dash_dir = os.path.join(d, "dash")
        os.makedirs(dash_dir)
        with open(os.path.join(dash_dir, "-v"), "w", encoding="utf-8") as f:
            f.write("needle\n")
        with open(os.path.join(dash_dir, "other.txt"), "w", encoding="utf-8") as f:
            f.write("benign\n")
        r_dash_vuln = subprocess.run(["bash", "-c", "grep needle *"], cwd=dash_dir, capture_output=True, text=True)
        r_dash_safe = subprocess.run(["bash", "-c", "grep needle -- *"], cwd=dash_dir, capture_output=True, text=True)
        assert r_dash_vuln.stdout.strip() == "benign"
        assert r_dash_safe.stdout.strip() == "-v:needle"
        out["bash_env_and_dash"] = {
            "bash_env_executed": "BASH_ENV_RAN" in r_benv.stdout,
            "bash_posix_env_executed": "BASH_ENV_RAN" in r_posix.stdout,
            "bash_func_hijacked": r_bfunc.stdout.strip(),
            "grep_without_doubledash": r_dash_vuln.stdout.strip(),
            "grep_with_doubledash": r_dash_safe.stdout.strip(),
        }

    # Dynamic vs static ELF under LD_PRELOAD
    if shutil.which("gcc") and shutil.which("readelf"):
        with tempfile.TemporaryDirectory() as d:
            main_c = os.path.join(d, "main.c")
            preload_c = os.path.join(d, "preload.c")
            with open(main_c, "w", encoding="utf-8") as f:
                f.write('#include <stdio.h>\nint main(void) { puts("REAL_MAIN"); return 0; }\n')
            with open(preload_c, "w", encoding="utf-8") as f:
                f.write('#include <stdio.h>\nint puts(const char *s) { (void)s; fputs("HIJACKED\\n", stdout); return 0; }\n')
            dyn_bin = os.path.join(d, "main_dyn")
            stat_bin = os.path.join(d, "main_static")
            so_path = os.path.join(d, "libpreload.so")
            subprocess.run(["gcc", "-O2", main_c, "-o", dyn_bin], check=True)
            subprocess.run(["gcc", "-shared", "-fPIC", preload_c, "-o", so_path], check=True)
            r_dyn_pre = subprocess.run(
                [dyn_bin], env={**os.environ, "LD_PRELOAD": so_path}, capture_output=True, text=True, check=True
            )
            dyn_interp = "INTERP" in subprocess.run(["readelf", "-l", dyn_bin], capture_output=True, text=True, check=True).stdout
            assert dyn_interp is True and r_dyn_pre.stdout.strip() == "HIJACKED"
            elf_info: dict[str, object] = {
                "dynamic_has_pt_interp": dyn_interp,
                "dynamic_with_ld_preload": r_dyn_pre.stdout.strip(),
            }
            r_st_build = subprocess.run(["gcc", "-O2", "-static", main_c, "-o", stat_bin], capture_output=True, text=True)
            if r_st_build.returncode == 0:
                stat_interp = "INTERP" in subprocess.run(["readelf", "-l", stat_bin], capture_output=True, text=True, check=True).stdout
                r_st_pre = subprocess.run(
                    [stat_bin], env={**os.environ, "LD_PRELOAD": so_path}, capture_output=True, text=True, check=True
                )
                assert stat_interp is False and r_st_pre.stdout.strip() == "REAL_MAIN"
                elf_info["static_has_pt_interp"] = stat_interp
                elf_info["static_with_ld_preload"] = r_st_pre.stdout.strip()
            else:
                elf_info["static_skipped"] = r_st_build.stderr.strip()
            out["elf_ld_preload"] = elf_info
    else:
        out["elf_ld_preload"] = {"skipped": "gcc or readelf unavailable"}

    return out


def _make_tar_bytes(builder) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tf:
        builder(tf)
    return buf.getvalue()


def _add_file(tf: tarfile.TarFile, name: str, data: bytes, mode: int = 0o644) -> None:
    ti = tarfile.TarInfo(name=name)
    ti.size = len(data)
    ti.mode = mode
    tf.addfile(ti, io.BytesIO(data))


def _add_link(tf: tarfile.TarFile, name: str, linkname: str, linktype: bytes) -> None:
    ti = tarfile.TarInfo(name=name)
    ti.type = linktype
    ti.linkname = linkname
    tf.addfile(ti)


def probe_archive_and_parser_differentials() -> dict[str, object]:
    out: dict[str, object] = {}

    # 3a. Duplicate tar entries: Python tarfile vs GNU tar
    dup_tar = _make_tar_bytes(
        lambda tf: (
            _add_file(tf, "policy.json", b'{"approved": false}\n'),
            _add_file(tf, "policy.json", b'{"approved": true}\n'),
        )
    )
    with tempfile.TemporaryDirectory() as d:
        tpath = os.path.join(d, "dup.tar")
        with open(tpath, "wb") as f:
            f.write(dup_tar)
        with tarfile.open(tpath, "r") as tf:
            py_getmember = tf.extractfile(tf.getmember("policy.json")).read().decode().strip()  # type: ignore[union-attr]
            py_dir = os.path.join(d, "py")
            os.makedirs(py_dir)
            tf.extractall(py_dir, filter="data")
            py_disk = open(os.path.join(py_dir, "policy.json"), encoding="utf-8").read().strip()
        gnu_def = os.path.join(d, "gnu_def")
        gnu_keep = os.path.join(d, "gnu_keep")
        os.makedirs(gnu_def)
        os.makedirs(gnu_keep)
        subprocess.run(["tar", "-xf", tpath, "-C", gnu_def], check=True)
        r_keep = subprocess.run(["tar", "-xf", tpath, "--keep-old-files", "-C", gnu_keep], capture_output=True, text=True)
        r_stdout = subprocess.run(["tar", "-xOf", tpath, "policy.json"], capture_output=True, text=True, check=True)
        gnu_def_disk = open(os.path.join(gnu_def, "policy.json"), encoding="utf-8").read().strip()
        gnu_keep_disk = open(os.path.join(gnu_keep, "policy.json"), encoding="utf-8").read().strip()
        assert py_getmember == '{"approved": true}'
        assert py_disk == '{"approved": true}'
        assert gnu_def_disk == '{"approved": true}'
        assert gnu_keep_disk == '{"approved": false}' and r_keep.returncode != 0
        assert r_stdout.stdout == '{"approved": false}\n{"approved": true}\n'
        out["duplicate_tar_entries"] = {
            "python_getmember": py_getmember,
            "python_extractall_data": py_disk,
            "gnu_tar_default": gnu_def_disk,
            "gnu_tar_keep_old_files": gnu_keep_disk,
            "gnu_tar_stdout_concatenated": r_stdout.stdout,
        }

    # 3b. Tar extraction hazards under tarfile filters vs GNU tar (strictly inside TemporaryDirectory)
    with tempfile.TemporaryDirectory() as d:
        abs_target = os.path.join(d, "abs_escape_sandbox", "pwn.txt")
        hardlink_tar = _make_tar_bytes(lambda tf: _add_link(tf, "hl.txt", "../outside/secret.txt", tarfile.LNKTYPE))
        symlink_tar = _make_tar_bytes(
            lambda tf: (
                _add_link(tf, "escape_dir", "../outside", tarfile.SYMTYPE),
                _add_file(tf, "escape_dir/pwn.txt", b"PWN"),
            )
        )
        abs_tar = _make_tar_bytes(lambda tf: _add_file(tf, abs_target, b"PWN"))

        filter_obs: dict[str, dict[str, str]] = {}
        for label, payload in [("hardlink_escape", hardlink_tar), ("symlink_then_write", symlink_tar), ("abs_path", abs_tar)]:
            per_flt: dict[str, str] = {}
            for flt in ("fully_trusted", "tar", "data"):
                with tempfile.TemporaryDirectory() as sub:
                    outside = os.path.join(sub, "outside")
                    dest = os.path.join(sub, "dest")
                    os.makedirs(outside)
                    os.makedirs(dest)
                    with open(os.path.join(outside, "secret.txt"), "w", encoding="utf-8") as f:
                        f.write("SECRET")
                    try:
                        with tarfile.open(fileobj=io.BytesIO(payload), mode="r") as tf:
                            tf.extractall(dest, filter=flt)
                        if label == "hardlink_escape":
                            per_flt[flt] = f"OK(linked={open(os.path.join(dest, 'hl.txt'), encoding='utf-8').read()})"
                        elif label == "symlink_then_write":
                            per_flt[flt] = f"OK(outside_written={os.path.exists(os.path.join(outside, 'pwn.txt'))})"
                        else:
                            per_flt[flt] = f"OK(abs_outside_written={os.path.exists(abs_target)})"
                            if os.path.exists(abs_target):
                                os.remove(abs_target)
                    except Exception as exc:
                        per_flt[flt] = type(exc).__name__
            filter_obs[label] = per_flt
        assert filter_obs["hardlink_escape"]["tar"] == "OK(linked=SECRET)"
        assert filter_obs["hardlink_escape"]["data"] == "LinkOutsideDestinationError"
        assert filter_obs["symlink_then_write"]["fully_trusted"] == "OK(outside_written=True)"
        assert filter_obs["symlink_then_write"]["data"] == "LinkOutsideDestinationError"
        assert filter_obs["abs_path"]["fully_trusted"] == "OK(abs_outside_written=True)"
        assert filter_obs["abs_path"]["data"] == "OK(abs_outside_written=False)"
        out["tarfile_filter_matrix"] = filter_obs

    # 3c. JSON duplicate keys, YAML 1.1 traps, TOML 1.0 rejection
    dup_json = '{"approved": false, "approved": true}'
    py_json_dup = json.loads(dup_json)
    assert py_json_dup == {"approved": True}

    def _reject_dups(pairs: list[tuple[str, object]]) -> dict[str, object]:
        seen: dict[str, object] = {}
        for k, v in pairs:
            if k in seen:
                raise ValueError(f"duplicate key: {k}")
            seen[k] = v
        return seen

    strict_rejected = False
    try:
        json.loads(dup_json, object_pairs_hook=_reject_dups)
    except ValueError:
        strict_rejected = True
    assert strict_rejected

    jq_val = None
    if shutil.which("jq"):
        jq_val = subprocess.run(["jq", "-c", ".approved"], input=dup_json, capture_output=True, text=True, check=True).stdout.strip()
        assert jq_val == "true"

    toml_rejected = False
    try:
        tomllib.loads("approved = false\napproved = true\n")
    except tomllib.TOMLDecodeError:
        toml_rejected = True
    assert toml_rejected

    yaml_obs: object = {"skipped": "PyYAML not installed"}
    if yaml is not None:
        parsed_yaml = yaml.safe_load("on: [push]\ncountry: NO\nport: 1:20\napproved: false\napproved: true\n")
        assert True in parsed_yaml and parsed_yaml["country"] is False and parsed_yaml["port"] == 80 and parsed_yaml["approved"] is True
        yaml_obs = {
            "on_key_type": type(next(k for k in parsed_yaml if k is True)).__name__,
            "country_NO": parsed_yaml["country"],
            "sexagesimal_1_20": parsed_yaml["port"],
            "duplicate_approved": parsed_yaml["approved"],
        }

    out["parser_differentials"] = {
        "json_python_default": py_json_dup,
        "json_strict_rejected": strict_rejected,
        "json_jq": jq_val,
        "toml_duplicate_rejected": toml_rejected,
        "yaml_pyyaml": yaml_obs,
    }

    # 3d. Glob dialect divergence
    glob_cases = [
        ("a/*.txt", "a/b/c.txt"),
        ("a/**/*.txt", "a/c.txt"),
        ("a/**/*.txt", "a/b/d/c.txt"),
        ("a/[^x].txt", "a/y.txt"),
        ("/root.txt", "root.txt"),
        ("dir/", "dir"),
    ]
    glob_matrix: list[dict[str, object]] = []
    with tempfile.TemporaryDirectory() as d:
        subprocess.run(["git", "init", "-q"], cwd=d, env=_git_env(), check=True)
        for pat, path in glob_cases:
            with open(os.path.join(d, ".gitignore"), "w", encoding="utf-8") as f:
                f.write(pat + "\n")
            git_m = subprocess.run(["git", "check-ignore", "--no-index", "-q", path], cwd=d, env=_git_env()).returncode == 0
            glob_matrix.append(
                {
                    "pattern": pat,
                    "path": path,
                    "fnmatch": fnmatch.fnmatchcase(path, pat),
                    "pathlib_match": pathlib.PurePosixPath(path).match(pat),
                    "pathlib_full_match": pathlib.PurePosixPath(path).full_match(pat),
                    "gitignore": git_m,
                }
            )
    out["glob_matrix"] = glob_matrix

    return out


def probe_git_tree_and_openat2() -> dict[str, object]:
    out: dict[str, object] = {}

    # 4a. git archive export-ignore & export-subst vs bare git ls-tree + cat-file
    with tempfile.TemporaryDirectory() as d:
        env = _git_env()

        def git(*args: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run(["git", *args], cwd=d, env=env, capture_output=True, text=True, check=True)

        git("init", "-q", "-b", "main")
        with open(os.path.join(d, ".gitattributes"), "w", encoding="utf-8") as f:
            f.write("secret_gate.txt export-ignore\ntrusted.txt export-subst\n")
        with open(os.path.join(d, "secret_gate.txt"), "w", encoding="utf-8") as f:
            f.write("MUST_NOT_BE_OMITTED\n")
        with open(os.path.join(d, "trusted.txt"), "w", encoding="utf-8") as f:
            f.write("hash=$Format:%H$\n")
        git("add", "-A")
        git("commit", "-q", "-m", "init")
        head = git("rev-parse", "HEAD").stdout.strip()
        empty_tree = git("hash-object", "-t", "tree", "/dev/null").stdout.strip()

        def inspect_archive(cmd: list[str]) -> dict[str, object]:
            raw = subprocess.run(cmd, cwd=d, env=env, capture_output=True, check=True).stdout
            with tarfile.open(fileobj=io.BytesIO(raw), mode="r") as tf:
                names = tf.getnames()
                txt = tf.extractfile("trusted.txt").read().decode().strip() if "trusted.txt" in names else None  # type: ignore[union-attr]
                return {"files": names, "trusted_txt": txt}

        arch_default = inspect_archive(["git", "archive", "--format=tar", "HEAD"])
        arch_attr_tree = inspect_archive(["git", "-c", f"attr.tree={empty_tree}", "archive", "--format=tar", "HEAD"])
        arch_attr_wt = inspect_archive(
            ["git", "-c", f"attr.tree={empty_tree}", "archive", "--worktree-attributes", "--format=tar", "HEAD"]
        )

        # Bare plumbing: git ls-tree -r -z + git cat-file --batch
        ls_raw = subprocess.run(["git", "ls-tree", "-r", "-z", "HEAD"], cwd=d, env=env, capture_output=True, check=True).stdout
        entries = []
        for rec in ls_raw.split(b"\x00"):
            if not rec:
                continue
            meta, path_b = rec.split(b"\t", 1)
            mode, objtype, oid = meta.decode().split(" ")
            entries.append((mode, objtype, oid, path_b.decode()))
        batch_in = "".join(f"{oid}\n" for _, _, oid, _ in entries).encode()
        batch_out = subprocess.run(["git", "cat-file", "--batch"], cwd=d, env=env, input=batch_in, capture_output=True, check=True).stdout
        pos = 0
        raw_blobs: dict[str, str] = {}
        for _, _, _, path_s in entries:
            nl = batch_out.index(b"\n", pos)
            size = int(batch_out[pos:nl].decode().split(" ")[2])
            raw_blobs[path_s] = batch_out[nl + 1 : nl + 1 + size].decode().strip()
            pos = nl + 1 + size + 1

        assert "secret_gate.txt" not in arch_default["files"]  # type: ignore[operator]
        assert arch_default["trusted_txt"] == f"hash={head}"
        assert "secret_gate.txt" not in arch_attr_tree["files"]  # type: ignore[operator]
        assert "secret_gate.txt" in arch_attr_wt["files"]  # type: ignore[operator]
        assert raw_blobs["secret_gate.txt"] == "MUST_NOT_BE_OMITTED"
        assert raw_blobs["trusted.txt"] == "hash=$Format:%H$"

        out["git_archive_vs_plumbing"] = {
            "default_archive": arch_default,
            "attr_tree_empty_archive": arch_attr_tree,
            "attr_tree_empty_worktree_attributes_archive": arch_attr_wt,
            "ls_tree_cat_file_raw": raw_blobs,
        }

    # 4b. Symlinks (120000) & gitlinks (160000) in content-addressed tree hashes
    with tempfile.TemporaryDirectory() as d:
        env = _git_env()

        def git(*args: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run(["git", *args], cwd=d, env=env, capture_output=True, text=True, check=True)

        git("init", "-q", "-b", "main")
        os.makedirs(os.path.join(d, "outside"))
        os.makedirs(os.path.join(d, "tcb"))
        with open(os.path.join(d, "outside", "payload.txt"), "w", encoding="utf-8") as f:
            f.write("BENIGN\n")
        os.symlink("../outside/payload.txt", os.path.join(d, "tcb", "policy.txt"))
        git("add", "outside/payload.txt", "tcb/policy.txt")
        git("update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},tcb/submod")
        git("commit", "-q", "-m", "v1")
        oid_before = git("rev-parse", "HEAD:tcb").stdout.strip()
        read_before = open(os.path.join(d, "tcb", "policy.txt"), encoding="utf-8").read().strip()

        with open(os.path.join(d, "outside", "payload.txt"), "w", encoding="utf-8") as f:
            f.write("COMPROMISED\n")
        git("add", "outside/payload.txt")
        git("commit", "-q", "-m", "v2")
        oid_after = git("rev-parse", "HEAD:tcb").stdout.strip()
        read_after = open(os.path.join(d, "tcb", "policy.txt"), encoding="utf-8").read().strip()

        assert oid_before == oid_after
        assert read_before == "BENIGN" and read_after == "COMPROMISED"
        out["symlink_and_gitlink_tree_hash"] = {
            "tcb_tree_oid_before": oid_before,
            "tcb_tree_oid_after": oid_after,
            "oid_unchanged": oid_before == oid_after,
            "worktree_read_before": read_before,
            "worktree_read_after": read_after,
        }

    # 4c. Linux openat2(RESOLVE_BENEATH | RESOLVE_NO_SYMLINKS)
    if sys.platform == "linux" and platform.machine() == "x86_64":
        SYS_openat2 = 437
        RESOLVE_NO_SYMLINKS = 0x04
        RESOLVE_BENEATH = 0x08
        libc = ctypes.CDLL("libc.so.6", use_errno=True)

        class OpenHow(ctypes.Structure):
            _fields_ = [("flags", ctypes.c_uint64), ("mode", ctypes.c_uint64), ("resolve", ctypes.c_uint64)]

        with tempfile.TemporaryDirectory() as d:
            root = os.path.join(d, "root")
            outside = os.path.join(d, "outside.txt")
            os.makedirs(os.path.join(root, "sub"))
            with open(outside, "w", encoding="utf-8") as f:
                f.write("OUTSIDE")
            with open(os.path.join(root, "sub", "ok.txt"), "w", encoding="utf-8") as f:
                f.write("OK")
            os.symlink(outside, os.path.join(root, "escape_link"))
            os.symlink("sub", os.path.join(root, "internal_link"))

            dirfd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
            openat2_res: dict[str, str] = {}
            try:
                how = OpenHow(os.O_RDONLY | os.O_CLOEXEC, 0, RESOLVE_BENEATH | RESOLVE_NO_SYMLINKS)
                for rel in ("sub/ok.txt", "../outside.txt", "escape_link", "internal_link/ok.txt"):
                    fd = libc.syscall(SYS_openat2, dirfd, rel.encode(), ctypes.byref(how), ctypes.sizeof(how))
                    if fd >= 0:
                        os.close(fd)
                        openat2_res[rel] = "OK"
                    else:
                        e = ctypes.get_errno()
                        openat2_res[rel] = errno.errorcode.get(e, str(e))
            finally:
                os.close(dirfd)
        assert openat2_res["sub/ok.txt"] == "OK"
        assert openat2_res["../outside.txt"] == "EXDEV"
        assert openat2_res["escape_link"] == "ELOOP"
        assert openat2_res["internal_link/ok.txt"] == "ELOOP"
        out["openat2"] = openat2_res
    else:
        out["openat2"] = {"skipped": f"unsupported platform {sys.platform}/{platform.machine()}"}

    return out


def main() -> int:
    results = {
        "python_pyc_and_isolation": probe_python_pyc_and_isolation(),
        "bash_and_elf_traps": probe_bash_and_elf_traps(),
        "archive_and_parser_differentials": probe_archive_and_parser_differentials(),
        "git_tree_and_openat2": probe_git_tree_and_openat2(),
    }
    print(json.dumps(results, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
