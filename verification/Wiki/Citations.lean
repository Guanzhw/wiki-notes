import Std

/-! One snapshot, after resolving local line references and checking each binding.
    A target includes its fragment. We model the portion for which the reader has
    enough budget and depth. Order and the first valid witness are not observable. -/
namespace Wiki

structure Edge where
  owner : Nat
  target : Nat
  stale : Bool
  deriving DecidableEq

inductive Event where
  | text (target : Nat)
  | warning (owner target : Nat)
  deriving DecidableEq, Repr

def classify (e : Edge) : Event :=
  if e.stale then .warning e.owner e.target else .text e.target

/-- Deduplicate the observations *after* checking ownership. -/
def report : List Edge → List Event
  | [] => []
  | e :: es =>
    let rest := report es
    if classify e ∈ rest then rest else classify e :: rest

theorem report_mem (x : Event) (es : List Edge) :
    x ∈ report es ↔ x ∈ es.map classify := by
  induction es with
  | nil => simp [report]
  | cons e es ih =>
    rw [report]
    simp only [List.map_cons, List.mem_cons, ← ih]
    split
    · next h =>
      constructor
      · exact Or.inr
      · rintro (rfl | hx) <;> assumption
    · exact List.mem_cons

theorem count_report (x : Event) (es : List Edge) :
    (report es).count x = if x ∈ es.map classify then 1 else 0 := by
  induction es with
  | nil => simp [report]
  | cons e es ih =>
    rw [report, List.map_cons]
    by_cases h : x = classify e
    · subst x
      split
      · next h' => simp [ih, (report_mem _ _).mp h']
      · next h' => simp [List.count_eq_zero_of_not_mem h']
    · split <;> simp [ih, h, Ne.symm h]

theorem order_independent {xs ys : List Edge} (h : xs.Perm ys) :
    (report xs).Perm (report ys) := by
  apply List.perm_iff_count.mpr
  intro x
  simp only [count_report, (h.map classify).mem_iff]

theorem valid_once {es : List Edge} {owner target : Nat}
    (h : ⟨owner, target, false⟩ ∈ es) : (report es).count (.text target) = 1 := by
  rw [count_report]
  exact if_pos (List.mem_map.mpr ⟨_, h, rfl⟩)

theorem warning_once {es : List Edge} {owner target : Nat}
    (h : ⟨owner, target, true⟩ ∈ es) : (report es).count (.warning owner target) = 1 := by
  rw [count_report]
  exact if_pos (List.mem_map.mpr ⟨_, h, rfl⟩)

theorem no_unverified_text {es : List Edge} {target : Nat}
    (h : ∀ owner, Edge.mk owner target false ∉ es) : .text target ∉ report es := by
  rw [report_mem, List.mem_map]
  rintro ⟨⟨owner, t, stale⟩, hm, he⟩
  cases stale <;> simp [classify] at he
  exact h owner (he ▸ hm)

end Wiki
