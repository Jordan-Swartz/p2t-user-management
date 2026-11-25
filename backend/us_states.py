"""
backend/us_states.py
--------------------

The 50 U.S. state postal abbreviations accepted for `birth_state`.

Shared by the request schemas (input validation) and the ORM model (the
database CHECK constraint), so the API and the stored data agree on one list.
The initial migration carries its own frozen copy, because migrations must not
change when application code does; a unit test keeps the two in step.

Territories and DC are deliberately excluded: the brief asks for a U.S. state.
"""

US_STATE_CODES: frozenset[str] = frozenset(
    {
        "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA",
        "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD",
        "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ",
        "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC",
        "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY",
    }
)  # fmt: skip
