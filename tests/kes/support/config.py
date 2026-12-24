from __future__ import annotations

import os
import uuid
from dataclasses import dataclass, field
from urllib.parse import quote

import asynckb


DEFAULT_PORTS = {"mysql": 54321, "oracle": 54322, "sqlserver": 54323}


def connection_setting(mode: str, name: str, default: str = "") -> str:
    return (
        os.environ.get(f"ASYNCKB_KES_{mode.upper()}_{name}")
        or os.environ.get(f"ASYNCKB_KES_{name}")
        or default
    )


@dataclass(frozen=True)
class KESConfig:
    mode: str
    host: str
    port: int
    user: str
    password: str = field(repr=False)
    database: str

    @classmethod
    def from_env(cls, mode: str) -> "KESConfig":
        if mode not in DEFAULT_PORTS:
            raise ValueError(f"unsupported KES mode: {mode}")

        password = connection_setting(mode, "PASSWORD")
        if not password:
            raise RuntimeError(
                f"set ASYNCKB_KES_{mode.upper()}_PASSWORD or "
                "ASYNCKB_KES_PASSWORD for integration tests"
            )

        default_port = str(DEFAULT_PORTS[mode])
        return cls(
            mode=mode,
            host=connection_setting(mode, "HOST", "127.0.0.1"),
            port=int(connection_setting(mode, "PORT", default_port)),
            user=connection_setting(mode, "USER", "system"),
            password=password,
            database=connection_setting(mode, "DATABASE", "test"),
        )

    def connection_kwargs(self, **overrides: object) -> dict[str, object]:
        options: dict[str, object] = {
            "host": self.host,
            "port": self.port,
            "user": self.user,
            "password": self.password,
            "database": self.database,
            "kes_mode": self.mode,
            "ssl": False,
            "timeout": 5,
        }
        options.update(overrides)
        return options

    def dsn(self) -> str:
        scheme = "postgresql"
        user = quote(self.user, safe="")
        password = quote(self.password, safe="")
        database = quote(self.database, safe="")
        mode_query = f"?kes_mode={self.mode}&sslmode=disable"
        return (
            f"{scheme}://{user}:{password}@{self.host}:{self.port}/"
            f"{database}{mode_query}"
        )

    def sqlalchemy_dsn(self) -> str:
        user = quote(self.user, safe="")
        password = quote(self.password, safe="")
        database = quote(self.database, safe="")
        return (
            f"kingbase+asynckb://{user}:{password}@{self.host}:"
            f"{self.port}/{database}?sslmode=disable"
        )

    @property
    def select_one(self) -> str:
        if self.mode == "oracle":
            return "SELECT 1 FROM dual"
        return "SELECT 1"

    def cast_integer(self, placeholder: str) -> str:
        if self.mode == "oracle":
            return f"SELECT CAST({placeholder} AS NUMBER) FROM dual"
        return f"SELECT CAST({placeholder} AS SIGNED)"

    def array_type(self, type_name: str, *, schema: str | None = None) -> str:
        if self.mode == "sqlserver":
            namespace = schema or "pg_catalog"
            internal_name = {
                "integer": "_int4",
                "text": "_text",
            }.get(type_name, f"_{type_name}")
            return f"{namespace}.{internal_name}"
        qualified_name = f"{schema}.{type_name}" if schema else type_name
        return f"{qualified_name}[]"

    def create_users_table(self, table: str) -> str:
        if self.mode == "oracle":
            return (
                f"CREATE TABLE {table} ("
                "id NUMBER(10) PRIMARY KEY, "
                "username VARCHAR2(50) NOT NULL UNIQUE, "
                "age NUMBER(3), note CLOB)"
            )
        return (
            f"CREATE TABLE {table} ("
            "id INT PRIMARY KEY, "
            "username VARCHAR(50) NOT NULL UNIQUE, "
            "age INT, note TEXT)"
        )

    def create_copy_table(self, table: str) -> str:
        if self.mode == "oracle":
            columns = (
                "id NUMBER(10), label VARCHAR2(50), payload BLOB"
            )
        else:
            columns = "id INT, label VARCHAR(50), payload VARBINARY(50)"
        return f"CREATE TABLE {table} ({columns})"


def unique_object_name(prefix: str, mode: str) -> str:
    token = uuid.uuid4().hex[:8]
    return f"apg_{prefix}_{mode}_{token}"


async def drop_table(connection: asynckb.Connection, table: str) -> None:
    try:
        await connection.execute(f"DROP TABLE {table}")
    except asynckb.UndefinedTableError:
        pass
