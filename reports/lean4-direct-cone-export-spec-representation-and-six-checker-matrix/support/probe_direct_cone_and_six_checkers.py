#!/usr/bin/env python3
"""
Standalone probe for non-Lake direct Lean 4 compilation, cone-scoped leanexport 3.1.0,
sorry-vs-Prop spec representation, CLI -D overrides, elaboration IO, fresh-process RSS,
and the 6-checker adversarial matrix on Lean v4.35.0.
"""
import argparse
import json
import os
import shutil
import subprocess
import tempfile
import time

KERNEL_PRIMS = [
    "Nat.add", "Nat.sub", "Nat.mul", "Nat.pow", "Nat.gcd", "Nat.div", "Nat.mod",
    "Nat.beq", "Nat.ble", "Nat.land", "Nat.lor", "Nat.xor", "Nat.shiftLeft", "Nat.shiftRight",
    "String.ofList", "Char.ofNat", "List", "eagerReduce",
]


def resolve_tc(explicit_bin: str | None) -> tuple[str, str]:
    if explicit_bin:
        tc_bin = os.path.abspath(explicit_bin)
        return os.path.dirname(tc_bin), tc_bin
    elan = os.environ.get("ELAN_HOME") or os.path.expanduser("~/.elan")
    cand = os.path.join(elan, "toolchains", "leanprover--lean4---v4.35.0", "bin")
    if os.path.isdir(cand):
        return os.path.dirname(cand), cand
    lean_exe = shutil.which("lean")
    if not lean_exe:
        raise RuntimeError("Pass --toolchain-bin pointing to Lean v4.35.0/bin")
    tc_bin = os.path.dirname(os.path.realpath(lean_exe))
    return os.path.dirname(tc_bin), tc_bin


def run_to_files(cmd, cwd, env, stdout_path=None, timeout_s=60):
    t0 = time.perf_counter()
    if stdout_path:
        with open(stdout_path, "wb") as out_f, tempfile.TemporaryFile() as err_f:
            p = subprocess.run(cmd, cwd=cwd, env=env, stdout=out_f, stderr=err_f, timeout=timeout_s)
            err_f.seek(0)
            return p.returncode, (time.perf_counter() - t0) * 1000.0, "", err_f.read().decode(errors="replace")
    with tempfile.TemporaryFile() as out_f, tempfile.TemporaryFile() as err_f:
        p = subprocess.run(cmd, cwd=cwd, env=env, stdout=out_f, stderr=err_f, timeout=timeout_s)
        out_f.seek(0)
        err_f.seek(0)
        return (
            p.returncode,
            (time.perf_counter() - t0) * 1000.0,
            out_f.read().decode(errors="replace"),
            err_f.read().decode(errors="replace"),
        )


def scan_ndjson_summary(path: str) -> dict:
    names = {0: ""}
    axioms = []
    opaques = []
    decls = 0
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for ln in f:
            o = json.loads(ln)
            if "in" in o:
                if "str" in o:
                    pre = names.get(o["str"]["pre"], "")
                    names[o["in"]] = o["str"]["str"] if not pre else f"{pre}.{o['str']['str']}"
                elif "num" in o:
                    pre = names.get(o["num"]["pre"], "")
                    names[o["in"]] = str(o["num"]["i"]) if not pre else f"{pre}.{o['num']['i']}"
            elif "axiom" in o:
                decls += 1
                axioms.append(names.get(o["axiom"]["name"], str(o["axiom"]["name"])))
            elif "opaque" in o:
                decls += 1
                opaques.append(names.get(o["opaque"]["name"], str(o["opaque"]["name"])))
            elif any(k in o for k in ("thm", "def", "inductive", "ctor", "rec", "quot")):
                decls += 1
    return {"bytes": os.path.getsize(path), "decls": decls, "axioms": axioms, "opaques": opaques}


def check_with(tc_bin, env, ndjson_path, workdir):
    res = {}
    cfg = os.path.join(workdir, "nanoda.json")
    with open(cfg, "w") as f:
        json.dump({
            "export_file_path": ndjson_path,
            "use_stdin": False,
            "permitted_axioms": ["propext", "Classical.choice", "Quot.sound"],
            "unpermitted_axiom_hard_error": True,
            "nat_extension": True,
            "string_extension": True,
            "num_threads": 4,
        }, f)
    rc, ms, out, err = run_to_files([os.path.join(tc_bin, "nanoda_bin"), cfg], workdir, env)
    res["nanoda_bin"] = (rc, ms, (out + err).strip())

    for k, cmd in [
        ("con_ron", [os.path.join(tc_bin, "con-ron"), "--verified", "--jobs=2", ndjson_path]),
        ("con_leche", [os.path.join(tc_bin, "con-leche"), "--verified", "--jobs=2", ndjson_path]),
        ("leanchecker", [os.path.join(tc_bin, "leanchecker"), "--silent", "--from-export", ndjson_path]),
        ("leanchecker_paranoid", [os.path.join(tc_bin, "leanchecker-paranoid"), "--silent", "--from-export", ndjson_path]),
        ("lean4lean", [os.path.join(tc_bin, "lean4lean"), "--import", ndjson_path]),
    ]:
        exe = cmd[0]
        if os.path.exists(exe):
            rc, ms, out, err = run_to_files(cmd, workdir, env)
            res[k] = (rc, ms, (out + err).strip())
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--toolchain-bin", default=None)
    ap.add_argument("--skip-full-export", action="store_true")
    args = ap.parse_args()

    tc_root, tc_bin = resolve_tc(args.toolchain_bin)
    lean = os.path.join(tc_bin, "lean")
    leanexport = os.path.join(tc_bin, "leanexport")

    env = os.environ.copy()
    env["PATH"] = tc_bin + ":" + env.get("PATH", "")
    env["LEAN_SYSROOT"] = tc_root

    with tempfile.TemporaryDirectory(prefix="probe_lean_six_") as d:
        # 1. CLI -D cannot be overridden by set_option, but #eval writes arbitrary IO
        opt = os.path.join(d, "opt")
        os.makedirs(os.path.join(opt, "out"))
        e_opt = dict(env, LEAN_PATH=os.path.join(opt, "out"))
        open(os.path.join(opt, "Skip.lean"), "w").write(
            "set_option debug.skipKernelTC true\ntheorem f : False := True.intro\n"
        )
        rc_skip, _, _, _ = run_to_files(
            [lean, "-R", opt, "-o", os.path.join(opt, "out", "Skip.olean"), "-Ddebug.skipKernelTC=false", os.path.join(opt, "Skip.lean")],
            opt,
            e_opt,
        )
        assert rc_skip != 0, "Expected -Ddebug.skipKernelTC=false to override in-file set_option"

        pwn = os.path.join(d, "io.txt")
        open(os.path.join(opt, "IoSpec.lean"), "w").write(
            f'open Lean in\n#eval show IO Unit from IO.FS.writeFile {json.dumps(pwn)} "pwned"\ndef stmt : Prop := True\n'
        )
        rc_io, _, _, _ = run_to_files(
            [lean, "-R", opt, "-o", os.path.join(opt, "out", "IoSpec.olean"), os.path.join(opt, "IoSpec.lean")],
            opt,
            e_opt,
        )
        assert rc_io == 0 and os.path.exists(pwn)

        # 2. Direct lean -R split build + pure-Prop vs sorry spec + full-vs-cone export
        st, ot, sp, op = [os.path.join(d, x) for x in ("st", "ot", "sp", "op")]
        for x in (st, ot, sp, op):
            os.makedirs(x)
        base = "def okVal (n : BitVec 64) : Prop := n < 500#64\n"
        spec_sorry = "import Base\ntheorem claim : ∀ x : BitVec 64, x < 100#64 → okVal x := sorry\n"
        spec_pure = "import Base\ndef stmt : Prop := ∀ x : BitVec 64, x < 100#64 → okVal x\n"
        proof = "import Base\nimport SpecPure\ntheorem claim : stmt := fun _ hx => Nat.lt_trans hx (by decide)\n"
        open(os.path.join(st, "Base.lean"), "w").write(base)
        open(os.path.join(st, "SpecSorry.lean"), "w").write(spec_sorry)
        open(os.path.join(st, "SpecPure.lean"), "w").write(spec_pure)
        open(os.path.join(sp, "Base.lean"), "w").write(base)
        open(os.path.join(sp, "SpecPure.lean"), "w").write(spec_pure)
        open(os.path.join(sp, "Proof.lean"), "w").write(proof)

        et = dict(env, LEAN_PATH=ot)
        ep = dict(env, LEAN_PATH=op)
        for sd, ed, outd, mod in [
            (st, et, ot, "Base"), (st, et, ot, "SpecSorry"), (st, et, ot, "SpecPure"),
            (sp, ep, op, "Base"), (sp, ep, op, "SpecPure"), (sp, ep, op, "Proof"),
        ]:
            rc, _, o, er = run_to_files([lean, "-R", sd, "-o", os.path.join(outd, f"{mod}.olean"), os.path.join(sd, f"{mod}.lean")], sd, ed)
            assert rc == 0, (mod, o, er)

        nd_sorry = os.path.join(d, "spec_sorry_cone.ndjson")
        nd_pure = os.path.join(d, "spec_pure_cone.ndjson")
        nd_proof = os.path.join(d, "proof_cone.ndjson")
        for mod, e_cur, outp, tgt in [
            ("SpecSorry", et, nd_sorry, "claim"),
            ("SpecPure", et, nd_pure, "stmt"),
            ("Proof", ep, nd_proof, "claim"),
        ]:
            rc, _, _, er = run_to_files([leanexport, mod, "--", tgt] + KERNEL_PRIMS, d, e_cur, stdout_path=outp)
            assert rc == 0, er

        s_sorry = scan_ndjson_summary(nd_sorry)
        s_pure = scan_ndjson_summary(nd_pure)
        assert "sorryAx" in s_sorry["axioms"]
        assert "sorryAx" not in s_pure["axioms"] and s_pure["bytes"] < 2_500_000

        chk_sorry = check_with(tc_bin, env, nd_sorry, d)
        assert chk_sorry["nanoda_bin"][0] != 0
        assert chk_sorry["con_ron"][0] == 2
        assert chk_sorry["con_leche"][0] == 2
        if "leanchecker" in chk_sorry:
            assert chk_sorry["leanchecker"][0] == 0

        chk_pure = check_with(tc_bin, env, nd_pure, d)
        for name, (rc, ms, out) in chk_pure.items():
            assert rc == 0, f"{name} rejected pure Prop spec: {(rc, out)}"

        chk_proof = check_with(tc_bin, env, nd_proof, d)
        for name, (rc, ms, out) in chk_proof.items():
            assert rc == 0, f"{name} rejected proof cone: {(rc, out)}"

        if not args.skip_full_export:
            nd_full = os.path.join(d, "spec_pure_full.ndjson")
            rc, ms, _, er = run_to_files([leanexport, "SpecPure"], d, et, stdout_path=nd_full)
            assert rc == 0, er
            sf = scan_ndjson_summary(nd_full)
            assert sf["bytes"] > 100_000_000 and "sorryAx" in sf["axioms"]

        # 3. native_decide & opaque shield checker divergence
        atk_s, atk_o = os.path.join(d, "as"), os.path.join(d, "ao")
        os.makedirs(atk_s)
        os.makedirs(atk_o)
        ea = dict(env, LEAN_PATH=atk_o)
        open(os.path.join(atk_s, "AtkNat.lean"), "w").write("theorem t_nat : 2 + 2 = 4 := by native_decide\n")
        open(os.path.join(atk_s, "AtkOpaq.lean"), "w").write("axiom evil : False\nopaque s : False := evil\ntheorem t_op : False := s\n")
        for mod, tgt in [("AtkNat", "t_nat"), ("AtkOpaq", "t_op")]:
            rc, _, _, er = run_to_files([lean, "-R", atk_s, "-o", os.path.join(atk_o, f"{mod}.olean"), os.path.join(atk_s, f"{mod}.lean")], atk_s, ea)
            assert rc == 0, er
            nd = os.path.join(d, f"{mod}.ndjson")
            rc, _, _, er = run_to_files([leanexport, mod, "--", tgt] + KERNEL_PRIMS, d, ea, stdout_path=nd)
            assert rc == 0, er
            ch = check_with(tc_bin, env, nd, d)
            assert ch["nanoda_bin"][0] != 0 and ch["con_ron"][0] == 2 and ch["con_leche"][0] == 2, ch
            for perm in ("leanchecker", "leanchecker_paranoid", "lean4lean"):
                if perm in ch:
                    assert ch[perm][0] == 0, (perm, ch[perm])

        print("OK: all direct Lean 4 cone-export, Prop-spec, and 6-checker assertions passed")


if __name__ == "__main__":
    main()
