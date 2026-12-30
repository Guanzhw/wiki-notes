import Std

/-! A discrete score denotes an equivalence class of the final per-query scores.
    The second key is the location's position in the original scan. -/
namespace Wiki.Rank

structure Hit where
  score : Nat
  ordinal : Nat

def precedes (a b : Hit) : Bool :=
  decide (b.score < a.score ∨ a.score = b.score ∧ a.ordinal ≤ b.ordinal)

def earlierTie (x a : Hit) : Bool :=
  decide (a.score = x.score ∧ a.ordinal < x.ordinal)

theorem transitive (a b c : Hit) : precedes a b → precedes b c → precedes a c := by
  simp only [precedes, decide_eq_true_eq]
  omega

theorem total (a b : Hit) : precedes a b || precedes b a := by
  simp only [Bool.or_eq_true, precedes, decide_eq_true_eq]
  omega

theorem antisymm (a b : Hit) : precedes a b → precedes b a → a = b := by
  cases a
  cases b
  simp only [precedes, decide_eq_true_eq, Hit.mk.injEq]
  omega

theorem sort_filter (xs : List Hit) (keep : Hit → Bool) :
    (xs.filter keep).mergeSort precedes = (xs.mergeSort precedes).filter keep := by
  exact List.Perm.eq_of_sorted (fun a b _ _ => antisymm a b)
    (List.sorted_mergeSort transitive total _)
    ((List.sorted_mergeSort transitive total xs).filter keep)
    ((List.mergeSort_perm _ _).trans (((List.mergeSort_perm xs precedes).filter keep).symm))

-- A discarded row has enough predecessors of equal score to fill the prefix.
def witnesses (xs : List Hit) (keep : Hit → Bool) (k : Nat) : Prop :=
  ∀ x ∈ xs, keep x = false → k ≤ (xs.filter (earlierTie x)).length

theorem before_drop (xs : List Hit) (keep : Hit → Bool) (k : Nat)
    (h : witnesses xs keep k) (front back : List Hit) (x : Hit)
    (e : xs.mergeSort precedes = front ++ x :: back) (d : keep x = false) :
    k ≤ front.length := by
  have s := List.sorted_mergeSort transitive total xs
  have p := List.mergeSort_perm xs precedes
  rw [e] at s p
  have bound := h x (p.subset (by simp)) d
  rw [← (p.filter (earlierTie x)).length_eq, List.filter_append] at bound
  have noneLater : (x :: back).filter (earlierTie x) = [] := by
    apply List.filter_eq_nil_iff.mpr
    intro a ha
    have rel : precedes x a := by
      rcases List.mem_cons.mp ha with rfl | m
      · simp [precedes]
      · exact (List.pairwise_cons.mp (List.pairwise_append.mp s).2.1).1 a m
    simp only [precedes, decide_eq_true_eq] at rel
    simp [earlierTie]
    omega
  rw [noneLater, List.append_nil] at bound
  exact Nat.le_trans bound (List.length_filter_le _ _)

theorem take_kept (xs : List Hit) (keep : Hit → Bool) (k : Nat)
    (h : ∀ front back x, xs = front ++ x :: back → keep x = false → k ≤ front.length) :
    (xs.filter keep).take k = xs.take k := by
  induction xs generalizing k with
  | nil => simp
  | cons x xs ih =>
    cases k with
    | zero => simp
    | succ n =>
      have kept : keep x = true := by
        cases hk : keep x with
        | true => rfl
        | false => exact False.elim (by simpa using h [] xs x rfl hk)
      have tail : ∀ front back y, xs = front ++ y :: back → keep y = false → n ≤ front.length := by
        intro front back y e d
        exact Nat.le_of_succ_le_succ (h (x :: front) back y (by simp [e]) d)
      simp [kept, ih n tail]

theorem kept_prefix (xs : List Hit) (keep : Hit → Bool) (k : Nat) (h : witnesses xs keep k) :
    ((xs.filter keep).mergeSort precedes).take k = (xs.mergeSort precedes).take k := by
  rw [sort_filter]
  exact take_kept _ _ _ (before_drop xs keep k h)

theorem page (xs : List Hit) (keep : Hit → Bool) (offset limit : Nat)
    (h : witnesses xs keep (offset + limit + 1)) :
    ((((xs.filter keep).mergeSort precedes).drop offset).take limit =
      ((xs.mergeSort precedes).drop offset).take limit) ∧
    (offset + limit < (xs.filter keep).length ↔ offset + limit < xs.length) := by
  have e := kept_prefix _ _ _ h
  constructor
  · have f := congrArg (fun l : List Hit => (l.drop offset).take limit) e
    have n : offset + limit + 1 - offset = limit + 1 := by omega
    simp [List.drop_take, n, List.take_take, Nat.min_eq_left] at f
    exact f
  · have lengths := congrArg List.length e
    simp only [List.length_take, List.length_mergeSort] at lengths
    omega

-- Unpruned reference for the fixed-width, one-token-frequency test corpus.
def reference (scores : List Nat) (offset limit : Nat) : List Nat × Bool :=
  let input := (scores.zipIdx 1).map (fun row => Hit.mk row.1 row.2)
  let visible := ((input.mergeSort precedes).drop offset).take limit
  (visible.map Hit.ordinal, decide (offset + limit < scores.length))

end Wiki.Rank
