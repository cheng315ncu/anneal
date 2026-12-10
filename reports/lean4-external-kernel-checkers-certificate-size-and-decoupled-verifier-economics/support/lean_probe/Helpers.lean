import SpecBase

namespace Helpers

open SpecBase

theorem nextIdx_lt (idx cap : Nat) (hcap : 0 < cap) : nextIdx idx cap < cap := by
  unfold nextIdx
  split <;> omega

theorem push_valid (s : RingState) (h : s.valid) : s.push.valid := by
  rcases h with ⟨hcap, hhead, hlen⟩
  unfold RingState.push RingState.valid
  split <;> simp_all <;> omega

theorem pop_valid (s : RingState) (h : s.valid) : s.pop.valid := by
  rcases h with ⟨hcap, hhead, hlen⟩
  unfold RingState.pop RingState.valid
  split
  · refine ⟨hcap, nextIdx_lt s.head s.cap hcap, ?_⟩
    dsimp only
    omega
  · exact ⟨hcap, hhead, hlen⟩

theorem reset_valid (s : RingState) (h : s.valid) :
    (s.applyOp .reset).valid := by
  rcases h with ⟨hcap, _, _⟩
  simp [RingState.applyOp, RingState.valid]
  exact hcap

theorem applyOp_valid (s : RingState) (op : Op) (h : s.valid) :
    (s.applyOp op).valid := by
  cases op with
  | push => exact push_valid s h
  | pop => exact pop_valid s h
  | pushPop => exact pop_valid s.push (push_valid s h)
  | reset => exact reset_valid s h

theorem run_valid (s : RingState) (ops : List Op) (h : s.valid) :
    (s.run ops).valid := by
  induction ops generalizing s with
  | nil => exact h
  | cons op rest ih =>
    exact ih (s.applyOp op) (applyOp_valid s op h)

theorem push_cap (s : RingState) : s.push.cap = s.cap := by
  unfold RingState.push
  split <;> rfl

theorem pop_cap (s : RingState) : s.pop.cap = s.cap := by
  unfold RingState.pop
  split <;> rfl

theorem applyOp_cap (s : RingState) (op : Op) : (s.applyOp op).cap = s.cap := by
  cases op with
  | push => exact push_cap s
  | pop => exact pop_cap s
  | pushPop => simp [RingState.applyOp, pop_cap, push_cap]
  | reset => rfl

theorem run_cap (s : RingState) (ops : List Op) : (s.run ops).cap = s.cap := by
  induction ops generalizing s with
  | nil => rfl
  | cons op rest ih =>
    simp [RingState.run, ih, applyOp_cap]

theorem occupancy_sound (a b : RingState) (h : sameOccupancy a b) :
    occupancyLen (Quot.mk sameOccupancy a) = occupancyLen (Quot.mk sameOccupancy b) := by
  exact congrArg occupancyLen (Quot.sound h)

theorem push_pop_len_64 (n : Nat) (hn : n < 64) :
    ({ cap := 64, head := 0, len := n } : RingState).push.pop.len = n := by
  unfold RingState.push RingState.pop
  have h1 : n < 64 := hn
  have h2 : 0 < n + 1 := by omega
  simp [h1, h2]

-- Additional tactic-elaborated arithmetic & list invariants to give realistic
-- elaboration work vs kernel replay ratio.
theorem linear_arith_batch_1 (a b c d : Nat) (h1 : a + b ≤ 1000) (h2 : c + d ≤ 1000)
    (h3 : a ≤ c + 50) (h4 : d ≤ b + 50) :
    a + d ≤ c + b + 100 ∧ a + b + c + d ≤ 2000 := by
  omega

theorem linear_arith_batch_2 (x y z w : Nat) (h1 : 2 * x + 3 * y ≤ 600)
    (h2 : x + y ≥ 100) (h3 : z ≤ x) (h4 : w ≤ y) :
    2 * z + 3 * w ≤ 600 ∧ z + w ≤ 300 := by
  omega

theorem linear_arith_batch_3 (k m n : Nat) (hk : k < 256) (hm : m < 256) (hn : n < 256) :
    (k + m + n) / 3 < 256 ∧ (k + m) % 256 < 256 ∧ (m + n) % 256 < 256 := by
  omega

theorem bitvec_bounds_batch (x y : BitVec 32) (hx : x.toNat < 1000) (hy : y.toNat < 1000) :
    (x + y).toNat = x.toNat + y.toNat ∧ (x + y).toNat < 2000 := by
  have hlt : x.toNat + y.toNat < 2 ^ 32 := by omega
  have hadd : (x + y).toNat = (x.toNat + y.toNat) % 2 ^ 32 := BitVec.toNat_add x y
  rw [hadd, Nat.mod_eq_of_lt hlt]
  omega

theorem finite_table_check :
    (List.range 64).all (fun n =>
      let s : RingState := { cap := 64, head := n % 64, len := n }
      (s.push.pop).len == n && (s.applyOp .reset).len == 0) = true := by
  decide

theorem ring_eta_check (s : RingState) :
    ({ cap := s.cap, head := s.head, len := s.len } : RingState) = s := rfl

end Helpers
