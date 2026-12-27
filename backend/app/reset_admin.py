"""Locked out of the admin panel? This sets the account back to ADMIN_USERNAME and ADMIN_PASSWORD:

    docker compose exec backend python -m app.reset_admin
"""

import asyncio
import sys

from app.db import engine
from app.errors import is_database_down
from app.services import admin_auth, audit


async def main() -> int:
    try:
        username = await admin_auth.reset_admin()
        await audit.record(None, "admin.reset", username)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    except Exception as exc:
        if not is_database_down(exc):
            raise
        print("The database cannot be reached.", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()
    print(f"The admin account is now {username}, with the password from ADMIN_PASSWORD. "
          "Everyone who was signed in has to sign in again.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
