# Port rules

Behavior the port must keep exactly, learned from corrections. Every agent prompt rust-anything writes includes these rules. Edit them by hand, or add one with `rust-anything rules --add`.

- Exit codes are 0 success, 1 generic failure, 2 refusal/usage, 4 external tool or environment failure, 130 interrupted; a refusal names the file and the three places that were looked in.
- User-facing message text is the interface: keep the original words, quoting and numbers byte-for-byte; only temp/home path prefixes may be normalized in recorded cases.
- A stored credential is never printed or returned to a caller; the credential file is written with permissions 0600.
- No command may mutate a real Steam library, a real install or the real config during checks or recordings; use fixtures and staging, and keep --restore byte-identical.
- Detection results carry a *_why explanation, and an unknown result is never silently treated as safe.
- Checks and recordings make no non-loopback network request; upstream response bodies come from committed fixtures or a local stub.
