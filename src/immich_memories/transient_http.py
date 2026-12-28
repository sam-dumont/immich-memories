"""The HTTP answers worth another try, shared by the Immich client and pinned downloads.

A 429 or a 5xx says "not now"; a 404 answers the same every time, and so does Immich's 403.
Pinned downloads try a 403 again too (`pinned_download.py` says why).
"""

from __future__ import annotations

TRANSIENT_STATUS = frozenset({429, 500, 502, 503, 504})
