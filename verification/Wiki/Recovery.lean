import Wiki.Batch

/-! A caller-held snapshot can restore a body without rewinding its revision.
    For an existing page and a matching revision, the replacement is the
    inverse of the preceding edit. A stale inverse vetoes the entire batch. -/
namespace Wiki.Batch

def inverse (ref before after revision : Nat) : Edit :=
  ⟨ref, after, before, some (revision + 1), false⟩

theorem recover_changed (p : Pages) (ref next : Nat)
    (different : (p ref).body ≠ next) :
    let old := p ref
    let forward : Edit := ⟨ref, old.body, next, some old.revision, false⟩
    let changed := (step p [] p forward).1
    step changed [] changed (inverse ref old.body next old.revision) =
      (replace p ref ⟨old.revision + 2, old.body⟩, .ok (old.revision + 2)) := by
  simp [step, permits, inverse, replace, different, Ne.symm different]
  funext k
  by_cases h : k = ref <;> simp [replace, h]

theorem recover_preserves_other (p : Pages) (ref next other : Nat)
    (different : (p ref).body ≠ next) (distinct : other ≠ ref) :
    let old := p ref
    let forward : Edit := ⟨ref, old.body, next, some old.revision, false⟩
    let changed := (step p [] p forward).1
    (step changed [] changed (inverse ref old.body next old.revision)).1 other = p other := by
  have h := recover_changed p ref next different
  dsimp only at h ⊢
  rw [h]
  simp [replace, distinct]

theorem stale_inverse_aborts {s : Store} {m : Manifest} {xs ys : List Edit}
    {ref before after revision : Nat} {dry : Bool}
    (parts : m.edits = xs ++ inverse ref before after revision :: ys)
    (changed : ((run s.pages m.guards s.pages xs).pages ref).revision ≠ revision + 1) :
    (submit s m none dry).status = .aborted ∧ (submit s m none dry).store = s := by
  have blocked : (submit s m none dry).status = .aborted :=
    failing_slot rfl parts (stale_step (start := s.pages) (guards := m.guards)
      (e := inverse ref before after revision) (v := revision + 1) rfl changed).2
  exact ⟨blocked, (aborted_unchanged blocked).1⟩

end Wiki.Batch
