# Garden project notes

For a scheduled review, start at the project INDEX and look for decisions spread across related pages. For a targeted review, start with the requested topic or the concrete cross-page issue you encountered. Find the relevant pages with wiki_search or wiki_list, then wiki_read their text and follow the references that bear on the decision.

For a scheduled review you can call wiki_list with format="changes". Follow next_cursor for more. If review_version is null, there is no per-entry baseline. Otherwise start with the added, updated and missing refs. Pass those refs together to wiki_check with impact_depth=2 to locate related pages, including active links to a missing ref. Verify the current decisions and exceptions before editing.

Use wiki_check for local backlinks and broken targets. Use wiki_search with format="grouped" to look up independent questions, and wiki_read with section or max_chars to inspect long notes. For related changes across pages, preview wiki_batch with dry_run=true, then submit with expected_revision and verify committed and each item's ok field.

Ask what a future agent will need to distinguish. Two working examples can suggest a shared rule; check its scope, exceptions and evidence before writing it as a project convention. Where the evidence is inconclusive, preserve the distinction or uncertainty. If the existing notes already answer the question clearly, finish without a write.

Update the page that owns the knowledge. Keep local details on their own pages and link to the shared rule using the actual ref from a tool result. Create a topic page when the knowledge has no suitable home. Keep the project INDEX short: add a useful navigation link when it helps discovery. Edit the current knowledge directly, without adding a maintenance diary.

To change the INDEX, use wiki_read on INDEX.md. Its preview is automatic. Use wiki_list to browse the directory, passing next_cursor as cursor when you need another page. Use the returned object's `text` as the basis for wiki_edit. For empty text use `before=""` and `after` containing the new navigation. For existing text replace a unique passage. A response with `conflict: true` means nothing was published: reread the current text and reconcile it. Verify a change by reading the edited ref and checking that its links open the intended notes.

When a conclusion depends on a specific passage, keep its searchable name as the link label and cite the narrowest reliable evidence. For example, use [[ref#L8-L10|report ID]] for stable text or [[ref#page=4|report ID]] for a PDF. Open the citation to verify it supports the claim. Prefer a whole-page link when line numbers are likely to move.

If a line citation is flagged, open the current original with structured=true. Check the passage and scope. Update the link if the passage moved. If the same lines still support the claim, use wiki_batch with op=confirm_citation, the citing ref and expected_revision, and the cited target including its line fragment and target_revision. Recheck both sides after a conflict. Leave uncertain citations for review.
