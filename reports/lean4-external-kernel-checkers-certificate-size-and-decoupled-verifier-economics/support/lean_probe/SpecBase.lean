namespace SpecBase

/-- Bounded ring-buffer header modeling a verified systems state transition. -/
structure RingState where
  cap : Nat
  head : Nat
  len : Nat
  deriving DecidableEq

/-- Well-formedness invariant on a ring-buffer header. -/
def RingState.valid (s : RingState) : Prop :=
  0 < s.cap ∧ s.head < s.cap ∧ s.len ≤ s.cap

/-- Advance cursor modulo capacity. -/
def nextIdx (idx cap : Nat) : Nat :=
  if idx + 1 < cap then idx + 1 else 0

/-- Push one element if space remains. -/
def RingState.push (s : RingState) : RingState :=
  if s.len < s.cap then
    { s with len := s.len + 1 }
  else
    s

/-- Pop one element if non-empty. -/
def RingState.pop (s : RingState) : RingState :=
  if 0 < s.len then
    { s with head := nextIdx s.head s.cap, len := s.len - 1 }
  else
    s

/-- Operations on the ring buffer. -/
inductive Op where
  | push
  | pop
  | pushPop
  | reset
  deriving DecidableEq

def RingState.applyOp (s : RingState) : Op → RingState
  | .push => s.push
  | .pop => s.pop
  | .pushPop => (s.push).pop
  | .reset => { s with head := 0, len := 0 }

def RingState.run (s : RingState) : List Op → RingState
  | [] => s
  | op :: ops => (s.applyOp op).run ops

/-- Abstract occupancy equivalence relation (exercises Quotients in kernel). -/
def sameOccupancy (a b : RingState) : Prop :=
  a.cap = b.cap ∧ a.len = b.len

abbrev OccupancyClass := Quot sameOccupancy

def occupancyLen (q : OccupancyClass) : Nat :=
  Quot.lift (fun s => s.len) (fun _ _ h => h.2) q

/-- End-to-end verification target claim built strictly inside SpecBase. -/
def Claim : Prop :=
  (∀ (s : RingState) (ops : List Op), s.valid → (s.run ops).valid) ∧
  (∀ (s : RingState) (ops : List Op), (s.run ops).cap = s.cap) ∧
  (∀ (a b : RingState), sameOccupancy a b →
    occupancyLen (Quot.mk sameOccupancy a) = occupancyLen (Quot.mk sameOccupancy b)) ∧
  (∀ (n : Nat), n < 64 →
    let s0 : RingState := { cap := 64, head := 0, len := n }
    (s0.push.pop).len = n)

end SpecBase
