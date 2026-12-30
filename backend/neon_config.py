"""Validate Render database settings without exposing credentials in startup logs."""

from psycopg import ProgrammingError
from psycopg.conninfo import conninfo_to_dict as parse_dsn


def parse_neon_url(value: str) -> dict[str, str]:
    url = value.strip()
    if len(url) >= 2 and url[0] == url[-1] and url[0] in ("'", '"'):
        url = url[1:-1].strip()
    if url.startswith(("postgresql://", "postgres://")):
        try:
            params = parse_dsn(url)
        except (ProgrammingError, ValueError, UnicodeError):
            # libpq errors may quote sensitive parts of the supplied URL.
            pass
        else:
            if all(params.get(k) for k in ("host", "dbname", "user", "password")):
                return params
    raise RuntimeError(
        "Invalid NEON_URL. Copy the complete postgresql:// connection string "
        "from Neon Connect with pooling disabled, including user, password, "
        "host and database. Enter only the URL in Render's value field."
    ) from None
