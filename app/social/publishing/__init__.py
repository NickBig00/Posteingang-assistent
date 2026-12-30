"""Provider-independent direct posting (ENTSCHEIDUNGEN 8.15), analogous to `app/core/images/`.

Only this package talks to a publishing service. It is never called without a person's click
on an approved post; the calling service (`app/social/autopost.py`) enforces that.
"""
