"""Run after verifying the account owner's identity out of band."""
import argparse
import sys

from sqlalchemy.exc import DBAPIError

from app.auth.recovery import issue_code
from scripts.bootstrap_b02 import assert_operator_session, create_operator_engine


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("email")
    args = parser.parse_args()
    if not sys.stdout.isatty():
        parser.error("Use an interactive terminal to display a recovery code.")
    engine = create_operator_engine()
    try:
        with engine.begin() as conn:
            assert_operator_session(conn)
            code = issue_code(conn, args.email)
    except ValueError as exc:
        parser.error(str(exc))
    except DBAPIError:
        parser.error("Check the local database and recovery installer.")
    finally:
        engine.dispose()
    print("One-time code, valid for 15 minutes")
    print(code)


if __name__ == "__main__":
    main()
