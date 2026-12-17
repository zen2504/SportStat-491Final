from pathlib import Path

from dotenv import dotenv_values
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import OperationalError, SQLAlchemyError

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


def build_engine() -> Engine:
    settings = dotenv_values(ENV_FILE, interpolate=False)
    raw_url = settings.get("DATABASE_URL")
    if raw_url:
        try:
            url = make_url(raw_url)
        except (ValueError, SQLAlchemyError):
            raise RuntimeError(
                "Check DATABASE_URL or leave it blank for local settings."
            ) from None
        if url.drivername != "postgresql+psycopg":
            raise RuntimeError("DATABASE_URL must start with postgresql+psycopg://")
        if url.host and "@" in url.host:
            raise RuntimeError("Encode @ in the DATABASE_URL password as %40.")
    else:
        # URL.create takes the password as typed in psql.
        if not settings.get("POSTGRES_PASSWORD"):
            raise RuntimeError("Set POSTGRES_PASSWORD or DATABASE_URL in .env.")
        url = URL.create(
            "postgresql+psycopg",
            username=settings.get("POSTGRES_USER"),
            password=settings["POSTGRES_PASSWORD"],
            host="localhost",
            port=5432,
            database=settings.get("POSTGRES_DB"),
        )

    if url.username != "sportstat_user" or url.database != "sportstat":
        raise RuntimeError("Use sportstat_user and the sportstat database in .env.")

    return create_engine(url, connect_args={"connect_timeout": 5})


def connection_hint(error: OperationalError) -> str:
    # libpq sometimes omits SQLSTATE on connection failures.
    code = getattr(error.orig, "sqlstate", None)
    message = str(error.orig).lower()
    if code == "28P01" or "password authentication failed" in message:
        return (
            "PostgreSQL rejected the sportstat_user login. Check POSTGRES_PASSWORD "
            "in .env. A nonempty DATABASE_URL overrides the separate fields."
        )
    if "no password supplied" in message:
        return "PostgreSQL needs the sportstat_user password in DATABASE_URL."
    if code == "3D000" or ("database " in message and "does not exist" in message):
        return "The sportstat database was not found. Check the server and port."
    if "pg_hba.conf" in message:
        return "PostgreSQL rejected this connection under its access rules."
    if "resolve host" in message or "translate host" in message:
        return "Cannot resolve the host in DATABASE_URL. Check for localhost:5432."
    if "refused" in message or "timeout" in message or "timed out" in message:
        return "Cannot reach PostgreSQL. Check the service, host and port."
    return "Connection failed. Test the sportstat_user login directly with psql."


def verify_database(connection: Connection) -> None:
    query = text("""
        SELECT current_database() AS db_name,
               current_user AS role_name,
               has_schema_privilege(oid, 'USAGE') AS can_use,
               has_schema_privilege(oid, 'CREATE') AS can_create
        FROM pg_catalog.pg_namespace
        WHERE nspname = 'nfl'
    """)
    row = connection.execute(query).mappings().one_or_none()

    if row is None:
        raise RuntimeError("The connected database has no nfl schema.")
    if row["db_name"] != "sportstat":
        raise RuntimeError("Expected the sportstat database.")
    if row["role_name"] != "sportstat_user":
        raise RuntimeError("Expected the sportstat_user login.")
    if not row["can_use"] or not row["can_create"]:
        raise RuntimeError("The importer needs USAGE and CREATE on nfl.")


def main() -> int:
    engine = None
    try:
        engine = build_engine()
        with engine.connect() as connection:
            verify_database(connection)
    except RuntimeError as error:
        print(f"Check failed: {error}")
        return 1
    except OperationalError as error:
        print(f"Database check failed: {connection_hint(error)}")
        return 1
    except (OSError, ValueError, SQLAlchemyError) as error:
        # Driver errors can include credentials.
        print(
            f"Database check failed ({type(error).__name__}). Check the server and .env."
        )
        return 1
    finally:
        if engine is not None:
            engine.dispose()

    print("Connected to sportstat as sportstat_user. NFL schema permissions verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
