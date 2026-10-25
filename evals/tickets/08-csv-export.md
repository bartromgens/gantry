# Export notes as CSV

## Acceptance criteria
- `GET /api/notes/export/` returns the logged-in user's notes as CSV (title, body, created, updated).
- A download button on the notes page.
- Backend test for the CSV content, including commas and quotes in a title.
