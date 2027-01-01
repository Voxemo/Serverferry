"""Registry of database connectors. New engines plug in here."""

from app.errors import AppError
from app.schemas import DbCapabilities, DbEngine, ErrorCode
from app.services.db_connectors.base import DbConnector

CAPABILITIES: dict[DbEngine, DbCapabilities] = {
    "postgres": DbCapabilities(engine="postgres"),
    "mysql": DbCapabilities(engine="mysql", supports_dump=True),
    "mariadb": DbCapabilities(engine="mariadb", supports_dump=True),
    "sqlite": DbCapabilities(
        engine="sqlite", supports_explain=True, supports_cancel=False, supports_dump=True,
    ),
    "redis": DbCapabilities(
        engine="redis", supports_sql=False, supports_transactions=False, supports_explain=False,
        supports_fk=False, supports_ddl=False, supports_cancel=False, supports_dump=False,
    ),
    "mongodb": DbCapabilities(
        engine="mongodb", supports_sql=False, supports_transactions=True, supports_explain=True,
        supports_fk=False, supports_ddl=False, supports_cancel=True, supports_dump=False,
    ),
    "clickhouse": DbCapabilities(
        engine="clickhouse", supports_transactions=False, supports_fk=False, supports_edit=False,
        supports_dump=False,
    ),
}


def get_connector_class(engine: DbEngine) -> type[DbConnector]:
    if engine == "postgres":
        from app.services.db_connectors.postgres import PostgresConnector

        return PostgresConnector
    if engine in ("mysql", "mariadb"):
        from app.services.db_connectors.mysql import MySqlConnector

        return MySqlConnector
    if engine == "sqlite":
        from app.services.db_connectors.sqlite import SqliteConnector

        return SqliteConnector
    if engine == "clickhouse":
        from app.services.db_connectors.clickhouse import ClickHouseConnector

        return ClickHouseConnector
    if engine == "redis":
        from app.services.db_connectors.redis_conn import RedisConnector

        return RedisConnector
    if engine == "mongodb":
        from app.services.db_connectors.mongodb import MongoConnector

        return MongoConnector
    raise AppError(
        ErrorCode.invalid_request,
        f"Database engine {engine} is not supported.",
    )
