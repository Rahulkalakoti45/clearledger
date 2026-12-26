# Security

**Reporting a problem:** please use "Report a vulnerability" under this repository's Security tab
rather than a public issue. If it is not there, open an issue that asks for a private contact and
leaves out the details.

What protects the site is described in the [README](README.md#security), and each past finding is
a test in `tests/test_security.py`.

## Known and accepted

| What | Why it is accepted |
|---|---|
| CVE-2026-137940 in Pillow (no fixed version yet) | It needs `ImageMath` with an image of 32-bit numbers, typically from a TIFF. We never call `ImageMath`, accept only JPEG, PNG and WebP, and open files in a separate process. Remove the exception from the `Makefile` once a fix is out. |
| The public demo has no login: anyone may use and reset it | That is what a demo is for. It holds only invented data. Sign-in and an access code are available. |
| Ten wrong passwords lock a login for up to five minutes, also for its owner | The alternative is unlimited guessing. |
| Limits are shared by all visitors, so one person can use them up | They cap the cost of a public demo; a limit for each address is easy to get around. |
