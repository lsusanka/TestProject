import Mathlib.Combinatorics.SimpleGraph.DegreeSum

/-!
Mathlib trial.  Two classical facts about finite graphs, each taken from Mathlib.

The purpose is not the mathematics.  It is to see GitHub rebuild a project that
depends on Mathlib.
-/

namespace Trial

variable {V : Type*} [Fintype V] (G : SimpleGraph V) [DecidableRel G.Adj]

/-- The degrees add up to twice the number of edges. -/
theorem degree_sum : ∑ v, G.degree v = 2 * G.edgeFinset.card := by
  exact G.sum_degrees_eq_twice_card_edges

/-- A finite graph has an even number of vertices of odd degree. -/
theorem odd_degrees : Even (Finset.univ.filter fun v => Odd (G.degree v)).card := by
  exact G.even_card_odd_degree_vertices

end Trial

#print axioms Trial.degree_sum
#print axioms Trial.odd_degrees
