# Reject note titles that are only whitespace

A title of spaces is accepted today and shows as an empty line in the list.

## Acceptance criteria
- The API returns 400 for a title that is empty after trimming, and stores titles trimmed.
- The form shows the error and does not submit.
- Backend and frontend tests.
