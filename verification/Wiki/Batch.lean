import Std

/-! Atomic edits to existing pages in a single project. Bodies and refs are
    opaque IDs, not substrings. Revisions are read from a serialized snapshot. -/
namespace Wiki.Batch

structure Page where
  revision : Nat
  body : Nat
  deriving DecidableEq

abbrev Pages := Nat → Page
abbrev Guards := List (Nat × Nat)

structure Edit where
  ref : Nat
  before : Nat
  after : Nat
  expected : Option Nat
  checking : Bool
  deriving DecidableEq

structure Manifest where
  guards : Guards
  edits : List Edit
  deriving DecidableEq

inductive Item where
  | ok (revision : Nat)
  | revision (current : Nat)
  | missing (current : Nat)
  | rolledBack
  deriving DecidableEq, Repr

def Item.success : Item → Bool
  | .ok _ => true
  | _ => false

def replace (pages : Pages) (ref : Nat) (value : Page) : Pages :=
  fun k => if k = ref then value else pages k

def permits (guard : Option Nat) (actual : Nat) : Bool :=
  guard.all (· == actual)

/-- Batch guards use the initial snapshot. Step guards include earlier edits. -/
def step (start : Pages) (guards : Guards) (pages : Pages) (e : Edit) : Pages × Item :=
  let initial := start e.ref
  let old := pages e.ref
  if !permits (guards.lookup e.ref) initial.revision then
    (pages, .revision initial.revision)
  else if !permits e.expected old.revision then
    (pages, .revision old.revision)
  else if e.checking then (pages, .ok old.revision)
  else if old.body != e.before then (pages, .missing old.revision)
  else if old.body == e.after then (pages, .ok old.revision)
  else (replace pages e.ref ⟨old.revision + 1, e.after⟩, .ok (old.revision + 1))

structure Stage where
  pages : Pages
  items : List Item

/-- Continue after errors to diagnose every slot. Tentative pages stay local. -/
def run (start : Pages) (guards : Guards) (pages : Pages) : List Edit → Stage
  | [] => ⟨pages, []⟩
  | e :: es =>
    let (next, item) := step start guards pages e
    let rest := run start guards next es
    ⟨rest.pages, item :: rest.items⟩

def rollback : Item → Item
  | .ok _ => .rolledBack
  | err => err

structure Store where
  pages : Pages
  cache : Nat → Option (Manifest × List Item)

inductive Status where
  | committed | replayed | aborted | preview | keyMismatch
  deriving DecidableEq, Repr

structure Result where
  store : Store
  status : Status
  items : List Item

def finish (s : Store) (m : Manifest) (key : Option Nat) (dry : Bool) (st : Stage) : Result :=
  if st.items.all Item.success then
    if dry || m.edits.all (·.checking) then ⟨s, .preview, st.items⟩
    else
      let cache := fun k => if key = some k then some (m, st.items) else s.cache k
      ⟨⟨st.pages, cache⟩, .committed, st.items⟩
  else ⟨s, .aborted, st.items.map rollback⟩

def submit (s : Store) (m : Manifest) (key : Option Nat) (dry : Bool) : Result :=
  match if dry then none else key.bind s.cache with
  | some (prior, items) =>
    if prior = m then ⟨s, .replayed, items⟩ else ⟨s, .keyMismatch, []⟩
  | none => finish s m key dry (run s.pages m.guards s.pages m.edits)

variable {s : Store} {m : Manifest} {k : Nat} {key : Option Nat} {dry : Bool}

theorem preview_unchanged (s : Store) (m : Manifest) (key : Option Nat) :
    (submit s m key true).store = s := by
  simp only [submit, ↓reduceIte, finish]
  split <;> rfl

theorem aborted_unchanged (h : (submit s m key dry).status = .aborted) :
    (submit s m key dry).store = s ∧
      ∀ i ∈ (submit s m key dry).items, i.success = false := by
  unfold submit at *
  split at *
  · split at h <;> contradiction
  generalize run s.pages m.guards s.pages m.edits = st at h ⊢
  by_cases ok : st.items.all Item.success = true
  · simp [finish, ok] at h
    split at h <;> contradiction
  simp only [finish, if_neg ok]
  refine ⟨trivial, ?_⟩
  intro i hi
  obtain ⟨j, _, rfl⟩ := List.mem_map.mp hi
  cases j <;> rfl

theorem stale_step {start pages : Pages} {guards : Guards} {e : Edit} {v : Nat}
    (h : e.expected = some v) (stale : (pages e.ref).revision ≠ v) :
    (step start guards pages e).1 = pages ∧ (step start guards pages e).2.success = false := by
  simp [step, h, permits, Ne.symm stale]
  split <;> exact ⟨rfl, rfl⟩

theorem stale_snapshot {start pages : Pages} {guards : Guards} {e : Edit} {v : Nat}
    (h : guards.lookup e.ref = some v) (stale : (start e.ref).revision ≠ v) :
    step start guards pages e = (pages, .revision (start e.ref).revision) := by
  simp [step, h, permits, Ne.symm stale]

theorem guarded_change (start pages : Pages) (guards : Guards) (e : Edit)
    (initial : permits (guards.lookup e.ref) (start e.ref).revision = true)
    (current : permits e.expected (pages e.ref).revision = true)
    (write : e.checking = false) (found : (pages e.ref).body = e.before) (changed : e.before ≠ e.after) :
    step start guards pages e =
      (replace pages e.ref ⟨(pages e.ref).revision + 1, e.after⟩, .ok ((pages e.ref).revision + 1)) := by
  simp [step, initial, current, write, found, changed]

/-- A source guard cannot update any body or revision, even when the content is unknown. -/
theorem check_keeps_pages (start pages : Pages) (guards : Guards) (e : Edit)
    (check : e.checking = true) : (step start guards pages e).1 = pages := by
  simp only [step, check, ↓reduceIte]
  split
  · rfl
  · split <;> rfl

theorem check_current (start pages : Pages) (guards : Guards) (e : Edit)
    (check : e.checking = true)
    (initial : permits (guards.lookup e.ref) (start e.ref).revision = true)
    (current : e.expected = some (pages e.ref).revision) :
    step start guards pages e = (pages, .ok (pages e.ref).revision) := by
  have ready : permits e.expected (pages e.ref).revision = true := by simp [current, permits]
  simp [step, check, initial, ready]

theorem checks_do_not_cache (s : Store) (m : Manifest) (key : Option Nat) (dry : Bool)
    (checks : m.edits.all (·.checking) = true) : (submit s m key dry).store = s := by
  simp only [submit]
  split
  · split <;> rfl
  · simp [finish, checks]
    split <;> rfl

theorem run_append (start : Pages) (guards : Guards) (pages : Pages) (xs ys : List Edit) :
    (run start guards pages (xs ++ ys)).items =
      (run start guards pages xs).items ++
      (run start guards (run start guards pages xs).pages ys).items := by
  induction xs generalizing pages with
  | nil => simp [run]
  | cons x xs ih => simp [run, ih]

/-- Every failing slot vetoes an atomic batch, including when subsequent slots succeed. -/
theorem failing_slot {xs ys : List Edit} {e : Edit}
    (fresh : key.bind s.cache = none) (parts : m.edits = xs ++ e :: ys)
    (failed : (step s.pages m.guards (run s.pages m.guards s.pages xs).pages e).2.success = false) :
    (submit s m key dry).status = .aborted := by
  simp [submit, fresh, finish, parts, run_append, run, failed]

theorem stale_cannot_commit {xs ys : List Edit} {e : Edit} {v : Nat}
    (fresh : key.bind s.cache = none) (parts : m.edits = xs ++ e :: ys)
    (h : e.expected = some v)
    (stale : ((run s.pages m.guards s.pages xs).pages e.ref).revision ≠ v) :
    (submit s m key dry).store = s := by
  have bad := failing_slot (dry := dry) fresh parts (stale_step (start := s.pages)
    (guards := m.guards) h stale).2
  exact (aborted_unchanged bad).1

theorem stale_batch_guard {xs ys : List Edit} {e : Edit} {v : Nat}
    (fresh : key.bind s.cache = none) (parts : m.edits = xs ++ e :: ys)
    (h : m.guards.lookup e.ref = some v) (stale : (s.pages e.ref).revision ≠ v) :
    (submit s m key dry).store = s := by
  apply (aborted_unchanged _).1
  apply failing_slot fresh parts
  rw [stale_snapshot h stale]
  rfl

theorem commit_caches (h : (submit s m (some k) false).status = .committed) :
    (submit s m (some k) false).store.cache k =
      some (m, (submit s m (some k) false).items) := by
  simp only [submit, Bool.false_eq_true, ↓reduceIte, Option.bind_some] at *
  split at *
  · split at h <;> contradiction
  generalize run s.pages m.guards s.pages m.edits = st at h ⊢
  cases ok : st.items.all Item.success <;>
    simp only [finish, ok, Bool.false_eq_true, ↓reduceIte] at h ⊢
  · contradiction
  · cases checks : m.edits.all (·.checking) <;>
      simp only [checks, Bool.false_or, Bool.false_eq_true, ↓reduceIte] at h ⊢
    · contradiction

/-- A cache hit never rewrites pages, even if another writer has since edited them. -/
theorem replay {items : List Item} (hit : s.cache k = some (m, items)) :
    submit s m (some k) false = ⟨s, .replayed, items⟩ := by
  simp [submit, hit]

theorem changed_manifest {prior : Manifest} {items : List Item}
    (hit : s.cache k = some (prior, items)) (changed : prior ≠ m) :
    submit s m (some k) false = ⟨s, .keyMismatch, []⟩ := by
  simp [submit, hit, changed]

theorem retry_after_commit (h : (submit s m (some k) false).status = .committed) :
    let first := submit s m (some k) false
    submit first.store m (some k) false = ⟨first.store, .replayed, first.items⟩ :=
  replay (commit_caches h)

end Wiki.Batch
