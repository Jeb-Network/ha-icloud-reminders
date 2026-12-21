# Changelog

## Unreleased

- Renew the web session from the saved trusted session when iCloud answers
  401 (CloudKit). Apple's web session lasts about an hour; before this change
  that expiry went straight to "sign in again with a new code". A new code is
  asked for only when Apple refuses the saved session, or when a renewed
  session is refused three polls in a row. Each step is logged.

## 0.1.0 — 2026-09-11

First release.

- One Home Assistant to-do list per Apple Reminders list (folders excluded).
- Add, complete, reopen, rename and delete reminders; notes; due date or due date and time.
- Sign-in with the Apple Account password and the 6-digit two-factor code
  (legacy two-step verification supported); re-authentication when Apple ends the session.
- Options: lists, how long completed reminders stay visible, refresh interval.
- New lists created on the account appear automatically.
- Diagnostics with credentials redacted.
- English and French translations.
