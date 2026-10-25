# Search notes by title

## Acceptance criteria
- `GET /api/notes/?search=<text>` filters by title, case-insensitive.
- A search box above the list filters as you type (debounced).
- The OpenAPI client is regenerated.
- Backend and frontend tests.
