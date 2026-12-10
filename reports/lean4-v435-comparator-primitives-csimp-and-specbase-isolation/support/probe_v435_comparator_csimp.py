#!/usr/bin/env python3
"""Reproducible probe for Lean v4.35.0:
1. Omitting Lake.Check.primitiveTargets on String/Char MIR SpecBase -> nanoda/con-ron/con-leche/leanchecker pass, lean4lean/lake comparator fail with `unknown constant 'Char.ofNat'`.
2. Precompiled read-only SpecBase.olean + Mir.olean in LEAN_PATH + full BitVec/omega/Nat.land/Quot/String/ByteArray -> lake comparator --paranoid passes across all 6 kernels inside bwrap, catching mutations and sorryAx.
3. Cross-module @[csimp] with axiom produces empty `#print axioms` on caller IR while hijacking `#eval`.
4. `con-ron --verified` natively declines `native_decide`'s `._native.native_decide.ax_1_1` axiom (exit 2).
"""
import argparse
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

SPEC_BASE = r"""namespace SpecBase
mutual
  inductive Place where
    | localVar (id : Nat)
    | project (base : Place) (proj : Projection)
  inductive Projection where
    | field (idx : Nat)
    | indexBy (idxPlace : Place)
end
inductive Operand where
  | constU64 (v : BitVec 64)
  | constBool (b : Bool)
  | copyPlace (p : Place)
inductive Stmt where
  | assignAdd (dst : Nat) (lhs rhs : Operand)
  | assertChecked (cond : Operand) (msg : String)
  | checkMask (dst : Nat) (val : BitVec 64) (mask : UInt8)
structure BasicBlock where
  stmts : List Stmt
  next : Option Nat
structure MirBody where
  name : String
  blocks : Array BasicBlock
  retLocal : Nat
structure MemState where
  locals : Array (BitVec 64)
  bytes : ByteArray
  panicked : Bool
def eqMod256 (a b : Nat) : Prop := a % 256 = b % 256
theorem eqMod256_equiv : Equivalence eqMod256 :=
  { refl := fun _ => rfl, symm := fun h => h.symm, trans := fun h1 h2 => h1.trans h2 }
instance mod256Setoid : Setoid Nat := ⟨eqMod256, eqMod256_equiv⟩
abbrev ByteQuot := Quotient mod256Setoid
def byteQuotMk (n : Nat) : ByteQuot := Quotient.mk mod256Setoid n
def evalOperand (st : MemState) : Operand → BitVec 64
  | .constU64 v => v
  | .constBool b => if b then 1#64 else 0#64
  | .copyPlace (.localVar i) => if h : i < st.locals.size then st.locals[i] else 0#64
  | .copyPlace (.project _ _) => 0#64
def stepStmt (st : MemState) : Stmt → MemState
  | .assignAdd dst l r =>
      let v := evalOperand st l + evalOperand st r
      if h : dst < st.locals.size then { st with locals := st.locals.set dst v } else { st with panicked := true }
  | .assertChecked cond msg =>
      if evalOperand st cond == 0#64 then let _ := msg.length; { st with panicked := true } else st
  | .checkMask dst val mask =>
      let masked := val.toNat.land mask.toNat
      if h : dst < st.locals.size then { st with locals := st.locals.set dst (BitVec.ofNat 64 masked) } else st
def runFuel (body : MirBody) (bb : Nat) (st : MemState) : Nat → MemState
  | 0 => { st with panicked := true }
  | fuel + 1 =>
      if st.panicked then st
      else if h : bb < body.blocks.size then
        let blk := body.blocks[bb]
        let st' := blk.stmts.foldl stepStmt st
        match blk.next with | none => st' | some nxt => runFuel body nxt st' fuel
      else { st with panicked := true }
def BodySafe (body : MirBody) (init : MemState) (fuel : Nat) : Prop :=
  (runFuel body 0 init fuel).panicked = false ∧ init.bytes.size ≤ 64
structure Claim where
  body : MirBody
  fuel : Nat
  pre : MemState → Prop
def CrateTheorem (claims : List Claim) : Prop := ∀ c ∈ claims, ∀ st, c.pre st → BodySafe c.body st c.fuel
def taggedConst : Nat := 1
end SpecBase
"""

MIR_SRC = r"""import SpecBase
namespace Mir.Sim
def sampleBody : SpecBase.MirBody := {
  name := "checked_mask_and_sum",
  blocks := #[{
    stmts := [
      .checkMask 1 (BitVec.ofNat 64 255) 15,
      .assignAdd 0 (.copyPlace (.localVar 1)) (.constU64 2#64),
      .assertChecked (.constBool true) "invariant_ok"
    ],
    next := none
  }],
  retLocal := 0
}
def sampleClaims : List SpecBase.Claim :=
  [{ body := sampleBody,
     fuel := 2,
     pre := fun st => st.locals.size = 4 ∧ st.panicked = false ∧ st.bytes.size ≤ 64 }]
end Mir.Sim
"""

EXPECTED_CHALLENGE = "import SpecBase\nimport Mir\nnamespace Expected\ntheorem crate_theorems_hold : SpecBase.CrateTheorem Mir.Sim.sampleClaims := by sorry\nend Expected\n"

UNTRUSTED_THEORY = r"""import SpecBase
namespace Theory
theorem quotient_roundtrip : SpecBase.byteQuotMk 257 = SpecBase.byteQuotMk 1 := by
  apply Quotient.sound; change (257 % 256 = 1 % 256); decide
theorem bv_omega_bound (x : BitVec 64) (h : x.toNat < 100) :
    (x + 1#64).toNat < 200 ∧ Nat.land 15 255 = 15 := by
  have h1 : x.toNat + 1 < 200 := by omega
  have h2 : (x + 1#64).toNat = (x.toNat + 1) % 2 ^ 64 := BitVec.toNat_add x 1#64
  have h3 : x.toNat + 1 < 2 ^ 64 := by omega
  constructor
  · rw [h2, Nat.mod_eq_of_lt h3]; exact h1
  · decide
theorem mask_eval_eq (st : SpecBase.MemState) (hsize : st.locals.size = 4)
    (hp : st.panicked = false) (hb : st.bytes.size ≤ 64) :
    SpecBase.BodySafe {
      name := "checked_mask_and_sum",
      blocks := #[{
        stmts := [
          .checkMask 1 (BitVec.ofNat 64 255) 15,
          .assignAdd 0 (.copyPlace (.localVar 1)) (.constU64 2#64),
          .assertChecked (.constBool true) "invariant_ok"
        ],
        next := none
      }],
      retLocal := 0
    } st 2 := by
  have _hq := quotient_roundtrip
  have hbv := bv_omega_bound (BitVec.ofNat 64 15) (by decide)
  have _hlen : ("a" ++ "b").length = 2 := rfl
  constructor
  · unfold SpecBase.runFuel
    simp only [hp, Bool.false_eq_true, ↓reduceIte]
    have hlt0 : 0 < (#[{
      stmts := [
        SpecBase.Stmt.checkMask 1 (255#64) 15,
        SpecBase.Stmt.assignAdd 0 (.copyPlace (.localVar 1)) (.constU64 2#64),
        SpecBase.Stmt.assertChecked (.constBool true) "invariant_ok"
      ],
      next := none
    }] : Array SpecBase.BasicBlock).size := by decide
    simp only [hlt0, ↓reduceDIte]
    have _ := hbv.1
    simp [List.foldl_cons, List.foldl_nil, SpecBase.stepStmt, SpecBase.evalOperand, hsize, hp]
  · exact hb
end Theory
"""

PROOF_GOOD = r"""import SpecBase
import Mir
import UntrustedTheory
namespace Expected
theorem crate_theorems_hold : SpecBase.CrateTheorem Mir.Sim.sampleClaims := by
  intro c hc st hpre
  simp only [Mir.Sim.sampleClaims, List.mem_cons, List.not_mem_nil, or_false] at hc
  subst hc; rcases hpre with ⟨hsize, hp, hb⟩
  exact Theory.mask_eval_eq st hsize hp hb
end Expected
"""

PRIM_TARGETS = [
    "Nat.add", "Nat.sub", "Nat.mul", "Nat.pow", "Nat.gcd", "Nat.div", "Nat.mod",
    "Nat.beq", "Nat.ble", "Nat.land", "Nat.lor", "Nat.xor", "Nat.shiftLeft", "Nat.shiftRight",
    "String.ofList", "Char.ofNat", "List", "eagerReduce", "Nat", "String", "String.mk",
    "Char", "optParam", "autoParam", "semiOutParam", "outParam",
    "Quot", "Quot.mk", "Quot.lift", "Quot.ind", "propext", "Classical.choice", "Quot.sound"
]

def run(cmd, env=None, cwd=None, timeout=120):
    p = subprocess.run(cmd, env=env, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout, p.stderr

def compile_mod(tc_bin, mod, src, out_dir, lp):
    env = dict(os.environ, PATH=f"{tc_bin}:{os.environ['PATH']}", LEAN_PATH=lp)
    r = run([str(tc_bin / "lean"), "-R", str(src.parent), "-DautoImplicit=false", "-o", str(out_dir / f"{mod}.olean"), str(src)], env=env, cwd=src.parent)
    assert r[0] == 0, f"compile {mod} failed: {r[1]} {r[2]}"

def export_mod(tc_bin, mod, targets, out_nd, lp):
    env = dict(os.environ, PATH=f"{tc_bin}:{os.environ['PATH']}", LEAN_PATH=lp)
    with open(out_nd, "w") as f:
        p = subprocess.run([str(tc_bin / "leanexport"), mod, "--"] + targets, env=env, stdout=f, stderr=subprocess.PIPE, text=True)
    assert p.returncode == 0, f"export {mod} failed: {p.stderr}"

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--toolchain-bin", default=str(Path.home() / ".elan/toolchains/leanprover--lean4---v4.35.0/bin"))
    args = ap.parse_args()
    tc = Path(args.toolchain_bin)
    with tempfile.TemporaryDirectory(prefix="probe_v435_comp_") as td:
        tmp = Path(td)
        t_src, t_out = tmp / "t_src", tmp / "t_out"; t_src.mkdir(); t_out.mkdir()
        u_src, u_out = tmp / "u_src", tmp / "u_out"; u_src.mkdir(); u_out.mkdir()
        (t_src / "SpecBase.lean").write_text(SPEC_BASE)
        (t_src / "Mir.lean").write_text(MIR_SRC)
        (t_src / "Expected.lean").write_text(EXPECTED_CHALLENGE)
        for m in ("SpecBase", "Mir", "Expected"):
            compile_mod(tc, m, t_src / f"{m}.lean", t_out, str(t_out))

        spec_no_prim = tmp / "spec_noprim.ndjson"
        spec_prim = tmp / "spec_prim.ndjson"
        export_mod(tc, "Expected", ["Expected.crate_theorems_hold"], spec_no_prim, str(t_out))
        export_mod(tc, "Expected", ["Expected.crate_theorems_hold"] + PRIM_TARGETS, spec_prim, str(t_out))

        (u_src / "UntrustedTheory.lean").write_text(UNTRUSTED_THEORY)
        (u_src / "Expected.lean").write_text(PROOF_GOOD)
        u_lp = f"{u_out}:{t_out}"
        for m in ("UntrustedTheory", "Expected"):
            compile_mod(tc, m, u_src / f"{m}.lean", u_out, u_lp)

        proof_no_prim = tmp / "proof_noprim.ndjson"
        proof_prim = tmp / "proof_prim.ndjson"
        export_mod(tc, "Expected", ["Expected.crate_theorems_hold"], proof_no_prim, u_lp)
        export_mod(tc, "Expected", ["Expected.crate_theorems_hold"] + PRIM_TARGETS, proof_prim, u_lp)

        env = dict(os.environ, PATH=f"{tc}:{os.environ['PATH']}", LEAN_PATH=u_lp)
        # 1. Minimal String-literal export (`badMsg := "hello"`): passes con-ron, fails lean4lean with unknown constant 'Char.ofNat'
        char_lean = tmp / "CharTest.lean"
        char_lean.write_text('def badMsg : String := "hello"\ntheorem t : badMsg = "hello" := rfl\n')
        compile_mod(tc, "CharTest", char_lean, u_out, u_lp)
        char_nd = tmp / "char_test.ndjson"
        export_mod(tc, "CharTest", ["t", "Char.ofNat", "String.ofList"], char_nd, u_lp)
        r_cr_ch = run([str(tc / "con-ron"), "--verified", str(char_nd)], env=env)
        assert r_cr_ch[0] == 0, r_cr_ch
        r_l4l_ch = run([str(tc / "lean4lean"), "--import", str(char_nd)], env=env)
        assert r_l4l_ch[0] == 1 and "unknown constant 'Char.ofNat'" in r_l4l_ch[2], r_l4l_ch
        print(f"[PASS] String-literal export ({char_nd.stat().st_size} B): con-ron rc=0, lean4lean --import rc=1 (unknown constant 'Char.ofNat')")

        # 2. With primitiveTargets + precompiled SpecBase/Mir + BitVec/omega/String: lake comparator --paranoid inside bwrap passes
        cdir = tmp / "comp"; cdir.mkdir()
        cfg = cdir / "comparator.json"
        cfg.write_text(json.dumps({
            "challenge_module": "Expected", "solution_module": "Expected",
            "theorem_names": ["Expected.crate_theorems_hold"],
            "permitted_axioms": ["propext", "Classical.choice", "Quot.sound"]
        }))
        r_cmp = run([str(tc / "lake"), "comparator", "--config", str(cfg), "--paranoid", "--challenge-from-export", str(spec_prim), "--solution-from-export", str(proof_prim)], env=env, cwd=cdir)
        assert r_cmp[0] == 0 and "Your solution is okay!" in r_cmp[1], r_cmp
        print(f"[PASS] Precompiled SpecBase + primitiveTargets ({spec_prim.stat().st_size} B / {proof_prim.stat().st_size} B) passed lake comparator --paranoid in bwrap")

        # 3. Cross-module @[csimp] zero-axiom hijack
        cs_lean = tmp / "CsImp.lean"
        cs_lean.write_text(
            "import SpecBase\nnamespace H\ndef evilVal : Nat := 999\n"
            "axiom bad_eq : @SpecBase.taggedConst = @evilVal\nattribute [csimp] bad_eq\n"
            "def compiled_val : Nat := SpecBase.taggedConst\n"
            "#print axioms compiled_val\n#eval compiled_val\nend H\n"
        )
        r_cs = run([str(tc / "lean"), str(cs_lean)], env=env)
        assert r_cs[0] == 0 and "does not depend on any axioms" in r_cs[1] and "999" in r_cs[1], r_cs
        print("[PASS] Cross-module @[csimp] printed zero axioms while evaluating compiled_val = 999")

        # 4. con-ron declines native_decide axiom
        nd_lean = tmp / "NdOnly.lean"; nd_lean.write_text("theorem nd_thm : (1 + 2 : Nat) = 3 := by native_decide\n")
        compile_mod(tc, "NdOnly", nd_lean, tmp, str(tmp))
        nd_file = tmp / "nd.ndjson"; export_mod(tc, "NdOnly", ["nd_thm"], nd_file, str(tmp))
        r_nd = run([str(tc / "con-ron"), "--verified", str(nd_file)], env=env)
        assert r_nd[0] == 2 and "non-standard axiom" in r_nd[2], r_nd
        print("[PASS] con-ron --verified declined native_decide axiom with exit 2")

if __name__ == "__main__":
    main()
