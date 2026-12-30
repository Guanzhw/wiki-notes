import Std

/-! Character budgets after per-item selections and caps. The executable model
    uses a descending search for a feasible water level. Python uses bisection. -/
namespace Wiki.Budget

def spend (xs : List Nat) (q : Nat) : Nat :=
  (xs.map (fun n => min n q)).sum

def level (xs : List Nat) (b : Nat) : Nat → Nat
  | 0 => 0
  | k + 1 => if spend xs (k + 1) ≤ b then k + 1 else level xs b k

def split (q : Nat) : List Nat → Nat → List Nat
  | [], _ => []
  | n :: ns, r =>
    if n ≤ q then n :: split q ns r
    else (q + min 1 r) :: split q ns (r - 1)

def allocate (xs : List Nat) (b : Nat) : List Nat :=
  let q := level xs b xs.sum
  split q xs (b - spend xs q)

theorem feasible (xs : List Nat) (b k : Nat) :
    let q := level xs b k
    spend xs q ≤ b ∧ (q = k ∨ b < spend xs (q + 1)) := by
  induction k with
  | zero =>
    have h : spend xs 0 = 0 := by
      induction xs with
      | nil => rfl
      | cons a t ih => simp [spend] at ih ⊢; exact ih
    simp [level, h]
  | succ k ih =>
    simp only [level]
    split
    · exact ⟨by assumption, Or.inl rfl⟩
    · dsimp only at ih ⊢
      exact ⟨ih.1, Or.inr (ih.2.elim (fun e => by rw [e]; omega) id)⟩

theorem capped (xs : List Nat) (q : Nat) :
    spend xs q ≤ xs.sum ∧ (xs.sum ≤ q → spend xs q = xs.sum) := by
  induction xs with
  | nil => simp [spend]
  | cons a t ih =>
    simp only [spend, List.map_cons, List.sum_cons] at ih ⊢
    omega

theorem monotone (xs : List Nat) (q : Nat) : spend xs q ≤ spend xs (q + 1) := by
  induction xs with
  | nil => exact Nat.le_refl _
  | cons a t ih =>
    simp only [spend, List.map_cons, List.sum_cons] at ih ⊢
    omega

theorem splitSum (xs : List Nat) (q r : Nat) :
    (split q xs r).sum = min (spend xs q + r) (spend xs (q + 1)) := by
  induction xs generalizing r with
  | nil => simp [split, spend]
  | cons a t ih =>
    have ht := monotone t q
    have step (k : Nat) : spend (a :: t) k = min a k + spend t k := by simp [spend]
    simp only [split, step]
    split <;> simp only [List.sum_cons, ih] <;> omega

def within (q : Nat) : List Nat → List Nat → Prop
  | [], [] => True
  | n :: ns, x :: xs => (min n q ≤ x ∧ x ≤ min n (q + 1)) ∧ within q ns xs
  | _, _ => False

/-- No missing or extra items. Every unmet request gets the common level
    or one more, and every satisfied request receives exactly its demand. -/
theorem fair (xs : List Nat) (q r : Nat) :
    within q xs (split q xs r) := by
  induction xs generalizing r with
  | nil => exact True.intro
  | cons a t ih =>
    simp only [split]
    split <;> simp only [within] <;> exact ⟨by omega, ih _⟩

/-- Spend the whole pool unless the selected texts actually run out. -/
theorem conservation (xs : List Nat) (b : Nat) :
    (allocate xs b).sum = min b xs.sum := by
  unfold allocate
  let q := level xs b xs.sum
  have h : spend xs q ≤ b ∧ (q = xs.sum ∨ b < spend xs (q + 1)) := feasible xs b xs.sum
  change (split q xs (b - spend xs q)).sum = _
  rw [splitSum]
  have c := capped xs (q + 1)
  omega

end Wiki.Budget
