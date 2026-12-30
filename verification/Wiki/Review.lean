import Std

/-! A completed review advances its baseline to the snapshot observed at launch.
    The model covers the per-ref projection once a baseline exists. -/
namespace Wiki.Review

abbrev State := Nat → Option Nat

inductive Change where
  | added (revision : Nat)
  | updated (revision : Nat)
  | missing

def difference : Option Nat → Option Nat → Option Change
  | none, none => none
  | none, some v => some (.added v)
  | some _, none => some .missing
  | some v, some w => if v = w then none else some (.updated w)

def replay (old : Option Nat) : Option Change → Option Nat
  | none => old
  | some (.added v) | some (.updated v) => some v
  | some .missing => none

theorem silent_iff (old now : Option Nat) :
    difference old now = none ↔ old = now := by
  cases old <;> cases now <;> simp [difference]

theorem recovers (old now : Option Nat) :
    replay old (difference old now) = now := by
  cases old <;> cases now <;> simp [difference, replay]
  split <;> simp_all

theorem reconstruct (before now : State) :
    (fun id => replay (before id) (difference (before id) (now id))) = now := by
  funext id
  exact recovers (before id) (now id)

def finish (before start : State) (success : Bool) : State :=
  if success then start else before

theorem intervening_write (before start now : State) (id : Nat) (changed : start id ≠ now id) :
    difference (finish before start true id) (now id) ≠ none := by
  exact fun h => changed ((silent_iff _ _).mp h)

theorem failed_review (before start now : State) (id : Nat) :
    difference (finish before start false id) (now id) = difference (before id) (now id) := rfl

end Wiki.Review
