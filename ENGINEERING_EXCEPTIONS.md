# Engineering standard exceptions register

Exceptions to MUST requirements of CIT-ENG-STD-001 (ENGINEERING_STANDARD.md), recorded as §24
requires.

---

## EXC-001 — Sign-in and password reset refuse an unregistered email

| §24 field | Record |
|---|---|
| **1. Requirement excepted** | §7.1 "Authentication failures SHOULD be handled without revealing whether an account exists." §27.3 "Authentication responses MUST avoid revealing whether an unrecognized … user account exists unless explicitly required by an approved workflow and privacy assessment." |
| **What the system does** | `POST /auth/tenant-discovery/` (first sign-in screen) and `POST /auth/forgot-password/` answer an email with no account with `404 EMAIL_NOT_REGISTERED`: "We couldn't continue with the information provided. Please check the email address and try again." The email stays on the first screen and never reaches the password or code step. No code is issued and nothing is sent. Code: `backend/apps/accounts/auth_views.py` `_email_not_registered`; tests `ForgotPasswordEnumerationTests`, `TenantDiscoveryTests.test_unregistered_email_is_refused`. |
| **2. Reason** | Project owner's decision (2026-12-01): an email that is not registered must not proceed to the sign-in or reset pages. Clearer for staff who mistype their address; unregistered visitors are stopped at the first screen. |
| **3. Risks** | *Security:* anyone can test whether an email has a CITRAMAC account (account enumeration), giving targets for password guessing and phishing. *Privacy:* confirms that a person is staff of a mental-health / addiction platform. Staff accounts only — client records are not reachable this way. Workplace is still not disclosed: the organisation is shown only when it claims the email's domain. *Safety / operations:* none identified. |
| **4. Compensating controls** | In place: per-IP limit on the first screen (Security Policy `tenant_discovery_max_attempts` / `_window_minutes`, now 20 per 10 min) and the platform rate limit (`rate_limit_per_minute`, now 120); forgot-password limited to 20 per 10 min per IP and 5 per 30 min per email; sign-in lockout per email (5 failures → 30 min) and per IP (20); mandatory MFA in production; one-time codes single-use under a row lock. **Not in place (owner chose against, 2026-12-01):** a tighter limit specific to unregistered-email answers. **Gap:** unregistered-email answers are not written to the audit log, so bulk checking below the rate limits is not visible to administrators. |
| **5. Accountable approver** | Project owner — George Langat. Pending countersignature by the Security / Privacy representative (standard §48.2, not yet assigned). |
| **6. Review date** | 2027-03-01, or earlier if the Security / Privacy representative is appointed or the platform is exposed to a new population of users. |
| **7. Recorded** | 2026-12-01, in this register. |

**Revert path (if the exception is withdrawn):** return `{"tenant": null}` (200) from discovery and a non-functional `otp_token` from forgot-password for unknown emails — the behaviour before 2026-12-01; the code-check screen already answers a made-up token exactly like a wrong code. Cheap: no data or migration involved.
