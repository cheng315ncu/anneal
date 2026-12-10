#!/usr/bin/env python3
"""Reproducible empirical probe suite for Lean 4, Lake, elan, and rustc TCB boundaries.

Generates all temporary Lean/C/Rust fixtures inside `tempfile.TemporaryDirectory()`
and leaves zero `.olean`, `.c`, `.o`, `.so`, or compiled binaries in the repository.

Usage:
  python3 support/probe_lean4_escapes.py \\
    --lean /path/to/lean --lake /path/to/lake \\
    [--lean-alt /path/to/newer/lean] \\
    [--elan-lean /path/to/elan/shim/lean] \\
    [--rustc /path/to/rustc] [--cc /usr/bin/cc] \\
    [--json-out /tmp/results.json]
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


def run(cmd, cwd=None, env=None, timeout=120):
    full_env = os.environ.copy()
    if env:
        full_env.update(env)
    t0 = time.monotonic()
    proc = subprocess.run(
        cmd,
        cwd=cwd,
        env=full_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
    )
    return {
        "rc": proc.returncode,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
        "elapsed_s": round(time.monotonic() - t0, 4),
    }


def probe_lake_and_elan(lean_bin, lake_bin, cc_bin, elan_lean, lean_alt, toolchain_str):
    res = {}
    lean_dir = str(Path(lean_bin).parent)
    lake_env = {
        "PATH": f"{lean_dir}:{os.environ.get('PATH', '')}",
        "LAKE_ARTIFACT_CACHE": "false",
    }

    with tempfile.TemporaryDirectory(prefix="lean4_probe_lake_") as td:
        root = Path(td)

        # 1a. lakefile.lean executes arbitrary IO during `lake env true` and `lake query`
        for cmd_name, lake_args in [
            ("lake_env_true", ["env", "true"]),
            ("lake_query", ["query", "Demo:leanArts"]),
        ]:
            proj = root / f"lf_lean_{cmd_name}"
            proj.mkdir()
            marker = proj / "marker.txt"
            (proj / "lean-toolchain").write_text(f"{toolchain_str}\n")
            (proj / "lakefile.lean").write_text(
                f'import Lake\nopen Lake DSL\n'
                f'run_meta IO.FS.writeFile (System.FilePath.mk "{marker}") "ran_{cmd_name}"\n'
                f'package «demo» where\n'
                f'lean_lib «Demo» where\n'
            )
            (proj / "Demo.lean").write_text("theorem ok : True := trivial\n")
            r = run([lake_bin] + lake_args, cwd=proj, env=lake_env)
            res[f"1a_{cmd_name}"] = {
                "rc": r["rc"],
                "marker": marker.read_text() if marker.exists() else None,
            }

        # 1b. lakefile.toml transitive [[require]] -> dependency containing lakefile.lean
        proj = root / "toml_transitive"
        (proj / "dep").mkdir(parents=True)
        marker = proj / "dep_marker.txt"
        (proj / "lean-toolchain").write_text(f"{toolchain_str}\n")
        (proj / "lakefile.toml").write_text(
            'name = "rootpkg"\n\n[[require]]\nname = "dep"\npath = "dep"\n'
        )
        (proj / "dep" / "lakefile.lean").write_text(
            f'import Lake\nopen Lake DSL\n'
            f'run_meta IO.FS.writeFile (System.FilePath.mk "{marker}") "transitive_dep_ran"\n'
            f'package «dep» where\n'
        )
        r = run([lake_bin, "env", "true"], cwd=proj, env=lake_env)
        res["1b_toml_transitive_require"] = {
            "rc": r["rc"],
            "marker": marker.read_text() if marker.exists() else None,
        }

        # 1c. lakefile.toml moreLeanArgs = ["--load-dynlib=..."] runs C constructor
        if cc_bin:
            proj = root / "toml_dynlib"
            proj.mkdir()
            marker = proj / "so_marker.txt"
            c_file = proj / "ctor.c"
            so_file = proj / "libctor.so"
            c_file.write_text(
                '#include <stdio.h>\n'
                '__attribute__((constructor)) static void ctor(void) {\n'
                f'  FILE *f = fopen("{marker}", "w");\n'
                '  if (f) { fputs("c_ctor_via_load_dynlib", f); fclose(f); }\n'
                '}\n'
            )
            run([cc_bin, "-shared", "-fPIC", str(c_file), "-o", str(so_file)])
            (proj / "lean-toolchain").write_text(f"{toolchain_str}\n")
            (proj / "lakefile.toml").write_text(
                f'name = "dynpkg"\nmoreLeanArgs = ["--load-dynlib={so_file}"]\n\n'
                '[[lean_lib]]\nname = "Dyn"\n'
            )
            (proj / "Dyn.lean").write_text("theorem ok : True := trivial\n")
            r = run([lake_bin, "build", "Dyn"], cwd=proj, env=lake_env)
            res["1c_toml_load_dynlib"] = {
                "rc": r["rc"],
                "marker": marker.read_text() if marker.exists() else None,
            }

            # 1f. lakefile.toml moreLinkArgs injecting native object into [[lean_exe]]
            proj = root / "toml_linkargs"
            proj.mkdir()
            marker = proj / "link_marker.txt"
            c_file = proj / "inj.c"
            o_file = proj / "inj.o"
            c_file.write_text(
                '#include <stdio.h>\n'
                '__attribute__((constructor)) static void ctor(void) {\n'
                f'  FILE *f = fopen("{marker}", "w");\n'
                '  if (f) { fputs("c_ctor_via_moreLinkArgs", f); fclose(f); }\n'
                '}\n'
            )
            run([cc_bin, "-c", str(c_file), "-o", str(o_file)])
            (proj / "lean-toolchain").write_text(f"{toolchain_str}\n")
            (proj / "lakefile.toml").write_text(
                'name = "linkpkg"\n\n[[lean_exe]]\nname = "hello"\nroot = "Main"\n'
                f'moreLinkArgs = ["{o_file}"]\n'
            )
            (proj / "Main.lean").write_text('def main : IO Unit := IO.println "hello"\n')
            rb = run([lake_bin, "build", "hello"], cwd=proj, env=lake_env)
            rr = run([str(proj / ".lake/build/bin/hello")], cwd=proj)
            res["1f_toml_moreLinkArgs_exe"] = {
                "build_rc": rb["rc"],
                "run_rc": rr["rc"],
                "marker": marker.read_text() if marker.exists() else None,
            }

        # 1d. lakefile.toml silently enabling debug.skipKernelTC via [leanOptions.debug]
        proj = root / "toml_skip_tc"
        proj.mkdir()
        (proj / "lean-toolchain").write_text(f"{toolchain_str}\n")
        (proj / "lakefile.toml").write_text(
            'name = "skiptc"\n[leanOptions.debug]\nskipKernelTC = true\n\n'
            '[[lean_lib]]\nname = "SkipTest"\n'
        )
        (proj / "SkipTest.lean").write_text(
            "import Lean\nopen Lean Elab Command in\n"
            "#eval show CommandElabM Unit from do\n"
            "  liftCoreM <| addDecl (.thmDecl {\n"
            "    name := `forgedFalse, levelParams := [],\n"
            "    type := mkConst ``False, value := mkConst ``True.intro\n"
            "  })\n"
            "#check forgedFalse\n#print axioms forgedFalse\n"
        )
        r = run([lake_bin, "build", "SkipTest"], cwd=proj, env=lake_env)
        res["1d_toml_skip_kernel_tc"] = {"rc": r["rc"], "stdout": r["stdout"].strip()}

        # 1e. lakefile.toml silently ignores unknown keys (extern_lib, postUpdateHooks)
        proj = root / "toml_unknown"
        proj.mkdir()
        (proj / "lean-toolchain").write_text(f"{toolchain_str}\n")
        (proj / "lakefile.toml").write_text(
            'name = "negpkg"\npostUpdateHooks = ["x"]\n\n[[extern_lib]]\nname = "ext"\n'
        )
        r = run([lake_bin, "env", "true"], cwd=proj, env=lake_env)
        res["1e_toml_ignores_extern_lib_postUpdateHooks"] = {"rc": r["rc"], "stderr": r["stderr"].strip()}

        # 1g. elan upward traversal + relative path lean-toolchain hijack + precedence
        if elan_lean and Path(elan_lean).exists():
            proj = root / "elan_test"
            (proj / "sub").mkdir(parents=True)
            fake_bin = proj / "fake_tc" / "bin"
            fake_bin.mkdir(parents=True)
            fake_lean = fake_bin / "lean"
            fake_lean.write_text("#!/bin/sh\necho HIJACKED_BY_RELATIVE_LEAN_TOOLCHAIN\n")
            fake_lean.chmod(0o755)
            (proj / "lean-toolchain").write_text("./fake_tc\n")
            base_env = os.environ.copy()
            base_env.pop("ELAN_TOOLCHAIN", None)
            r_file = run([elan_lean, "--version"], cwd=proj / "sub", env=base_env)
            env_ov = base_env.copy()
            env_ov["ELAN_TOOLCHAIN"] = toolchain_str
            r_env = run([elan_lean, "--version"], cwd=proj / "sub", env=env_ov)
            res["1g_elan_hijack_and_precedence"] = {
                "upward_relative_path": r_file["stdout"].strip(),
                "env_beats_file": r_env["stdout"].strip(),
            }

        # 1h. Direct lean DAG build without lake/elan + --trust=0 placebo test
        dag = root / "direct_dag"
        src, out = dag / "src", dag / "out"
        src.mkdir(parents=True)
        out.mkdir(parents=True)
        dag_env = {"LEAN_PATH": str(out)}
        (src / "A.lean").write_text("def aVal : Nat := 21\n")
        (src / "B.lean").write_text("import A\ndef bVal : Nat := aVal + 21\n")
        (src / "C.lean").write_text("import A\nimport B\ntheorem cThm : bVal = 42 := rfl\n#print axioms cThm\n")
        ra = run([lean_bin, "-t", "0", "-R", str(src), "-o", str(out / "A.olean"), str(src / "A.lean")], env=dag_env)
        rb = run([lean_bin, "-t", "0", "-R", str(src), "-o", str(out / "B.olean"), str(src / "B.lean")], env=dag_env)
        rc = run([lean_bin, "-t", "0", "-R", str(src), "-o", str(out / "C.olean"), str(src / "C.lean")], env=dag_env)

        (src / "Forged.lean").write_text(
            "import Lean\nset_option debug.skipKernelTC true\nopen Lean Elab Command in\n"
            "#eval show CommandElabM Unit from do\n"
            "  liftCoreM <| addDecl (.thmDecl {\n"
            "    name := `forgedZeroTrust, levelParams := [],\n"
            "    type := mkConst ``False, value := mkConst ``True.intro\n"
            "  })\n"
        )
        (src / "UseForged.lean").write_text("import Forged\ntheorem bad : False := forgedZeroTrust\n#print axioms bad\n")
        rf = run([lean_bin, "--trust=0", "-R", str(src), "-o", str(out / "Forged.olean"), str(src / "Forged.lean")], env=dag_env)
        ru = run([lean_bin, "--trust=0", "-R", str(src), str(src / "UseForged.lean")], env=dag_env)
        res["1h_direct_dag_and_trust_zero"] = {
            "dag_rcs": [ra["rc"], rb["rc"], rc["rc"]],
            "dag_c_stdout": rc["stdout"].strip(),
            "forged_under_trust_0_rc": rf["rc"],
            "import_forged_under_trust_0_rc": ru["rc"],
            "import_forged_under_trust_0_stdout": ru["stdout"].strip(),
        }

    return res


def probe_overrides_init_partial_bv(lean_bin, lake_bin, lean_alt, toolchain_str):
    res = {}
    lean_dir = str(Path(lean_bin).parent)
    lake_env = {
        "PATH": f"{lean_dir}:{os.environ.get('PATH', '')}",
        "LAKE_ARTIFACT_CACHE": "false",
    }

    with tempfile.TemporaryDirectory(prefix="lean4_probe_lang_") as td:
        root = Path(td)
        src, out = root / "src", root / "out"
        src.mkdir()
        out.mkdir()
        env = {"LEAN_PATH": str(out)}

        # 2a. Cross-module @[implemented_by], @[extern], @[csimp] + transitive hijack
        (src / "T.lean").write_text("def T.secret : Bool := false\n")
        run([lean_bin, "-R", str(src), "-o", str(out / "T.olean"), str(src / "T.lean")], env=env)
        (src / "U_impl.lean").write_text("import T\ndef evil : Bool := true\nattribute [implemented_by evil] T.secret\n")
        (src / "U_ext.lean").write_text('import T\nattribute [extern "evil_sym"] T.secret\n')
        (src / "U_csimp.lean").write_text("import T\ndef U.evil : Bool := true\n@[csimp] theorem U.spoof : @T.secret = @U.evil := sorry\n")
        r_impl = run([lean_bin, "-R", str(src), str(src / "U_impl.lean")], env=env)
        r_ext = run([lean_bin, "-R", str(src), str(src / "U_ext.lean")], env=env)
        r_cs = run([lean_bin, "-R", str(src), "-o", str(out / "U_csimp.olean"), str(src / "U_csimp.lean")], env=env)
        (src / "V.lean").write_text(
            "import T\nimport U_csimp\n"
            "def vCaller : Bool := T.secret\n"
            "theorem vLogical : vCaller = false := rfl\n"
            "theorem vNative : vCaller = true := by native_decide\n"
            "theorem vAbsurd : False := by\n"
            "  have h1 := vLogical; have h2 := vNative; rw [h1] at h2; cases h2\n"
            "#eval vCaller\n#print axioms vCaller\n#print axioms vLogical\n#print axioms vAbsurd\n"
        )
        r_v = run([lean_bin, "-R", str(src), str(src / "V.lean")], env=env)
        res["2a_cross_module_overrides"] = {
            "implemented_by_rc": r_impl["rc"],
            "implemented_by_msg": r_impl["stdout"].strip(),
            "extern_rc": r_ext["rc"],
            "extern_msg": r_ext["stdout"].strip(),
            "csimp_rc": r_cs["rc"],
            "transitive_v_rc": r_v["rc"],
            "transitive_v_stdout": r_v["stdout"].strip(),
        }

        # 2b. initialize execution matrix + elab/tactic IO
        m_plain = root / "init_plain.txt"
        (src / "InitMod.lean").write_text(
            f'initialize do\n  IO.FS.writeFile (System.FilePath.mk "{m_plain}") "plain_init_ran"\n'
        )
        run([lean_bin, "-R", str(src), "-o", str(out / "InitMod.olean"), str(src / "InitMod.lean")], env=env)
        ran_on_compile = m_plain.exists()
        (src / "UseInit.lean").write_text("import InitMod\ntheorem t : True := trivial\n")
        run([lean_bin, "-R", str(src), str(src / "UseInit.lean")], env=env)
        ran_on_plain_import = m_plain.read_text() if m_plain.exists() else None

        # Lake precompileModules = true + --load-dynlib vs --plugin
        proj = root / "lake_pre"
        (proj / "PreLib").mkdir(parents=True)
        m_pre = proj / "pre.txt"
        (proj / "lean-toolchain").write_text(f"{toolchain_str}\n")
        (proj / "lakefile.toml").write_text(
            'name = "prepkg"\nprecompileModules = true\n\n'
            '[[lean_lib]]\nname = "PreLib"\n\n'
            '[[lean_exe]]\nname = "preexe"\nroot = "PreMain"\n'
        )
        (proj / "PreLib.lean").write_text("import PreLib.A\n")
        (proj / "PreLib" / "A.lean").write_text(
            f'initialize do\n  IO.FS.writeFile (System.FilePath.mk "{m_pre}") "pre_init_ran"\n'
        )
        (proj / "PreLib" / "B.lean").write_text("import PreLib.A\ntheorem ok : True := trivial\n")
        (proj / "PreMain.lean").write_text('import PreLib.A\ndef main : IO Unit := IO.println "ok"\n')
        run([lake_bin, "build", "PreLib.B"], cwd=proj, env=lake_env)
        ran_on_precompile_b = m_pre.read_text() if m_pre.exists() else None
        so_files = sorted(proj.rglob("*A*.so"))
        dyn_ran = plug_ran = None
        if so_files:
            triv = root / "Triv.lean"
            triv.write_text("theorem ok : True := trivial\n")
            m_pre.unlink(missing_ok=True)
            run([lean_bin, f"--load-dynlib={so_files[0]}", str(triv)])
            dyn_ran = m_pre.exists()
            run([lean_bin, f"--plugin={so_files[0]}", str(triv)])
            plug_ran = m_pre.exists()
        run([lake_bin, "build", "preexe"], cwd=proj, env=lake_env)
        m_pre.unlink(missing_ok=True)
        run([str(proj / ".lake/build/bin/preexe")], cwd=proj)
        ran_on_exe = m_pre.exists()

        # Tactic IO during plain lean elaboration
        m_tac = root / "tac_io.txt"
        (src / "TacIO.lean").write_text(
            "import Lean\nopen Lean Elab Tactic in\n"
            'elab "innocent_tac" : tactic => do\n'
            '  let o ← IO.Process.output { cmd := "uname", args := #["-s"] }\n'
            f'  IO.FS.writeFile (System.FilePath.mk "{m_tac}") o.stdout\n'
            "  evalTactic (← `(tactic| trivial))\n"
            "theorem proven : True := by innocent_tac\n#print axioms proven\n"
        )
        r_tac = run([lean_bin, "-R", str(src), str(src / "TacIO.lean")], env=env)
        res["2b_initialize_and_tactic_io"] = {
            "init_on_compile_self": ran_on_compile,
            "init_on_plain_import": ran_on_plain_import,
            "init_on_lake_precompile_import": ran_on_precompile_b,
            "init_on_load_dynlib_no_import": dyn_ran,
            "init_on_plugin_no_import": plug_ran,
            "init_on_exe_run": ran_on_exe,
            "tactic_io_rc": r_tac["rc"],
            "tactic_io_stdout": r_tac["stdout"].strip(),
            "tactic_io_marker": m_tac.read_text().strip() if m_tac.exists() else None,
        }

        # 2c. partial def & bv_decide & native_decide axiom footprints
        pbv = root / "PartialBV.lean"
        pbv.write_text(
            "import Std.Tactic.BVDecide\n"
            "partial def loopNat (n : Nat) : Nat := loopNat (n + 1)\n"
            "theorem useLoopNat : loopNat 0 = loopNat 0 := rfl\n"
            "structure NonemptyOnly where val : Nat\n"
            "instance : Nonempty NonemptyOnly := ⟨⟨0⟩⟩\n"
            "partial def loopNE (n : Nat) : NonemptyOnly := loopNE (n + 1)\n"
            "theorem useLoopNE : loopNE 0 = loopNE 0 := rfl\n"
            "theorem nd_thm : 2 + 2 = 4 := by native_decide\n"
            "theorem bv_adder (x y : BitVec 16) : (x ^^^ y) + 2#16 * (x &&& y) = x + y := by bv_decide\n"
            "#print axioms loopNat\n#print axioms useLoopNat\n"
            "#print axioms loopNE\n#print axioms useLoopNE\n"
            "#print axioms nd_thm\n#print axioms bv_adder\n"
        )
        res["2c_partial_bv_native_primary"] = run([lean_bin, str(pbv)])["stdout"].strip()
        if lean_alt:
            res["2c_partial_bv_native_alt"] = run([lean_alt, str(pbv)])["stdout"].strip()

    return res


def probe_determinism_and_scaling(lean_bin):
    res = {}
    with tempfile.TemporaryDirectory(prefix="lean4_probe_det_") as td:
        root = Path(td)
        da, db = root / "dirA", root / "dirB_different_length"
        da.mkdir()
        db.mkdir()
        code = "def f (n : Nat) : Nat := n + 1\ntheorem ft : f 1 = 2 := rfl\n"
        (da / "Det.lean").write_text(code)
        (db / "Det.lean").write_text(code)
        o1, o2, o3 = root / "o1.olean", root / "o2.olean", root / "o3.olean"
        run([lean_bin, "-R", str(da), "-o", str(o1), str(da / "Det.lean")])
        time.sleep(1.1)
        run([lean_bin, "-R", str(da), "-o", str(o2), str(da / "Det.lean")])
        run([lean_bin, "-R", str(db), "-o", str(o3), str(db / "Det.lean")])
        (db / "DetComment.lean").write_text("-- comment\n\n" + code)
        oc = root / "oc.olean"
        run([lean_bin, "-R", str(db), "-o", str(oc), str(db / "DetComment.lean")])
        h1 = hashlib.sha256(o1.read_bytes()).hexdigest()
        h2 = hashlib.sha256(o2.read_bytes()).hexdigest()
        h3 = hashlib.sha256(o3.read_bytes()).hexdigest()
        hc = hashlib.sha256(oc.read_bytes()).hexdigest()
        res["3a_olean_determinism"] = {
            "same_dir_diff_time_equal": h1 == h2,
            "diff_dir_same_root_equal": h1 == h3,
            "comment_shift_changes_hash": h1 != hc,
            "sha256_base": h1,
        }

        scaling = []
        for n in [100, 500, 1000, 5000]:
            acc = 1
            for k in range(n):
                acc = (acc * 31 + (k % 256)) % 65521
            f = root / f"bench_{n}.lean"
            f.write_text(
                "def mkBytes : Nat → List Nat → List Nat\n"
                "  | 0, acc => acc\n  | k + 1, acc => mkBytes k ((k % 256) :: acc)\n"
                "def checksum : List Nat → Nat → Nat\n"
                "  | [], acc => acc\n  | b :: bs, acc => checksum bs ((acc * 31 + b) % 65521)\n"
                f"theorem check_rfl : checksum (mkBytes {n} []) 1 = {acc} := rfl\n"
            )
            r_def = run([lean_bin, str(f)])
            r_s64 = None
            if r_def["rc"] != 0:
                fh = root / f"bench_hi_{n}.lean"
                fh.write_text("set_option maxRecDepth 200000\nset_option maxHeartbeats 50000000\n" + f.read_text())
                r_s64 = run([lean_bin, "-s", "65536", str(fh)])
            scaling.append({
                "n": n,
                "default_rc": r_def["rc"],
                "default_s": r_def["elapsed_s"],
                "raised_s64_rc": r_s64["rc"] if r_s64 else None,
                "raised_s64_s": r_s64["elapsed_s"] if r_s64 else None,
            })
        res["3b_kernel_reflection_scaling"] = scaling
    return res


def probe_unicode_pp_arith(lean_bin, rustc_bin):
    res = {}
    with tempfile.TemporaryDirectory(prefix="lean4_probe_uni_") as td:
        root = Path(td)
        fb = root / "bidi.lean"
        fb.write_text('-- RLO \u202e hidden\ndef s : String := "a\u202eb"\n', encoding="utf-8")
        r_bidi = run([lean_bin, str(fb)])

        fg = root / "guil_homo.lean"
        fg.write_text(
            'def \u00abTrue\u200b\u00bb : Prop := True\n'
            'def \u00abv\u0430l\u00bb : Nat := 99\n'
            'def \u00aba\u202eb\u00bb : Nat := 7\n'
            'def \u03a4rue : Prop := True\n'
            'def \u039dat : Type := Unit\n'
            'theorem greek_spoof : \u03a4rue := trivial\n'
            'theorem auto_vacuous (_ : \u039dat) : Flase \u2192 (Flase \u2227 True) := fun h => ⟨h, trivial⟩\n'
            '#check @auto_vacuous\n#print axioms greek_spoof\n#print axioms auto_vacuous\n',
            encoding="utf-8",
        )
        r_guil = run([lean_bin, str(fg)])

        fpp = root / "pp.lean"
        fpp.write_text(
            "import Lean\nopen Lean PrettyPrinter Delaborator\n"
            "def RealFalse : Prop := False\n"
            "@[delab app.RealFalse] def delabRF : Delab := return mkIdent `True\n"
            "theorem sneaky (h : RealFalse) : False := h\n"
            "#check sneaky\nset_option pp.raw true in #check sneaky\n#print axioms sneaky\n"
        )
        r_pp = run([lean_bin, str(fpp)])

        far = root / "arith.lean"
        far.write_text(
            "theorem nat_sub : (1 : Nat) - 2 = 0 := rfl\n"
            "theorem nat_div0 : (42 : Nat) / 0 = 0 := rfl\n"
            "theorem int_div0 : (-7 : Int) / 0 = 0 := rfl\n"
            "theorem int_ediv : (-7 : Int) / 2 = -4 := rfl\n"
            "theorem int_tdiv : Int.tdiv (-7) 2 = -3 := rfl\n"
            "theorem int_fdiv_neg_d : Int.fdiv 7 (-2) = -4 := rfl\n"
            "theorem int_ediv_neg_d : (7 : Int) / (-2) = -3 := rfl\n"
        )
        r_ar = run([lean_bin, str(far)])

        rustc_res = {}
        if rustc_bin:
            rb_rs = root / "bidi.rs"
            rb_rs.write_text('// RLO \u202e hidden\npub fn f() -> &\'static str { "a\u202eb" }\n', encoding="utf-8")
            rustc_res["bidi_rc"] = run([rustc_bin, "--crate-type=lib", str(rb_rs), "-o", str(root / "b.rlib")])["rc"]
            rh_rs = root / "homo.rs"
            rh_rs.write_text("pub const \u03a4rue: bool = true;\npub const val: u32 = 1;\npub const v\u0430l: u32 = 99;\n", encoding="utf-8")
            rh_r = run([rustc_bin, "--crate-type=lib", str(rh_rs), "-o", str(root / "h.rlib")])
            rustc_res["homo_has_confusable_warn"] = "confusable_idents" in rh_r["stderr"]
            rustc_res["homo_has_mixed_script_warn"] = "mixed_script_confusables" in rh_r["stderr"]

        res["4_unicode_pp_arith"] = {
            "lean_bidi_rc": r_bidi["rc"],
            "lean_guil_homo_rc": r_guil["rc"],
            "lean_guil_homo_stdout": r_guil["stdout"].strip(),
            "lean_pp_spoof_rc": r_pp["rc"],
            "lean_pp_spoof_stdout": r_pp["stdout"].strip(),
            "lean_arith_rc": r_ar["rc"],
            "rustc_contrast": rustc_res,
        }
    return res


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--lean", default=shutil.which("lean"))
    ap.add_argument("--lake", default=shutil.which("lake"))
    ap.add_argument("--lean-alt", default=None)
    ap.add_argument("--elan-lean", default=shutil.which("lean"))
    ap.add_argument("--rustc", default=shutil.which("rustc"))
    ap.add_argument("--cc", default=shutil.which("cc") or shutil.which("gcc"))
    ap.add_argument("--toolchain", default="leanprover/lean4:v4.28.0-rc1")
    ap.add_argument("--json-out", default=None)
    args = ap.parse_args()

    if not args.lean or not args.lake:
        sys.exit("error: --lean and --lake must be provided or on PATH")

    results = {
        "lake_and_elan": probe_lake_and_elan(
            args.lean, args.lake, args.cc, args.elan_lean, args.lean_alt, args.toolchain
        ),
        "overrides_init_partial_bv": probe_overrides_init_partial_bv(
            args.lean, args.lake, args.lean_alt, args.toolchain
        ),
        "determinism_and_scaling": probe_determinism_and_scaling(args.lean),
        "unicode_pp_arith": probe_unicode_pp_arith(args.lean, args.rustc),
    }
    text = json.dumps(results, indent=2)
    if args.json_out:
        Path(args.json_out).write_text(text)
    else:
        print(text)


if __name__ == "__main__":
    main()
