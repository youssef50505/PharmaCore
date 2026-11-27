# Login throttle (password sign-in and lock-screen unlock)

Two counters per sign-in attempt, both stored in the `login_throttle` table (so they hold across workers and restarts):

| Key | Counts | Free tries | Wait after that | Cap |
|---|---|---|---|---|
| `login:<user>\|<ip>` | wrong passwords for this username from this client IP | 5 | 15s, 30s, 60s, 2m, 4m | 5 min |
| `loginall:<user>` | wrong passwords for this username from any IP | 20 | 15s, 30s, 60s | 1 min |

A request is refused with 429 if either counter is waiting. A correct password clears both. Counters are forgotten after 15 minutes without a failure, and stale rows are purged.

## Why

Before, there was one counter per username. Anyone who knew the owner's username could send 5 wrong guesses and the owner got 429 for up to 5 minutes, even with the right password (lockout DoS). Now wrong guesses from another IP only slow that IP. The owner signs in from their own IP with their own counter.

The account-wide counter keeps a guesser who rotates IPs slowed (20 tries free, then at most one try per minute at the cap). It is capped at one minute on purpose: a distributed attacker can make the owner wait at most a minute, not five.

## Trade-offs

- Shared NAT: staff behind one public IP share one strict counter. Five wrong passwords by anyone on the pharmacy Wi-Fi delay everyone's sign-in for that username from that IP, as before. It ends by itself and a correct login clears it.
- The client IP must be real. It is only trustworthy since the X-Forwarded-For fix (docs/client-ip.md). If a proxy in front shows every user as one address, the strict counter degrades to the old per-username behaviour.
- Per-IP guessing budget for one username is 5 tries per 15 min at the cap; across IPs the account-wide counter bounds it to about 20 free tries then 1 per minute.
- Quick-switch PIN and change-password keep their own keys (`pin:<id>`, `pinip:<ip>`, `pwchange:<id>`).

## Sources

- NIST SP 800-63B-4, section 3.2.2 (rate limiting; waits may rise; reset on success): https://pages.nist.gov/800-63-4/sp800-63b/authenticators/
- OWASP Authentication cheat sheet (account lockout can be abused for denial of service; throttle by account and by source): https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html

Rejected: a hard username-only lockout (the DoS above); IP-only throttling (a rotating attacker gets unlimited guesses); a CAPTCHA (no offline-friendly option for a pharmacy counter).
Not verified: behaviour behind a real shared NAT and a real proxy chain.
