import Std

/-! One fixed, normalized text selection. A cursor starts exactly where the
    preceding page ended. A zero share defers delivery without moving it.
    Track one already parsed citation occurrence, before target deduplication.
    Both source positions and the closing boundary are zero-based, end-exclusive. -/
namespace Wiki.Window

structure Frame where
  start : Nat
  size : Nat
  visible : Bool

def Frame.positions (f : Frame) : List Nat := List.range' f.start f.size

def frames (limit origin left right pos : Nat) : List Nat → List Frame
  | [] => []
  | b :: bs =>
    if pos < limit then
      let n := min (limit - pos) b
      let visible := decide (origin ≤ left ∧ pos < right ∧ right ≤ pos + n)
      ⟨pos, n, visible⟩ :: frames limit origin left right (pos + n) bs
    else []

/-- A list of budgets delivers exactly the requested positions, in order,
    even if the first or any subsequent page was deferred. -/
theorem positions (limit origin left right pos : Nat) (bs : List Nat) :
    (frames limit origin left right pos bs).flatMap Frame.positions =
      List.range' pos (min (limit - pos) bs.sum) := by
  induction bs generalizing pos with
  | nil => simp [frames]
  | cons b bs ih =>
    rw [frames]
    split
    · simp only [List.flatMap_cons, Frame.positions, ih, List.range'_append_1, List.sum_cons]
      congr 1
      omega
    · have h : limit - pos = 0 := by omega
      simp [h]

/-- With sufficient shares the suffix is delivered once, without gaps. -/
theorem complete (limit origin left right : Nat) (bs : List Nat)
    (enough : limit - origin ≤ bs.sum) :
    (frames limit origin left right origin bs).flatMap Frame.positions =
      List.range' origin (limit - origin) := by
  rw [positions, Nat.min_eq_left enough]

theorem visibility (limit origin left right pos : Nat) (bs : List Nat) :
    (frames limit origin left right pos bs).countP Frame.visible =
      if origin ≤ left ∧ pos < right ∧ right ≤ min limit (pos + bs.sum) then 1 else 0 := by
  induction bs generalizing pos with
  | nil =>
    simp only [frames, List.countP_nil, List.sum_nil]
    split <;> omega
  | cons b bs ih =>
    rw [frames]
    split
    · simp only [List.countP_cons, ih, decide_eq_true_eq, List.sum_cons]
      repeat' first | omega | split
    · simp only [List.countP_nil]
      split <;> omega

/-- If an occurrence fits in the selection then exactly one page may expose
    it, and none may expose it if we jumped into or past the opening. -/
theorem whole_link (limit origin left right : Nat) (bs : List Nat)
    (ordered : left < right) (fits : right ≤ limit) (enough : limit - origin ≤ bs.sum) :
    (frames limit origin left right origin bs).countP Frame.visible =
      if origin ≤ left then 1 else 0 := by
  rw [visibility]
  repeat' first | omega | split

def guarded (revision expected limit origin left right : Nat) (bs : List Nat) :
    Option (List Frame) :=
  if revision = expected then some (frames limit origin left right origin bs) else none

theorem conflict_iff (revision expected limit origin left right : Nat) (bs : List Nat) :
    guarded revision expected limit origin left right bs = none ↔ revision ≠ expected := by
  simp [guarded]

end Wiki.Window
