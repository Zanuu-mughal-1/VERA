"""Provision first workspaces with an isolated operator connection."""
import argparse
import time
import uuid

from sqlalchemy import text

from scripts.bootstrap_b02 import assert_operator_session, create_operator_engine
from scripts.provision_user_b02 import assign_workspace_member, create_workspace


def process_one(engine):
    with engine.begin() as conn:
        assert_operator_session(conn)
        row = conn.execute(text("""
            SELECT user_id, name FROM vera_security.workspace_requests
            ORDER BY requested_at, user_id LIMIT 1 FOR UPDATE SKIP LOCKED
        """)).first()
        if not row:
            return False
        user_id, name = row
        eligible = conn.execute(text("""
            SELECT is_active AND NOT EXISTS (
                SELECT FROM public.workspace_memberships WHERE user_id = :uid
            ) FROM public.users WHERE id = :uid FOR UPDATE
        """), {"uid": user_id}).scalar()
        if eligible:
            ws = create_workspace(conn, slug="self-" + uuid.uuid4().hex, name=name)
            assign_workspace_member(conn, workspace_id=ws, user_id=user_id, role="owner")
        conn.execute(text("DELETE FROM vera_security.workspace_requests WHERE user_id = :uid"),
                     {"uid": user_id})
        return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Process at most one request")
    args = parser.parse_args()
    engine = create_operator_engine()
    try:
        while True:
            processed = process_one(engine)
            if args.once:
                break
            if not processed:
                time.sleep(3)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
