-- Copyright 2026 The Fuchsia Authors
--
-- Licensed under a BSD-style license <LICENSE-BSD>, Apache License, Version 2.0
-- <LICENSE-APACHE or https://www.apache.org/licenses/LICENSE-2.0>, or the MIT
-- license <LICENSE-MIT or https://opensource.org/licenses/MIT>, at your option.
-- This file may not be copied, modified, or distributed except according to
-- those terms.

module
prelude
public import Init.Core
public import Init.NotationExtra
public import Init.SimpLemmas
public import Init.Data.Nat.Basic
public import Init.Data.Nat.Div.Basic
public import Init.Data.Int.Basic
public import Init.Data.BitVec.BasicAux
public import Init.Data.List.Basic
public import Init.Control.Except
public import Trusted
public import Trusted.MirAst
public import Trusted.MirModel
public import Trusted.MirSemantics
public import Anneal.Framework.StepWp
public import Anneal.MirWp
public import Anneal.MirTotal.Ops
public import Anneal.MirTotal.StepCore
public import Anneal.PureLift.BvLin

public section

namespace Anneal.MirSymExec

open Trusted.MirAst Trusted.MirSemantics Anneal.Framework.StepWp Anneal.MirWp
open Anneal.MirTotal Anneal.PureLift.BvLin

/-!
# Exact depth-bounded `MirTy` equality (`mirTyEqExact`) and `symCheckVal`. (`Anneal.MirSymExec.TyEq`)
-/

/-! ## Part I: Exact Depth-Bounded `MirTy` Equality -/

/-- Elementwise comparison over `List MirTy` returning `none` if any pair
exceeds the element comparison's nesting budget. -/
@[expose] noncomputable def mirTyListEqExact (elemEq : MirTy → MirTy → Option Bool)
    (fs1 fs2 : List MirTy) : Option Bool :=
  List.foldr
    (fun (x : MirTy) (ih : List MirTy → Option Bool) (ys : List MirTy) =>
      match ys with
      | [] => some false
      | y :: tl =>
        match elemEq x y with
        | none => none
        | some false => some false
        | some true => ih tl)
    (fun ys => match ys with | [] => some true | _ :: _ => some false)
    fs1 fs2

private theorem mirTyListEqExact_eq
    (elemEq : MirTy → MirTy → Option Bool)
    (hElem : ∀ a b r, elemEq a b = some r → r = MirTy.beq a b) :
    ∀ (fs1 fs2 : List MirTy) (r : Bool),
      mirTyListEqExact elemEq fs1 fs2 = some r → r = MirTy.beqList fs1 fs2
  | [], [], r, h => by
    cases h
    rfl
  | [], _ :: _, r, h => by
    cases h
    rfl
  | _ :: _, [], r, h => by
    cases h
    rfl
  | x :: xs, y :: ys, r, h => by
    change (match elemEq x y with
      | none => none
      | some false => some false
      | some true => mirTyListEqExact elemEq xs ys) = some r at h
    change r = (MirTy.beq x y && MirTy.beqList xs ys)
    cases hE : elemEq x y with
    | none => rw [hE] at h; cases h
    | some b =>
      rw [hE] at h
      have hB := hElem x y b hE
      rw [← hB]
      cases b with
      | false =>
        cases h
        rfl
      | true =>
        exact mirTyListEqExact_eq elemEq hElem xs ys r h

/-- Exhaustive constructor tag for `MirTy` (`0` `_sparseCasesOn`). -/
@[expose] noncomputable def mirTyTag : MirTy → Nat
  | .bool => 0
  | .int _ _ => 1
  | .unit => 2
  | .never => 3
  | .char => 4
  | .ordering => 5
  | .enum _ => 6
  | .tuple _ => 7
  | .ref _ _ => 8
  | .rawPtr _ _ => 9
  | .slice _ => 10
  | .str => 11
  | .array _ _ => 12
  | .rangeTo _ => 13
  | .rangeFrom _ => 14
  | .range _ => 15
  | .option _ => 16
  | .vec _ => 17
  | .box _ => 18
  | .struct_ _ _ => 19
  | .recAdt _ _ => 20
  | .adtEnum _ _ => 21
  | .nonZero _ _ => 22
  | .float _ => 23
  | .fnDef _ => 24
  | .fnPtr _ => 25
  | .recSelf _ => 26
  | .unsupported => 27

/-- One step of kernel-reducible structural equality on `MirTy`, parameterized
by the recursive element comparator `ih`. Rejecting distinct constructor tags
first via `mirTyTag` avoids generating `_sparseCasesOn` splitters for the
nullary and unmodeled constructors. -/
@[expose] noncomputable def mirTyEqExactStep
    (ih : MirTy → MirTy → Option Bool) (x y : MirTy) : Option Bool :=
  match Nat.beq (mirTyTag x) (mirTyTag y) with
  | false => some false
  | true =>
    match x with
    | .bool | .unit | .never | .char | .ordering | .str | .unsupported =>
      some true
    | .array _ _ | .adtEnum _ _ | .nonZero _ _ | .float _ =>
      none
    | .int w1 s1 =>
      match y with
      | .int w2 s2 => some (intWidthBeqComp w1 w2 && boolBeqComp s1 s2)
      | _ => some false
    | .enum e1 =>
      match y with
      | .enum e2 => some (enumTyBeqComp e1 e2)
      | _ => some false
    | .tuple fs1 =>
      match y with
      | .tuple fs2 => mirTyListEqExact ih fs1 fs2
      | _ => some false
    | .ref m1 p1 =>
      match y with
      | .ref m2 p2 =>
        if mutabilityBeqComp m1 m2 then ih p1 p2 else some false
      | _ => some false
    | .rawPtr m1 p1 =>
      match y with
      | .rawPtr m2 p2 =>
        if mutabilityBeqComp m1 m2 then ih p1 p2 else some false
      | _ => some false
    | .slice e1 =>
      match y with
      | .slice e2 => ih e1 e2
      | _ => some false
    | .rangeTo e1 =>
      match y with
      | .rangeTo e2 => ih e1 e2
      | _ => some false
    | .rangeFrom e1 =>
      match y with
      | .rangeFrom e2 => ih e1 e2
      | _ => some false
    | .range e1 =>
      match y with
      | .range e2 => ih e1 e2
      | _ => some false
    | .option e1 =>
      match y with
      | .option e2 => ih e1 e2
      | _ => some false
    | .vec e1 =>
      match y with
      | .vec e2 => ih e1 e2
      | _ => some false
    | .box e1 =>
      match y with
      | .box e2 => ih e1 e2
      | _ => some false
    | .struct_ l1 fs1 =>
      match y with
      | .struct_ l2 fs2 =>
        if structLayoutBeqComp l1 l2 then mirTyListEqExact ih fs1 fs2
        else some false
      | _ => some false
    | .recAdt i1 d1 =>
      match y with
      | .recAdt i2 d2 => if Nat.beq i1 i2 then ih d1 d2 else some false
      | _ => some false
    | .fnDef i1 =>
      match y with
      | .fnDef i2 => some (Nat.beq i1 i2)
      | _ => some false
    | .fnPtr i1 =>
      match y with
      | .fnPtr i2 => some (Nat.beq i1 i2)
      | _ => some false
    | .recSelf i1 =>
      match y with
      | .recSelf i2 => some (Nat.beq i1 i2)
      | _ => some false

private theorem mirTyEqExactStep_eq
    (ih : MirTy → MirTy → Option Bool)
    (hIh : ∀ a b r, ih a b = some r → r = MirTy.beq a b)
    (a b : MirTy) (r : Bool) (h : mirTyEqExactStep ih a b = some r) :
    r = MirTy.beq a b := by
  dsimp only [mirTyEqExactStep] at h
  cases hTag : Nat.beq (mirTyTag a) (mirTyTag b) with
  | false =>
    rw [hTag] at h
    dsimp only at h
    cases h
    cases hBeq : MirTy.beq a b with
    | false => rfl
    | true =>
      have hEq := mirTy_beq_sound a b hBeq
      subst hEq
      rw [Nat.beq_refl] at hTag
      cases hTag
  | true =>
    rw [hTag] at h
    dsimp only at h
    cases a with
    | bool | unit | never | char | ordering | str | unsupported =>
      cases b <;> first | (cases h; rfl) | cases hTag
    | array _ _ | adtEnum _ _ | nonZero _ _ | float _ =>
      cases h
    | int w1 s1 =>
      cases b with
      | int w2 s2 =>
        change some (intWidthBeqComp w1 w2 && boolBeqComp s1 s2) = some r at h
        cases h; dsimp only [MirTy.beq]; rw [intWidthBeqComp_eq, boolBeqComp_eq]
      | _ => cases h; rfl
    | enum e1 =>
      cases b with
      | enum e2 =>
        change some (enumTyBeqComp e1 e2) = some r at h
        cases h; dsimp only [MirTy.beq]; rw [enumTyBeqComp_eq]
      | _ => cases h; rfl
    | tuple ps1 =>
      cases b with
      | tuple ps2 =>
        exact mirTyListEqExact_eq ih hIh ps1 ps2 r h
      | _ => cases h; rfl
    | ref m1 p1 =>
      cases b with
      | ref m2 p2 =>
        change (if mutabilityBeqComp m1 m2 then ih p1 p2
          else some false) = some r at h
        dsimp only [MirTy.beq]
        rw [← mutabilityBeqComp_eq m1 m2]
        cases hm : mutabilityBeqComp m1 m2 with
        | false => rw [hm] at h; cases h; rfl
        | true => rw [hm] at h; exact hIh p1 p2 r h
      | _ => cases h; rfl
    | rawPtr m1 p1 =>
      cases b with
      | rawPtr m2 p2 =>
        change (if mutabilityBeqComp m1 m2 then ih p1 p2
          else some false) = some r at h
        dsimp only [MirTy.beq]
        rw [← mutabilityBeqComp_eq m1 m2]
        cases hm : mutabilityBeqComp m1 m2 with
        | false => rw [hm] at h; cases h; rfl
        | true => rw [hm] at h; exact hIh p1 p2 r h
      | _ => cases h; rfl
    | slice e1 =>
      cases b with
      | slice e2 => exact hIh e1 e2 r h
      | _ => cases h; rfl
    | rangeTo e1 =>
      cases b with
      | rangeTo e2 => exact hIh e1 e2 r h
      | _ => cases h; rfl
    | rangeFrom e1 =>
      cases b with
      | rangeFrom e2 => exact hIh e1 e2 r h
      | _ => cases h; rfl
    | range e1 =>
      cases b with
      | range e2 => exact hIh e1 e2 r h
      | _ => cases h; rfl
    | option e1 =>
      cases b with
      | option e2 => exact hIh e1 e2 r h
      | _ => cases h; rfl
    | vec e1 =>
      cases b with
      | vec e2 => exact hIh e1 e2 r h
      | _ => cases h; rfl
    | box e1 =>
      cases b with
      | box e2 => exact hIh e1 e2 r h
      | _ => cases h; rfl
    | struct_ l1 fs1 =>
      cases b with
      | struct_ l2 fs2 =>
        change (if structLayoutBeqComp l1 l2 then mirTyListEqExact ih fs1 fs2
          else some false) = some r at h
        dsimp only [MirTy.beq]
        rw [← structLayoutBeqComp_eq l1 l2]
        cases hl : structLayoutBeqComp l1 l2 with
        | false => rw [hl] at h; cases h; rfl
        | true =>
          rw [hl] at h
          exact mirTyListEqExact_eq ih hIh fs1 fs2 r h
      | _ => cases h; rfl
    | recAdt i1 d1 =>
      cases b with
      | recAdt i2 d2 =>
        change (if Nat.beq i1 i2 then ih d1 d2 else some false) = some r at h
        dsimp only [MirTy.beq]
        cases hi : Nat.beq i1 i2 with
        | false => rw [hi] at h; cases h; rfl
        | true => rw [hi] at h; exact hIh d1 d2 r h
      | _ => cases h; rfl
    | fnDef _ | fnPtr _ | recSelf _ =>
      cases b <;> (cases h; rfl)

/-- Kernel-reducible structural equality on `MirTy` via `@Nat.rec` returning
`none` only if `.tuple`, `.ref`, or `.rawPtr` nesting exceeds `fuel`. -/
@[expose] noncomputable def mirTyEqExact (fuel : Nat) (a b : MirTy) : Option Bool :=
  @Nat.rec (fun _ => MirTy → MirTy → Option Bool)
    (mirTyEqExactStep (fun _ _ => none))
    (fun _ ih => mirTyEqExactStep ih)
    fuel a b

/-- Unconditional soundness of `mirTyEqExact` against `MirTy.beq`. -/
theorem mirTyEqExact_eq :
    ∀ (fuel : Nat) (a b : MirTy) (r : Bool),
      mirTyEqExact fuel a b = some r → r = MirTy.beq a b
  | 0, a, b, r, h =>
    mirTyEqExactStep_eq (fun _ _ => none) (fun _ _ _ hc => by cases hc) a b r h
  | fuel + 1, a, b, r, h =>
    mirTyEqExactStep_eq (mirTyEqExact fuel) (mirTyEqExact_eq fuel) a b r h

/-- Kernel-reducible `checkVal` mirror returning `none` only if `ty`
nesting exceeds `fuel`. -/
@[expose] noncomputable def symCheckVal (fuel : Nat) (v : Val) (ty : MirTy) : Option Bool :=
  match valTy?Comp v with
  | some vTy => mirTyEqExact fuel vTy ty
  | none => some false

/-- Unconditional soundness of `symCheckVal` against `checkVal`. -/
theorem symCheckVal_eq {fuel : Nat} {v : Val} {ty : MirTy} {r : Bool}
    (h : symCheckVal fuel v ty = some r) : r = checkVal v ty := by
  unfold symCheckVal at h
  unfold checkVal
  rw [← valTy?Comp_eq]
  cases hTy : valTy?Comp v with
  | none => rw [hTy] at h; cases h; rfl
  | some vTy =>
    rw [hTy] at h
    exact mirTyEqExact_eq fuel vTy ty r h

end Anneal.MirSymExec

end
