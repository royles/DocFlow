"""The names and rules that differ between the apps sharing this package.

Everything else in `backend/security/` is identical in ChartFlow and DocFlow.
"""

import re

APP = "DocFlow"
PREFIX = "DOCFLOW"
TOKEN_PREFIX = "df"

# Shown on the OAuth consent page, after "wants to use ... as you."
CONSENT_NOTE = "It will see what you can see, and its questions and answers will be recorded under your name."

# Requests that need the admin role, as (methods, path pattern). Everything else
# under /api needs only a signed-in user with the role for the surface used.
# Knowledge bases are not listed: any user may make one, and only its owner or an
# admin may change it (checked by the service and in the store's SQL).
_WRITE = {"POST", "PUT", "PATCH", "DELETE"}
ADMIN_ROUTES = [
    ({"PUT", "POST"}, re.compile(r"^/api/models(/test)?$")),
    ({"PUT"}, re.compile(r"^/api/advanced$")),
    ({"POST"}, re.compile(r"^/api/knowledge-bases/[^/]+/documents/google-drive$")),
    ({"PUT"}, re.compile(r"^/api/google$")),
    ({"POST"}, re.compile(r"^/api/google/(connect|disconnect)$")),
    ({"GET"}, re.compile(r"^/api/google/files$")),
    ({"GET"}, re.compile(r"^/api/audit(/export)?$")),
    ({"GET", *_WRITE}, re.compile(r"^/api/auth/users(/.*)?$")),
]
