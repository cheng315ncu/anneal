#!/usr/bin/env python3
"""Portable revalidation harness for:
  1. Uncached cold scratch builds of `support/zero_dep_verifier` (~875 LOC, 0 deps).
  2. Cold `lake --no-cache build` and `leanexport` (NDJSON v3.1.0) on `support/lean_probe`.
  3. Multi-kernel checking latency (`nanoda_bin`, `con-ron`, `leanchecker --from-export`,
     `leanchecker-paranoid --from-export`, `lean4lean --import`, `zero_dep_verifier`).
  4. Seven adversarial NDJSON tamper-rejection checks against `zero_dep_verifier`.

Requires `cargo`, `lake`, `lean`, `leanexport`, and whichever Lean v4.35+ bundled
checkers are installed on `PATH` (typically `<lean-v4.35-sysroot>/bin`).
All build outputs are placed in an ephemeral `tempfile.TemporaryDirectory()`.
"""

from __future__ import annotations

import gzip
import json
import os
import pathlib
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

SUPPORT_DIR = pathlib.Path(__file__).resolve().parent

KERNEL_PRIMS = [
    "Nat.add", "Nat.sub", "Nat.mul", "Nat.pow", "Nat.gcd", "Nat.div", "Nat.mod",
    "Nat.beq", "Nat.ble", "Nat.land", "Nat.lor", "Nat.xor", "Nat.shiftLeft", "Nat.shiftRight",
    "String.ofList", "Char.ofNat", "List", "eagerReduce",
]


def bench_cmd(label: str, cmd: list[str], cwd: pathlib.Path, env: dict[str, str], trials: int = 3) -> float | None:
    times: list[float] = []
    last_out = ""
    for _ in range(trials):
        t0 = time.perf_counter()
        proc = subprocess.run(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if proc.returncode != 0:
            print(f"SKIP/FAIL {label}: rc={proc.returncode} stderr={proc.stderr.decode(errors='replace')[:200]}")
            return None
        last_out = proc.stdout.decode(errors="replace").strip()
        times.append(time.perf_counter() - t0)
    med_ms = statistics.median(times) * 1000.0
    print(f"{label:38s}: median={med_ms:7.1f} ms  min={min(times)*1000:7.1f} ms  max={max(times)*1000:7.1f} ms  {last_out[:80]}")
    return med_ms


def run_tamper_suite(zd_bin: pathlib.Path, spec_nd: pathlib.Path, proof_nd: pathlib.Path) -> None:
    orig_lines = proof_nd.read_text().splitlines()
    names_map: dict[int, str] = {0: ""}
    for ln in orig_lines:
        o = json.loads(ln)
        if "in" in o:
            if "str" in o:
                pre = names_map[o["str"]["pre"]]
                names_map[o["in"]] = o["str"]["str"] if not pre else f"{pre}.{o['str']['str']}"
            elif "num" in o:
                pre = names_map[o["num"]["pre"]]
                names_map[o["in"]] = str(o["num"]["i"]) if not pre else f"{pre}.{o['num']['i']}"
    rev = {v: k for k, v in names_map.items()}

    def t1_axiom_spoof(lines: list[str]) -> list[str]:
        return [
            json.dumps({"axiom": {"name": o["thm"]["name"], "levelParams": o["thm"]["levelParams"], "type": o["thm"]["type"], "isUnsafe": False}})
            if "thm" in (o := json.loads(ln)) and o["thm"]["name"] == rev["Expected.verified"] else ln
            for ln in lines
        ]

    def t2_spec_redef(lines: list[str]) -> list[str]:
        true_ie = next(
            o["ie"] for ln in lines
            if "ie" in (o := json.loads(ln)) and "const" in o and o["const"]["name"] == rev["True"]
        )
        out = []
        for ln in lines:
            o = json.loads(ln)
            if "def" in o and o["def"]["name"] == rev["SpecBase.Claim"]:
                o["def"]["value"] = true_ie
                out.append(json.dumps(o))
            else:
                out.append(ln)
        return out

    def t3_level_params(lines: list[str]) -> list[str]:
        any_name = next(idx for idx, n in names_map.items() if n and "." not in n)
        out = []
        for ln in lines:
            o = json.loads(ln)
            if "thm" in o and o["thm"]["name"] == rev["Expected.verified"]:
                o["thm"]["levelParams"] = [any_name]
                out.append(json.dumps(o))
            else:
                out.append(ln)
        return out

    def t4_type_mismatch(lines: list[str]) -> list[str]:
        out = []
        for ln in lines:
            o = json.loads(ln)
            if "thm" in o and o["thm"]["name"] == rev["Expected.verified"]:
                o["thm"]["type"] = o["thm"]["value"]
                out.append(json.dumps(o))
            else:
                out.append(ln)
        return out

    def t5_unpermitted_axiom(lines: list[str]) -> list[str]:
        ax_in = max(names_map) + 1
        ax_ie = max(json.loads(l).get("ie", 0) for l in lines) + 1
        out, done = [], False
        for ln in lines:
            o = json.loads(ln)
            if "thm" in o and o["thm"]["name"] == rev["Helpers.run_valid"] and not done:
                out.append(json.dumps({"in": ax_in, "str": {"pre": 0, "str": "EvilAx"}}))
                out.append(json.dumps({"ie": ax_ie, "const": {"name": ax_in, "us": []}}))
                out.append(json.dumps({"axiom": {"name": ax_in, "levelParams": [], "type": o["thm"]["type"], "isUnsafe": False}}))
                o["thm"]["value"] = ax_ie
                out.append(json.dumps(o))
                done = True
            else:
                out.append(ln)
        return out

    def t6_hidden_axiom_in_opaque(lines: list[str]) -> list[str]:
        ax_in = max(names_map) + 1
        op_in = ax_in + 1
        ax_ie = max(json.loads(l).get("ie", 0) for l in lines) + 1
        op_ie = ax_ie + 1
        out, done = [], False
        for ln in lines:
            o = json.loads(ln)
            if "thm" in o and o["thm"]["name"] == rev["Helpers.run_valid"] and not done:
                out.append(json.dumps({"in": ax_in, "str": {"pre": 0, "str": "HiddenAx"}}))
                out.append(json.dumps({"in": op_in, "str": {"pre": 0, "str": "OpaqueShield"}}))
                out.append(json.dumps({"ie": ax_ie, "const": {"name": ax_in, "us": []}}))
                out.append(json.dumps({"ie": op_ie, "const": {"name": op_in, "us": []}}))
                out.append(json.dumps({"axiom": {"name": ax_in, "levelParams": [], "type": o["thm"]["type"], "isUnsafe": False}}))
                out.append(json.dumps({"opaque": {"name": op_in, "levelParams": [], "type": o["thm"]["type"], "value": ax_ie, "isUnsafe": False}}))
                o["thm"]["value"] = op_ie
                out.append(json.dumps(o))
                done = True
            else:
                out.append(ln)
        return out

    def t7_primitive_redef(lines: list[str]) -> list[str]:
        out = []
        for ln in lines:
            o = json.loads(ln)
            if "def" in o and o["def"]["name"] == rev["Nat.gcd"]:
                o["def"]["value"] = o["def"]["type"]
                out.append(json.dumps(o))
            else:
                out.append(ln)
        return out

    cases = [
        ("T1_target_axiomInfo_spoof", t1_axiom_spoof),
        ("T2_spec_def_redefinition", t2_spec_redef),
        ("T3_levelParams_mismatch", t3_level_params),
        ("T4_syntactic_type_mismatch", t4_type_mismatch),
        ("T5_unpermitted_helper_axiom", t5_unpermitted_axiom),
        ("T6_hidden_axiom_in_opaque", t6_hidden_axiom_in_opaque),
        ("T7_kernel_primitive_redef", t7_primitive_redef),
    ]
    rejected = 0
    for label, fn in cases:
        with tempfile.NamedTemporaryFile("w", suffix=".ndjson", delete=False) as tf:
            tf.write("\n".join(fn(list(orig_lines))) + "\n")
            tp = tf.name
        try:
            proc = subprocess.run(
                [str(zd_bin), "--spec", str(spec_nd), "--proof", tp, "--target", "Expected.verified"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            ok_rej = proc.returncode != 0
            rejected += int(ok_rej)
            print(f"  [{label:30s}] rc={proc.returncode} {proc.stdout.decode(errors='replace').strip()}")
        finally:
            os.unlink(tp)
    assert rejected == len(cases), f"Expected {len(cases)}/{len(cases)} tamper rejections, got {rejected}"


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="lean4-pcc-reval-") as tmp:
        root = pathlib.Path(tmp)
        zd = root / "zero_dep_verifier"
        lp = root / "lean_probe"
        shutil.copytree(SUPPORT_DIR / "zero_dep_verifier", zd)
        shutil.copytree(SUPPORT_DIR / "lean_probe", lp)

        # 1. Cold uncached Rust scratch build (3 trials)
        cargo_env = os.environ.copy()
        cargo_env.pop("RUSTC_WRAPPER", None)
        cargo_env["CARGO_INCREMENTAL"] = "0"
        build_times = []
        for _ in range(3):
            shutil.rmtree(zd / "target", ignore_errors=True)
            t0 = time.perf_counter()
            subprocess.run(["cargo", "build", "--release"], cwd=zd, env=cargo_env, check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            build_times.append(time.perf_counter() - t0)
        zd_bin = zd / "target/release/zero_dep_verifier"
        print(f"zero_dep_verifier cold release (3 trials): median={statistics.median(build_times):.3f}s bin={zd_bin.stat().st_size:,} B")

        # 2. Cold Lean build + NDJSON export
        lean_env = os.environ.copy()
        lean_env["LAKE_ARTIFACT_CACHE"] = "false"
        lean_env["LAKE_CACHE_DIR"] = str(root / "empty-lake-cache")
        pathlib.Path(lean_env["LAKE_CACHE_DIR"]).mkdir()

        t0 = time.perf_counter()
        subprocess.run(["lake", "--no-cache", "build", "SpecBase", "Expected", "Helpers", "Proof"],
                       cwd=lp, env=lean_env, check=True)
        print(f"Cold lake --no-cache build (4 mods)   : {time.perf_counter()-t0:.3f}s")

        lean_path = subprocess.check_output(["lake", "env", "printenv", "LEAN_PATH"], cwd=lp, env=lean_env).decode().strip()
        lean_env["LEAN_PATH"] = lean_path

        spec_nd = lp / "spec.ndjson"
        proof_nd = lp / "proof.ndjson"
        for mod, outp in [("Expected", spec_nd), ("Proof", proof_nd)]:
            t0 = time.perf_counter()
            with open(outp, "wb") as f:
                subprocess.run(["leanexport", mod, "--", "Expected.verified"] + KERNEL_PRIMS,
                               cwd=lp, env=lean_env, check=True, stdout=f)
            dt = (time.perf_counter() - t0) * 1000.0
            gz = len(gzip.compress(outp.read_bytes(), compresslevel=9))
            print(f"leanexport {mod:8s} -> {outp.name:12s}: {dt:7.1f} ms  raw={outp.stat().st_size:,} B  gz={gz:,} B")

        # 3. Checkers on proof.ndjson
        if shutil.which("nanoda_bin"):
            for nthr in (1, 4):
                cfg = lp / f"nanoda_{nthr}t.json"
                cfg.write_text(json.dumps({
                    "use_stdin": False,
                    "export_file_path": str(proof_nd),
                    "permitted_axioms": ["propext", "Quot.sound", "Classical.choice"],
                    "unpermitted_axiom_hard_error": True,
                    "num_threads": nthr,
                    "nat_extension": True,
                    "string_extension": True,
                }))
                bench_cmd(f"nanoda_bin ({nthr}t)", ["nanoda_bin", str(cfg)], lp, lean_env)
        if shutil.which("con-ron"):
            bench_cmd("con-ron", ["con-ron", str(proof_nd)], lp, lean_env)
        if shutil.which("leanchecker"):
            bench_cmd("leanchecker --from-export", ["leanchecker", "--silent", "--from-export", str(proof_nd)], lp, lean_env)
        if shutil.which("leanchecker-paranoid"):
            bench_cmd("leanchecker-paranoid --from-export", ["leanchecker-paranoid", "--silent", "--from-export", str(proof_nd)], lp, lean_env)
        if shutil.which("lean4lean"):
            bench_cmd("lean4lean --import", ["lean4lean", "--import", str(proof_nd)], lp, lean_env)
        bench_cmd("zero_dep_verifier", [str(zd_bin), "--spec", str(spec_nd), "--proof", str(proof_nd), "--target", "Expected.verified"], lp, lean_env)

        # 4. Tamper suite
        print("\nAdversarial tamper suite:")
        run_tamper_suite(zd_bin, spec_nd, proof_nd)
        print("All 7/7 tamper cases rejected.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
