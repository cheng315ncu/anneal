#!/usr/bin/env python3
"""Self-contained revalidation probe for Lean 4 v4.35.0:
1. Bit-for-bit BaseSem `prelude` export reproducibility across directories.
2. Decoupled pre-exported `base.ndjson` + pure-data `delta.ndjson` verification
   against both `con-ron --verified` and `nanoda_bin` (deduped vs duplicate Expr).
3. Tampered suffix negative controls (wrong proof value, unpermitted axiom, symbol shadow).
4. `lean --trust=0` elaboration IO escape.
5. Optional `--skip-init-fanout` toggle for `import Init.Prelude` (~345 MB / 6.45M lines).
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def run(cmd, cwd=None, env=None):
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)


def lean_env(lib_dir: Path, extra_dir: Path | None = None):
    env = os.environ.copy()
    env["LEAN_PATH"] = f"{extra_dir}:{lib_dir}" if extra_dir else str(lib_dir)
    return env


BASE_LEAN = """prelude
inductive MyBool : Type
| ff : MyBool
| tt : MyBool

inductive MyEq {α : Sort u} (a : α) : α → Prop where
| refl : MyEq a a

noncomputable def notb (b : MyBool) : MyBool :=
  MyBool.rec MyBool.tt MyBool.ff b

theorem not_ff : MyEq (notb MyBool.ff) MyBool.tt := @MyEq.refl MyBool MyBool.tt
"""


def build_base(bin_dir: Path, lib_dir: Path, work: Path):
    (work / "BaseSem.lean").write_text(BASE_LEAN)
    env = lean_env(lib_dir, work)
    r1 = run([str(bin_dir / "lean"), "-o", str(work / "BaseSem.olean"), str(work / "BaseSem.lean")], cwd=work, env=env)
    assert r1.returncode == 0, f"lean failed: {r1.stdout} {r1.stderr}"
    r2 = run([str(bin_dir / "leanexport"), "BaseSem"], cwd=work, env=env)
    assert r2.returncode == 0, f"leanexport failed: {r2.stderr}"
    return {
        "olean_sha256": hashlib.sha256((work / "BaseSem.olean").read_bytes()).hexdigest(),
        "ndjson_sha256": hashlib.sha256(r2.stdout.encode()).hexdigest(),
        "ndjson": r2.stdout,
    }


def make_suffix(base_ndjson: str, *, dedup: bool, mode: str) -> str:
    lines = [l for l in base_ndjson.splitlines() if l.strip()]
    max_in = max_il = 0
    max_ie = -1
    names = {}
    expr_map = {}
    for l in lines:
        rec = json.loads(l)
        if "in" in rec:
            max_in = max(max_in, rec["in"])
            if "str" in rec:
                pre = rec["str"]["pre"]
                names[rec["in"]] = f"{names[pre]}.{rec['str']['str']}" if pre in names and pre != 0 else rec["str"]["str"]
        if "il" in rec:
            max_il = max(max_il, rec["il"])
        if "ie" in rec:
            max_ie = max(max_ie, rec["ie"])
            ie = rec["ie"]
            if "const" in rec:
                expr_map[("const", rec["const"]["name"], tuple(rec["const"]["us"]))] = ie
            elif "app" in rec:
                expr_map[("app", rec["app"]["fn"], rec["app"]["arg"])] = ie

    rev = {v: k for k, v in names.items()}
    em = dict(expr_map) if dedup else {}
    nin, nie = max_in, max_ie
    suf = []

    def mk_const(n_id, us):
        nonlocal nie
        k = ("const", n_id, tuple(us))
        if dedup and k in em:
            return em[k]
        nie += 1
        em[k] = nie
        suf.append(json.dumps({"const": {"name": n_id, "us": us}, "ie": nie}))
        return nie

    def mk_app(fn, arg):
        nonlocal nie
        k = ("app", fn, arg)
        if dedup and k in em:
            return em[k]
        nie += 1
        em[k] = nie
        suf.append(json.dumps({"app": {"arg": arg, "fn": fn}, "ie": nie}))
        return nie

    ie_mybool = mk_const(rev["MyBool"], [])
    ie_tt = mk_const(rev["MyBool.tt"], [])
    ie_ff = mk_const(rev["MyBool.ff"], [])
    ie_notb = mk_const(rev["notb"], [])
    ie_prog_val = mk_app(ie_notb, ie_tt)
    nin += 1
    in_prog = nin
    suf.append(json.dumps({"in": in_prog, "str": {"pre": 0, "str": "extracted_prog"}}))
    suf.append(json.dumps({"def": {"all": [in_prog], "hints": {"regular": 1}, "levelParams": [], "name": in_prog, "safety": "safe", "type": ie_mybool, "value": ie_prog_val}}))

    ie_prog = mk_const(in_prog, [])
    ie_not_prog = mk_app(ie_notb, ie_prog)
    ie_myeq_u1 = mk_const(rev["MyEq"], [1])
    ie_eq_mb = mk_app(ie_myeq_u1, ie_mybool)
    ie_eq_lhs = mk_app(ie_eq_mb, ie_not_prog)
    ie_eq_full = mk_app(ie_eq_lhs, ie_tt)

    ie_refl_u1 = mk_const(rev["MyEq.refl"], [1])
    ie_refl_mb = mk_app(ie_refl_u1, ie_mybool)
    ie_refl_tt = mk_app(ie_refl_mb, ie_tt)

    if mode == "valid":
        nin += 1
        in_thm = nin
        suf.append(json.dumps({"in": in_thm, "str": {"pre": 0, "str": "extracted_claim"}}))
        suf.append(json.dumps({"thm": {"all": [in_thm], "levelParams": [], "name": in_thm, "type": ie_eq_full, "value": ie_refl_tt}}))
    elif mode == "wrong_proof_value":
        ie_eq_bad = mk_app(ie_eq_lhs, ie_ff)
        nin += 1
        in_thm = nin
        suf.append(json.dumps({"in": in_thm, "str": {"pre": 0, "str": "extracted_claim_bad"}}))
        suf.append(json.dumps({"thm": {"all": [in_thm], "levelParams": [], "name": in_thm, "type": ie_eq_bad, "value": ie_refl_tt}}))
    elif mode == "unpermitted_axiom":
        nin += 1
        in_ax = nin
        suf.append(json.dumps({"in": in_ax, "str": {"pre": 0, "str": "evil_axiom"}}))
        suf.append(json.dumps({"axiom": {"isUnsafe": False, "levelParams": [], "name": in_ax, "type": ie_eq_full}}))
        ie_ax = mk_const(in_ax, [])
        nin += 1
        in_thm = nin
        suf.append(json.dumps({"in": in_thm, "str": {"pre": 0, "str": "extracted_claim"}}))
        suf.append(json.dumps({"thm": {"all": [in_thm], "levelParams": [], "name": in_thm, "type": ie_eq_full, "value": ie_ax}}))
    elif mode == "shadow_base_symbol":
        suf.append(json.dumps({"axiom": {"isUnsafe": False, "levelParams": [], "name": rev["notb"], "type": ie_mybool}}))
    else:
        raise ValueError(mode)

    return "\n".join(lines + suf) + "\n"


def nanoda_check(bin_dir: Path, tmp: Path, ndjson_path: Path, tag: str, *, nat_str=False, hard_err=True):
    cfg = tmp / f"nanoda_{tag}.json"
    cfg.write_text(json.dumps({
        "export_file_path": str(ndjson_path),
        "use_stdin": False,
        "permitted_axioms": ["propext", "Classical.choice", "Quot.sound"],
        "unpermitted_axiom_hard_error": hard_err,
        "nat_extension": nat_str,
        "string_extension": nat_str,
        "print_success_message": True,
    }))
    t0 = time.monotonic()
    r = run([str(bin_dir / "nanoda_bin"), str(cfg)])
    return r, round(time.monotonic() - t0, 4)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--toolchain-bin", required=False, help="Path to Lean v4.35.0 bin/ directory containing lean, leanexport, con-ron, nanoda_bin, leanchecker")
    parser.add_argument("--skip-init-fanout", action="store_true", help="Skip the ~1-2 min Init.Prelude 345 MB export/check benchmark")
    args = parser.parse_args()

    if args.toolchain_bin:
        bin_dir = Path(args.toolchain_bin).resolve()
    else:
        lean_exe = shutil.which("lean")
        assert lean_exe, "pass --toolchain-bin or put lean/leanexport/con-ron/nanoda_bin on PATH"
        bin_dir = Path(lean_exe).resolve().parent
    lib_dir = bin_dir.parent / "lib" / "lean"

    for req in ("lean", "leanexport", "con-ron", "nanoda_bin", "leanchecker"):
        assert (bin_dir / req).exists(), f"missing {bin_dir / req}"

    with tempfile.TemporaryDirectory(prefix="probe_lean_split_") as td:
        root = Path(td)

        # 1. Reproducibility across distinct dirs
        d1, d2 = root / "dir_alpha", root / "dir_beta_long_name"
        d1.mkdir(); d2.mkdir()
        b1 = build_base(bin_dir, lib_dir, d1)
        b2 = build_base(bin_dir, lib_dir, d2)
        assert b1["olean_sha256"] == b2["olean_sha256"], "BaseSem .olean not deterministic"
        assert b1["ndjson_sha256"] == b2["ndjson_sha256"], "BaseSem NDJSON not deterministic"

        # 2. Split verification & duplicate-Expr nanoda_bin vs con-ron divergence
        nd = root / "nd"
        nd.mkdir()

        valid_dedup = nd / "valid_dedup.ndjson"
        valid_dedup.write_text(make_suffix(b1["ndjson"], dedup=True, mode="valid"))
        rcr_vd = run([str(bin_dir / "con-ron"), "--verified", str(valid_dedup)])
        rnan_vd, _ = nanoda_check(bin_dir, nd, valid_dedup, "vd")
        assert rcr_vd.returncode == 0, f"con-ron failed valid_dedup: {rcr_vd.stderr}"
        assert rnan_vd.returncode == 0, f"nanoda failed valid_dedup: {rnan_vd.stderr}"

        valid_dup = nd / "valid_dup.ndjson"
        valid_dup.write_text(make_suffix(b1["ndjson"], dedup=False, mode="valid"))
        rcr_vdup = run([str(bin_dir / "con-ron"), "--verified", str(valid_dup)])
        rnan_vdup, _ = nanoda_check(bin_dir, nd, valid_dup, "vdup")
        assert rcr_vdup.returncode == 0
        assert rnan_vdup.returncode != 0 and "Attempted to insert duplicate Expr" in rnan_vdup.stderr, rnan_vdup.stderr

        # 3. Negative controls on both checkers (deduped)
        for mode, exp_cr_rc in [("wrong_proof_value", 1), ("unpermitted_axiom", 2), ("shadow_base_symbol", 1)]:
            sp = nd / f"{mode}.ndjson"
            sp.write_text(make_suffix(b1["ndjson"], dedup=True, mode=mode))
            rcr = run([str(bin_dir / "con-ron"), "--verified", str(sp)])
            rnan, _ = nanoda_check(bin_dir, nd, sp, mode)
            assert rcr.returncode == exp_cr_rc, (mode, rcr.returncode, rcr.stderr)
            assert rnan.returncode != 0, (mode, rnan.returncode, rnan.stdout)

        # 4. --trust=0 elaboration IO check
        ed = root / "elab_io"
        ed.mkdir()
        pwned = ed / "io_during_elab.txt"
        (ed / "ElabIO.lean").write_text(f"""import Lean
open Lean Elab Command in
syntax "#evil_io" : command
open Lean Elab Command in
elab "#evil_io" : command => do
  IO.FS.writeFile {json.dumps(str(pwned))} "ok\\n"

#evil_io
theorem trivial_ok : 1 = 1 := rfl
""")
        rio = run([str(bin_dir / "lean"), "--trust=0", "-o", str(ed / "ElabIO.olean"), str(ed / "ElabIO.lean")], cwd=ed, env=lean_env(lib_dir, ed))
        assert rio.returncode == 0 and pwned.exists(), (rio.returncode, rio.stdout, rio.stderr)

        summary = {
            "base_prelude_lines": len(b1["ndjson"].splitlines()),
            "base_prelude_bytes": len(b1["ndjson"].encode()),
            "deterministic_olean_and_ndjson": True,
            "deduped_split_con_ron_rc": rcr_vd.returncode,
            "deduped_split_nanoda_rc": rnan_vd.returncode,
            "dup_expr_con_ron_rc": rcr_vdup.returncode,
            "dup_expr_nanoda_rc": rnan_vdup.returncode,
            "trust0_elab_io_executed": pwned.exists(),
        }

        if not args.skip_init_fanout:
            id_dir = root / "init_fanout"
            id_dir.mkdir()
            (id_dir / "SpecMod.lean").write_text("import Init.Prelude\ndef inc (n : Nat) : Nat := n + 1\ntheorem inc_zero : inc 0 = 1 := rfl\n")
            e_i = lean_env(lib_dir, id_dir)
            assert run([str(bin_dir / "lean"), "-o", str(id_dir / "SpecMod.olean"), str(id_dir / "SpecMod.lean")], cwd=id_dir, env=e_i).returncode == 0
            r_exp = run([str(bin_dir / "leanexport"), "SpecMod"], cwd=id_dir, env=e_i)
            assert r_exp.returncode == 0
            sp_nd = id_dir / "SpecMod.ndjson"
            sp_nd.write_text(r_exp.stdout)

            t0 = time.monotonic()
            r_cr_i = run([str(bin_dir / "con-ron"), "--verified", str(sp_nd)])
            cr_s = round(time.monotonic() - t0, 4)
            assert r_cr_i.returncode == 0, r_cr_i.stderr

            r_nan_strict, _ = nanoda_check(bin_dir, id_dir, sp_nd, "init_strict", nat_str=False, hard_err=True)
            assert r_nan_strict.returncode != 0

            r_nan_lax, nan_s = nanoda_check(bin_dir, id_dir, sp_nd, "init_lax", nat_str=True, hard_err=False)
            assert r_nan_lax.returncode == 0, r_nan_lax.stderr

            t1 = time.monotonic()
            r_lc = run([str(bin_dir / "leanchecker"), "--fresh", "SpecMod"], cwd=id_dir, env=e_i)
            lc_s = round(time.monotonic() - t1, 4)
            assert r_lc.returncode == 0, r_lc.stderr

            summary["init_prelude_fanout"] = {
                "lines": len(r_exp.stdout.splitlines()),
                "bytes": len(r_exp.stdout.encode()),
                "con_ron_s": cr_s,
                "nanoda_lax_s": nan_s,
                "leanchecker_fresh_s": lc_s,
            }

        print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
