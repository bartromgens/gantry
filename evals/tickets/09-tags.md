# Tag notes and filter by tag

## Acceptance criteria
- A note has zero or more tags (a Tag model, many-to-many).
- `GET /api/notes/?tag=<name>` filters by tag; `GET /api/tags/` lists tags.
- The edit form adds and removes tags; the list filters by a clicked tag.
- Additive migrations only; backend and frontend tests.
