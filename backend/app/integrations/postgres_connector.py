import os
import re
import socket
import ipaddress
from urllib.parse import quote_plus

import psycopg
from psycopg import sql


HOST_PATTERN = re.compile(r"^[A-Za-z0-9.-]+$")
TABLE_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?$")


class ConnectorConfigurationError(ValueError):
    pass


def _validate_config(config, approved_hosts):
    host = str(config.get("host", "")).strip()
    database = str(config.get("database", "")).strip()
    username = str(config.get("username", "")).strip()
    secret_reference = str(config.get("secret_reference", "")).strip()
    table = str(config.get("table", "")).strip()

    if not HOST_PATTERN.fullmatch(host):
        raise ConnectorConfigurationError("Invalid database host")
    if host not in approved_hosts:
        raise ConnectorConfigurationError("Database host is not approved")
    if not database or not username:
        raise ConnectorConfigurationError("Database and username are required")
    if not secret_reference:
        raise ConnectorConfigurationError("A secret reference is required")
    if table and not TABLE_PATTERN.fullmatch(table):
        raise ConnectorConfigurationError("Invalid table name")
    return host, database, username, secret_reference, table


def resolve_password(secret_reference):
    if not re.fullmatch(r"[A-Z][A-Z0-9_]*", secret_reference):
        raise ConnectorConfigurationError("Invalid environment secret reference")
    password = os.environ.get(secret_reference)
    if not password:
        raise ConnectorConfigurationError(
            "The configured environment secret is unavailable"
        )
    return password


def resolve_password_with_prefix(secret_reference, prefix):
    if not secret_reference.startswith(prefix):
        raise ConnectorConfigurationError(
            "Secret references must use the configured ETL secret prefix"
        )
    return resolve_password(secret_reference)


def validate_resolved_host_addresses(host, allow_private=False):
    try:
        records = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror as error:
        raise ConnectorConfigurationError(
            "Database host could not be resolved"
        ) from error

    addresses = {
        str(record[4][0])
        for record in records
        if record[4]
    }
    if not addresses:
        raise ConnectorConfigurationError("Database host resolved to no addresses")

    for address in addresses:
        try:
            parsed = ipaddress.ip_address(address)
        except ValueError as error:
            raise ConnectorConfigurationError(
                "Database host resolved to an invalid address"
            ) from error
        if parsed.is_link_local or parsed.is_reserved or parsed.is_multicast:
            raise ConnectorConfigurationError(
                "Database host resolved to a restricted network address"
            )
        if not allow_private and (
            parsed.is_loopback or parsed.is_private
        ):
            raise ConnectorConfigurationError(
                "Database host resolved to a restricted network address"
            )
    return sorted(addresses)


def test_postgres_connection(
    config,
    approved_hosts,
    timeout_seconds=5,
    allow_private_hosts=None,
):
    host, database, username, secret_reference, table = _validate_config(
        config,
        approved_hosts,
    )
    private_hosts = set(allow_private_hosts or [])
    validate_resolved_host_addresses(
        host,
        allow_private=host in private_hosts,
    )
    prefix = os.environ.get("ETL_SOURCE_SECRET_PREFIX", "ETL_SOURCE_SECRET_")
    password = resolve_password_with_prefix(secret_reference, prefix)
    try:
        port = int(config.get("port", 5432))
    except (TypeError, ValueError) as error:
        raise ConnectorConfigurationError("Invalid database port") from error
    if port < 1 or port > 65535:
        raise ConnectorConfigurationError("Invalid database port")

    connection_string = (
        f"postgresql://{quote_plus(username)}:{quote_plus(password)}"
        f"@{host}:{port}/{quote_plus(database)}"
    )
    try:
        with psycopg.connect(
            connection_string,
            connect_timeout=timeout_seconds,
            application_name="enterprise-ai-platform-etl",
        ) as connection:
            with connection.cursor() as cursor:
                cursor.execute("SET default_transaction_read_only = on")
                cursor.execute("SELECT 1")
                cursor.fetchone()
                if table:
                    cursor.execute(
                        "SELECT 1 FROM "
                        + table
                        + " LIMIT 0"
                    )
    except psycopg.Error as error:
        raise ConnectorConfigurationError(
            "PostgreSQL connection test failed"
        ) from error
    return {
        "connected": True,
        "read_only": True,
        "table": table or None,
    }


def extract_postgres_table(
    config,
    approved_hosts,
    max_rows=1000,
    timeout_seconds=5,
    allow_private_hosts=None,
):
    host, database, username, secret_reference, table = _validate_config(
        config,
        approved_hosts,
    )
    if not table:
        raise ConnectorConfigurationError("A controlled table is required")

    private_hosts = set(allow_private_hosts or [])
    validate_resolved_host_addresses(
        host,
        allow_private=host in private_hosts,
    )

    prefix = os.environ.get("ETL_SOURCE_SECRET_PREFIX", "ETL_SOURCE_SECRET_")
    password = resolve_password_with_prefix(secret_reference, prefix)
    try:
        port = int(config.get("port", 5432))
    except (TypeError, ValueError) as error:
        raise ConnectorConfigurationError("Invalid database port") from error
    if port < 1 or port > 65535:
        raise ConnectorConfigurationError("Invalid database port")

    connection_string = (
        f"postgresql://{quote_plus(username)}:{quote_plus(password)}"
        f"@{host}:{port}/{quote_plus(database)}"
    )
    try:
        with psycopg.connect(
            connection_string,
            connect_timeout=timeout_seconds,
            application_name="enterprise-ai-platform-etl",
            options="-c default_transaction_read_only=on",
        ) as connection:
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION READ ONLY")
                parts = table.split(".")
                identifier = sql.SQL(".").join(
                    sql.Identifier(part) for part in parts
                )
                cursor.execute(
                    sql.SQL("SELECT * FROM {} LIMIT %s").format(identifier),
                    (max_rows,),
                )
                names = [description.name for description in cursor.description]
                rows = cursor.fetchall()
    except psycopg.Error as error:
        raise ConnectorConfigurationError(
            "PostgreSQL source extraction failed"
        ) from error

    extracted = []
    for row_number, values in enumerate(rows, start=2):
        extracted.append({
            "row_number": row_number,
            "values": {
                str(name): value for name, value in zip(names, values)
            },
        })
    return names, extracted
