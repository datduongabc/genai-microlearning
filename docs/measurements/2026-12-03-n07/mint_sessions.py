"""Signs in the accounts the accessibility run needs, without their passwords.

Run inside the backend container, which holds the signing key; it prints one session per role, in the
shape the frontend keeps in localStorage. Keep the output out of the repository: it is a credential.

  python mint_sessions.py lecturer=EMAIL admin=EMAIL learner=EMAIL > sessions.json
"""

import json
import sys

from sqlalchemy import func, select

from app.api.auth import UserResponse
from app.auth.security import create_access_token
from app.db import SessionLocal
from app.models import User

sessions = {}
with SessionLocal() as db:
    for pair in sys.argv[1:]:
        role, email = pair.split("=", 1)
        user = db.scalar(select(User).where(func.lower(User.email) == email.lower()))
        if user is None:
            raise SystemExit(f"no account for {role}")
        sessions[role] = {"token": create_access_token(subject=user.id), "refreshToken": None,
                          "user": json.loads(UserResponse.of(user).model_dump_json())}
print(json.dumps(sessions, ensure_ascii=False))
