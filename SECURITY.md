# Security policy

## Reporting a vulnerability

Please **do not open a public issue** for security problems (for example: a way for another
person on the network to control the web UI, a secret written somewhere it should not be, or a
path that could pay without the user's consent).

Report privately through GitHub: **Security → Report a vulnerability** on
<https://github.com/mahi97/megabox-booker/security/advisories/new>. Include the version or commit,
your OS, the steps to reproduce and the impact. You should get an answer within a week.

## Never post your state folder

The `state/` folder (next to your `config.toml`) contains your **Megabox login session**
(`auth.json`), your **JoongAng Pay PIN** (`japay_pin`), your **alert keys** (`pushover.json`,
`ntfy.json`), logs and screenshots of booking pages. Anyone with `auth.json` can act as you on
Megabox.

- Never attach `state/`, its files, or unredacted screenshots or logs to an issue, PR, chat or AI
  prompt.
- When sharing a log excerpt, remove transaction/booking numbers, names, phone and card digits,
  cookies and absolute paths.
- If you think your session or PIN leaked: log out of Megabox on all devices (or change the
  linked Kakao session), delete `state/auth.json`, change your JoongAng Pay PIN, and rotate your
  Pushover/ntfy keys.

Run `python scripts/secret_scan.py --untracked` before every commit.

## Supported versions

Only the latest commit on `main` is supported.
