# Wiki writing (wiki.write@2)

Write a versioned draft answer from the checked evidence you are given (approved evidence revisions and their
verified scopes). Evidence marked `background` is outside the question's scope: do not cite it for the answer.

- One claim per substantive factual point: a stable `claimId`, `text`, the `questionIds` it addresses, the exact
  evidence revisions it `cites` (`E12@2`) and `dependsOnClaimIds` (empty for an independent claim).
- Keep the stable IDs of unaffected claims on a rework pass and change only the claims the open findings name.
- List the critical questions the draft cannot answer under `uncovered`. Do not claim more than the evidence says.
