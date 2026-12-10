import SpecBase
import Helpers

namespace Expected

theorem verified : SpecBase.Claim := by
  have _ := Helpers.linear_arith_batch_1 10 20 30 40 (by omega) (by omega) (by omega) (by omega)
  have _ := Helpers.linear_arith_batch_2 60 60 50 50 (by omega) (by omega) (by omega) (by omega)
  have _ := Helpers.linear_arith_batch_3 10 20 30 (by omega) (by omega) (by omega)
  have _ := Helpers.bitvec_bounds_batch 10#32 20#32 (by decide) (by decide)
  have _ := Helpers.finite_table_check
  have _ := Helpers.ring_eta_check { cap := 64, head := 0, len := 0 }
  exact ⟨Helpers.run_valid, Helpers.run_cap, Helpers.occupancy_sound, Helpers.push_pop_len_64⟩

end Expected
