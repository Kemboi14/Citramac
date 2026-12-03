"""
Rate limits on what reaches DHA's HIE (security review 2026-12-03).

Every lookup, OTP and consent action here makes a call to the HIE on a client's
behalf, and an OTP or verification can be guessed by repetition. A limit per
signed-in user keeps one account from flooding the HIE, sending a client a
stream of SMS, or guessing a code; the public callback receiver is limited per
address. Rates are settings (REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]).
"""

from rest_framework.throttling import AnonRateThrottle, UserRateThrottle


class HieLookupThrottle(UserRateThrottle):
    """Eligibility, benefits, interventions, contacts, registry lookups."""

    scope = "hie_lookup"


class HieOtpThrottle(UserRateThrottle):
    """Sending an OTP, verifying one, whitelisting, SHR consent actions."""

    scope = "hie_otp"


class HieCallbackThrottle(AnonRateThrottle):
    """The public status-callback receiver, per source address."""

    scope = "hie_callback"
