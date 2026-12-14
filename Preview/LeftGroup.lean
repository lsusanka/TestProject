/-
Preview problem.  Stage 1: formal statements only.  Every proof is still missing.

Claim.  Let ⊗ be an associative operation on G.  Suppose some eL satisfies
eL ⊗ g = g for all g, and every g has some gL with gL ⊗ g = eL.
Then G is a group under ⊗.

Each `sorry` stands for a missing proof, and Lean gives a warning for it.
-/

namespace Preview

universe u

/-- A type `G` with a binary operation, written `a ⊗ b`.
In VS Code, type ⊗ as \otimes. -/
class Op (G : Type u) where
  /-- the operation -/
  op : G → G → G

infixl:70 " ⊗ " => Op.op

variable {G : Type u} [Op G]

/-- Lemma 1.  If `x ⊗ x = x` then `x = e`. -/
theorem idempotent_eq_e
    (assoc : ∀ a b c : G, (a ⊗ b) ⊗ c = a ⊗ (b ⊗ c))
    (e : G)
    (left_id : ∀ g : G, e ⊗ g = g)
    (left_inv : ∀ g : G, ∃ g' : G, g' ⊗ g = e)
    (x : G) (hx : x ⊗ x = x) :
    x = e := by
  sorry

/-- Lemma 2.  A left inverse is also a right inverse. -/
theorem left_inv_is_right_inv
    (assoc : ∀ a b c : G, (a ⊗ b) ⊗ c = a ⊗ (b ⊗ c))
    (e : G)
    (left_id : ∀ g : G, e ⊗ g = g)
    (left_inv : ∀ g : G, ∃ g' : G, g' ⊗ g = e)
    (g g' : G) (h : g' ⊗ g = e) :
    g ⊗ g' = e := by
  sorry

/-- Lemma 3.  The left identity is also a right identity. -/
theorem e_is_right_id
    (assoc : ∀ a b c : G, (a ⊗ b) ⊗ c = a ⊗ (b ⊗ c))
    (e : G)
    (left_id : ∀ g : G, e ⊗ g = g)
    (left_inv : ∀ g : G, ∃ g' : G, g' ⊗ g = e)
    (g : G) :
    g ⊗ e = g := by
  sorry

/-- Theorem.  A semigroup with a left identity and left inverses is a group. -/
theorem left_group
    (assoc : ∀ a b c : G, (a ⊗ b) ⊗ c = a ⊗ (b ⊗ c))
    (h : ∃ eL : G, (∀ g : G, eL ⊗ g = g) ∧ (∀ g : G, ∃ gL : G, gL ⊗ g = eL)) :
    ∃ e : G, (∀ g : G, e ⊗ g = g ∧ g ⊗ e = g) ∧
             (∀ g : G, ∃ g' : G, g' ⊗ g = e ∧ g ⊗ g' = e) := by
  sorry

end Preview
