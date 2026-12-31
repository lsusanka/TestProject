/-
Preview problem.  Stage 2: complete.  No proof is missing.

Claim.  Let ⊗ be an associative operation on G.  Suppose some eL satisfies
eL ⊗ g = g for all g, and every g has some gL with gL ⊗ g = eL.
Then G is a group under ⊗.

Put the cursor on any line of a proof.  The Infoview shows what is known
and what remains to be shown at that point.
-/

namespace Preview

universe u

/-- A type `G` with a binary operation, written `a ⊗ b`.
In VS Code, type ⊗ as \otimes. -/
class Op (G : Type u) where
  /-- the operation -/
  op : G → G → G

infixl:70 " ⊗ " => Op.op

/-- Worked example: the integers, with addition as the operation. -/
instance : Op Int := ⟨fun a b => a + b⟩

example : (2 : Int) ⊗ 3 = 5 := rfl

variable {G : Type u} [Op G]

/-- Lemma 1.  If `x ⊗ x = x` then `x = e`.
Paper: Lemma 1 -/
theorem idempotent_eq_e
    (assoc : ∀ a b c : G, (a ⊗ b) ⊗ c = a ⊗ (b ⊗ c))
    (e : G)
    (left_id : ∀ g : G, e ⊗ g = g)
    (left_inv : ∀ g : G, ∃ g' : G, g' ⊗ g = e)
    (x : G) (hx : x ⊗ x = x) :
    x = e := by
  -- choose a left inverse x' of x
  obtain ⟨x', hx'⟩ := left_inv x
  calc x = e ⊗ x          := (left_id x).symm
    _ = (x' ⊗ x) ⊗ x      := by rw [hx']
    _ = x' ⊗ (x ⊗ x)      := assoc x' x x
    _ = x' ⊗ x            := by rw [hx]
    _ = e                 := hx'

/-- Lemma 2.  A left inverse is also a right inverse.
Paper: Lemma 2 -/
theorem left_inv_is_right_inv
    (assoc : ∀ a b c : G, (a ⊗ b) ⊗ c = a ⊗ (b ⊗ c))
    (e : G)
    (left_id : ∀ g : G, e ⊗ g = g)
    (left_inv : ∀ g : G, ∃ g' : G, g' ⊗ g = e)
    (g g' : G) (h : g' ⊗ g = e) :
    g ⊗ g' = e := by
  -- by Lemma 1 it is enough to show that g ⊗ g' is idempotent
  apply idempotent_eq_e assoc e left_id left_inv
  calc (g ⊗ g') ⊗ (g ⊗ g')
      = g ⊗ (g' ⊗ (g ⊗ g'))   := assoc g g' (g ⊗ g')
    _ = g ⊗ ((g' ⊗ g) ⊗ g')   := by rw [assoc g' g g']
    _ = g ⊗ (e ⊗ g')          := by rw [h]
    _ = g ⊗ g'                := by rw [left_id g']

/-- Lemma 3.  The left identity is also a right identity.
Paper: Lemma 3 -/
theorem e_is_right_id
    (assoc : ∀ a b c : G, (a ⊗ b) ⊗ c = a ⊗ (b ⊗ c))
    (e : G)
    (left_id : ∀ g : G, e ⊗ g = g)
    (left_inv : ∀ g : G, ∃ g' : G, g' ⊗ g = e)
    (g : G) :
    g ⊗ e = g := by
  -- choose a left inverse g' of g; by Lemma 2 it is a right inverse too
  obtain ⟨g', h⟩ := left_inv g
  have h' : g ⊗ g' = e := left_inv_is_right_inv assoc e left_id left_inv g g' h
  calc g ⊗ e = g ⊗ (g' ⊗ g)  := by rw [h]
    _ = (g ⊗ g') ⊗ g         := (assoc g g' g).symm
    _ = e ⊗ g                := by rw [h']
    _ = g                    := left_id g

/-- Theorem.  A semigroup with a left identity and left inverses is a group.
Paper: Theorem -/
theorem left_group
    (assoc : ∀ a b c : G, (a ⊗ b) ⊗ c = a ⊗ (b ⊗ c))
    (h : ∃ eL : G, (∀ g : G, eL ⊗ g = g) ∧ (∀ g : G, ∃ gL : G, gL ⊗ g = eL)) :
    ∃ e : G, (∀ g : G, e ⊗ g = g ∧ g ⊗ e = g) ∧
             (∀ g : G, ∃ g' : G, g' ⊗ g = e ∧ g ⊗ g' = e) := by
  -- name the left identity and the two facts about it
  obtain ⟨e, left_id, left_inv⟩ := h
  -- the same e works; two things remain to be shown
  refine ⟨e, ?_, ?_⟩
  · -- e is a two-sided identity
    intro g
    exact ⟨left_id g, e_is_right_id assoc e left_id left_inv g⟩
  · -- every g has a two-sided inverse
    intro g
    obtain ⟨g', hg'⟩ := left_inv g
    exact ⟨g', hg', left_inv_is_right_inv assoc e left_id left_inv g g' hg'⟩

end Preview

-- Which axioms does each result depend on?
#print axioms Preview.idempotent_eq_e
#print axioms Preview.left_inv_is_right_inv
#print axioms Preview.e_is_right_id
#print axioms Preview.left_group
