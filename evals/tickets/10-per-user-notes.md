# Each user sees only their own notes

Today every logged-in user sees all notes.

## Acceptance criteria
- Notes get an owner; the API lists, reads, edits and deletes only the requester's notes (404 for others).
- Expand-contract: this PR adds a nullable owner and assigns existing notes to the first superuser; making it non-null is a later PR.
- Tests that one user cannot read or change another user's note.
