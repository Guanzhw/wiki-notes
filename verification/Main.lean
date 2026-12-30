import Lean.Data.Json
import Wiki

/-! Offline JSON adapter for differential tests. Pages start at revision 1
    with the page's own index as its body. No file or network access. -/
open Lean Wiki Wiki.Batch

deriving instance FromJson for Edge
deriving instance FromJson for Edit
deriving instance FromJson for Manifest

structure Request where
  manifest : Manifest
  key : Option Nat
  dry : Bool
  deriving FromJson

structure Selection where
  revision : Nat
  expected : Nat
  limit : Nat
  origin : Nat
  left : Nat
  right : Nat
  shares : List Nat
  deriving FromJson

def windowsJson (s : Selection) : Json :=
  match Window.guarded s.revision s.expected s.limit s.origin s.left s.right s.shares with
  | none => Json.null
  | some frames => toJson (frames.map fun f => [f.start, f.size, f.visible.toNat])

structure SearchPage where
  scores : List Nat
  offset : Nat
  limit : Nat
  deriving FromJson

structure Suite where
  searches : List SearchPage
  windows : List Selection
  citations : List (List Edge)
  batches : List (List Request)
  budgets : List (List Nat × Nat)
  reviews : List (List (Option Nat × Option Nat))
  pageCount : Nat
  deriving FromJson

def reviewJson (pair : Option Nat × Option Nat) : Json :=
  match Review.difference pair.1 pair.2 with
  | none => toJson ("same", (none : Option Nat))
  | some (.added v) => toJson ("added", some v)
  | some (.updated v) => toJson ("updated", some v)
  | some .missing => toJson ("missing", (none : Option Nat))

def eventJson : Event → Json
  | .text t => toJson ("text", [t])
  | .warning o t => toJson ("warning", [o, t])

def itemJson : Item → Json
  | .ok v => toJson ("ok", some v)
  | .revision v => toJson ("revision", some v)
  | .missing v => toJson ("missing", some v)
  | .rolledBack => toJson ("rolled_back", (none : Option Nat))

def statusString : Status → String
  | .committed => "committed"
  | .preview => "preview"
  | .aborted => "aborted"
  | .keyMismatch => "key_mismatch"
  | .replayed => "replayed"

def trace (count : Nat) (s : Store) : List Request → List Json
  | [] => []
  | r :: rs =>
    let step := submit s r.manifest r.key r.dry
    let pages := (List.range count).map fun k =>
      let p := step.store.pages k
      (p.revision, p.body)
    let receipt := Json.mkObj [("status", toJson (statusString step.status)),
      ("items", toJson (step.items.map itemJson)), ("pages", toJson pages)]
    receipt :: trace count step.store rs

def main : IO Unit := do
  let input ← (← IO.getStdin).getLine
  match Json.parse input >>= (fromJson? (α := Suite)) with
  | .error msg => throw (IO.userError msg)
  | .ok suite =>
    let start : Store := ⟨fun i => ⟨1, i⟩, fun _ => none⟩
    let output := Json.mkObj [
      ("searches", toJson (suite.searches.map fun s => Rank.reference s.scores s.offset s.limit)),
      ("windows", toJson (suite.windows.map windowsJson)),
      ("reviews", toJson (suite.reviews.map (fun rows => rows.map reviewJson))),
      ("budgets", toJson (suite.budgets.map (fun (xs, b) => Budget.allocate xs b))),
      ("citations", toJson (suite.citations.map (fun es => (report es).map eventJson))),
      ("batches", toJson (suite.batches.map (trace suite.pageCount start)))]
    IO.println output.compress
