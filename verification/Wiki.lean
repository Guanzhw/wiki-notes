import Wiki.Citations
import Wiki.Batch
import Wiki.Recovery
import Wiki.Budget
import Wiki.Review
import Wiki.Window
import Wiki.Rank
import Lean

-- Check the actual dependencies of our proofs, including transitive ones.
open Lean in
run_cmd do
  let env ← getEnv
  for (name, _) in env.constants.toList do
    if (`Wiki).isPrefixOf name then
      for ax in ← collectAxioms name do
        unless [``propext, ``Classical.choice, ``Quot.sound].contains ax do
          throwError "Unexpected axiom {ax} in {name}"
