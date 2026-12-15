"""Secure CLI for bootstrapping or promoting an initial ADMIN account."""

from __future__ import annotations

import argparse
from getpass import getpass
import os
import sys
from uuid import uuid4

from argon2 import PasswordHasher
from sqlalchemy import select
from sqlalchemy.orm import Session

from auditra.config import Settings, get_settings
from auditra.db import build_engine, build_session_factory, session_scope
from auditra.models import Account

_PASSWORD_HASHER = PasswordHasher()
_MIN_PASSWORD_LENGTH = 12


def normalize_email(raw_email: str) -> str:
    """Normalize an email address to trimmed lowercase."""
    normalized = raw_email.strip().lower()
    if not normalized or "@" not in normalized or " " in normalized:
        raise ValueError("A valid email address is required.")
    return normalized


def validate_bootstrap_password(password: str) -> str:
    """Validate minimum password strength for administrator bootstrap."""
    if not password or len(password) < _MIN_PASSWORD_LENGTH:
        raise ValueError(
            f"Admin password must be at least {_MIN_PASSWORD_LENGTH} characters long."
        )
    if password.strip() != password or not any(ch.isalpha() for ch in password) or not any(
        ch.isdigit() for ch in password
    ):
        raise ValueError(
            "Admin password must include letters and digits without leading/trailing whitespace."
        )
    return password


def read_bootstrap_password(*, use_stdin: bool = False) -> str:
    """Read bootstrap admin password securely without echoing or logging it."""
    env_pw = os.environ.get("AUDITRA_BOOTSTRAP_ADMIN_PASSWORD")
    if use_stdin:
        pw = sys.stdin.readline().rstrip("\r\n")
        return validate_bootstrap_password(pw)
    if env_pw is not None and env_pw != "":
        return validate_bootstrap_password(env_pw)
    pw = getpass("Enter initial admin password (min 12 chars, letters + digits): ")
    confirm = getpass("Confirm admin password: ")
    if pw != confirm:
        raise ValueError("Passwords do not match.")
    return validate_bootstrap_password(pw)


def bootstrap_admin_account(
    session: Session,
    *,
    email: str,
    full_name: str,
    password: str,
) -> tuple[Account, str]:
    """Create an active ADMIN account or explicitly promote/update an existing matching email."""
    normalized_email = normalize_email(email)
    cleaned_name = " ".join(full_name.split())
    if not cleaned_name:
        raise ValueError("Full name cannot be empty.")
    validated_password = validate_bootstrap_password(password)
    pw_hash = _PASSWORD_HASHER.hash(validated_password)

    existing = session.execute(
        select(Account).where(Account.email == normalized_email)
    ).scalar_one_or_none()
    if existing is not None:
        existing.full_name = cleaned_name
        existing.role = "ADMIN"
        existing.status = "active"
        existing.password_hash = pw_hash
        existing.disabled_at = None
        session.flush()
        return existing, "updated"

    account = Account(
        user_id=f"usr_admin_{uuid4().hex[:12]}",
        email=normalized_email,
        full_name=cleaned_name,
        role="ADMIN",
        status="active",
        password_hash=pw_hash,
        disabled_at=None,
    )
    session.add(account)
    session.flush()
    return account, "created"


def run_bootstrap_admin(
    *,
    email: str,
    full_name: str,
    password: str,
    settings: Settings | None = None,
) -> tuple[str, str]:
    """Run transactional admin bootstrap against the configured database."""
    resolved = settings or get_settings()
    engine = build_engine(resolved)
    try:
        session_factory = build_session_factory(engine)
        with session_scope(session_factory) as session:
            account, action = bootstrap_admin_account(
                session,
                email=email,
                full_name=full_name,
                password=password,
            )
            return account.user_id, action
    finally:
        engine.dispose()


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for `python -m auditra.bootstrap_admin`."""
    parser = argparse.ArgumentParser(
        description="Create or promote an active Auditra AI ADMIN account.",
    )
    parser.add_argument("--email", required=True, help="Admin email address.")
    parser.add_argument("--full-name", required=True, help="Admin full name.")
    parser.add_argument(
        "--password-stdin",
        action="store_true",
        help="Read the admin password from standard input.",
    )
    args = parser.parse_args(argv)

    try:
        password = read_bootstrap_password(use_stdin=args.password_stdin)
        user_id, action = run_bootstrap_admin(
            email=args.email,
            full_name=args.full_name,
            password=password,
        )
    except ValueError as exc:
        print(f"Bootstrap error: {exc}", file=sys.stderr)
        return 2

    print(
        f"Admin account '{user_id}' ({normalize_email(args.email)}) {action} successfully."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
