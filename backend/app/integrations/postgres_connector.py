import ipaddress
import json
import os
import re
import subprocess
import sys

import psycopg
from psycopg import sql


HOSTNAME_PATTERN = re.compile(
    r"^(?=.{1,253}$)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)"
    r"(?:\.(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?))*\.?$"
)
TABLE_PATTERN = re.compile(
    r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?$"
)
IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
SECRET_ALIAS_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
SECRET_ENV_PATTERN = re.compile(r"^[A-Z][A-Z0-9_]*$")
SECRET_PREFIX_PATTERN = re.compile(r"^[A-Z][A-Z0-9_]*_$")
METADATA_ADDRESSES = (
    ipaddress.ip_network("169.254.169.254/32"),
    ipaddress.ip_network("169.254.170.2/32"),
    ipaddress.ip_network("100.100.100.200/32"),
    ipaddress.ip_network("fd00:ec2::254/128"),
)
METADATA_HOSTNAMES = {
    "metadata",
    "metadata.google.internal",
    "metadata.azure.internal",
    "instance-data.ec2.internal",
}
DNS_RESOLUTION_TIMEOUT_SECONDS = 3
_DNS_RESOLVER_SCRIPT = """
import json
import socket
import sys

try:
    addresses = {
        str(record[4][0]).split("%", 1)[0]
        for record in socket.getaddrinfo(
            sys.argv[1],
            None,
            type=socket.SOCK_STREAM,
        )
        if record[4]
    }
except OSError:
    raise SystemExit(2)
print(json.dumps(sorted(addresses)))
"""


class ConnectorConfigurationError(ValueError):
    pass


def validate_secret_prefix(prefix):
    if not isinstance(prefix, str) or not SECRET_PREFIX_PATTERN.fullmatch(prefix):
        raise ConnectorConfigurationError(
            "The server source-secret namespace is invalid"
        )
    return prefix


def authorized_secret_environment_variable(
    tenant_id,
    secret_reference,
    bindings,
    prefix,
):
    validate_secret_prefix(prefix)
    if not isinstance(secret_reference, str) or not SECRET_ALIAS_PATTERN.fullmatch(
        secret_reference
    ):
        raise ConnectorConfigurationError("Invalid source secret reference")

    if isinstance(bindings, str):
        try:
            bindings = json.loads(bindings)
        except json.JSONDecodeError:
            raise ConnectorConfigurationError(
                "Server source-secret authorization is invalid"
            ) from None
    if not isinstance(bindings, dict):
        raise ConnectorConfigurationError(
            "Server source-secret authorization is invalid"
        )

    tenant_bindings = bindings.get(str(tenant_id))
    env_name = (
        tenant_bindings.get(secret_reference)
        if isinstance(tenant_bindings, dict)
        else None
    )
    if not isinstance(env_name, str) or not SECRET_ENV_PATTERN.fullmatch(env_name):
        raise ConnectorConfigurationError(
            "Source secret reference is not authorized for this tenant"
        )
    if not env_name.startswith(prefix) or env_name == prefix:
        raise ConnectorConfigurationError(
            "Source secret reference is not authorized for this tenant"
        )
    return env_name


def resolve_password_with_prefix(environment_variable, prefix):
    validate_secret_prefix(prefix)
    if (
        not isinstance(environment_variable, str)
        or not SECRET_ENV_PATTERN.fullmatch(environment_variable)
        or not environment_variable.startswith(prefix)
        or environment_variable == prefix
    ):
        raise ConnectorConfigurationError(
            "Source secret reference is not authorized"
        )
    password = os.environ.get(environment_variable)
    if not password:
        raise ConnectorConfigurationError(
            "The configured source secret is unavailable"
        )
    return password


def _validate_config(config, approved_hosts):
    host = str(config.get("host", "")).strip()
    database = str(config.get("database", "")).strip()
    username = str(config.get("username", "")).strip()
    secret_reference = str(config.get("secret_reference", "")).strip()
    table = str(config.get("table", "")).strip()

    try:
        ipaddress.ip_address(host)
        valid_host = True
    except ValueError:
        valid_host = HOSTNAME_PATTERN.fullmatch(host) is not None

    if not valid_host or host.lower().rstrip(".") in METADATA_HOSTNAMES:
        raise ConnectorConfigurationError("Invalid database host")
    if host not in approved_hosts:
        raise ConnectorConfigurationError("Database host is not approved")
    if not database or not username:
        raise ConnectorConfigurationError("Database and username are required")
    if not SECRET_ALIAS_PATTERN.fullmatch(secret_reference):
        raise ConnectorConfigurationError("A valid secret reference is required")
    if table and not TABLE_PATTERN.fullmatch(table):
        raise ConnectorConfigurationError("Invalid table name")
    return host, database, username, secret_reference, table


def validate_integration_config(config, approved_hosts):
    _validate_config(config, approved_hosts)
    try:
        port = int(config.get("port", 5432))
    except (TypeError, ValueError):
        raise ConnectorConfigurationError("Invalid database port") from None
    if not 1 <= port <= 65535:
        raise ConnectorConfigurationError("Invalid database port")


def _lookup_host_addresses(host, timeout_seconds=DNS_RESOLUTION_TIMEOUT_SECONDS):
    try:
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                _DNS_RESOLVER_SCRIPT,
                host,
            ],
            capture_output=True,
            check=False,
            env={},
            text=True,
            timeout=timeout_seconds,
        )
    except subprocess.TimeoutExpired:
        raise ConnectorConfigurationError(
            "Database host resolution timed out"
        ) from None
    except OSError:
        raise ConnectorConfigurationError(
            "Database host resolver is unavailable"
        ) from None
    if result.returncode != 0:
        raise ConnectorConfigurationError(
            "Database host could not be resolved"
        ) from None
    try:
        addresses = json.loads(result.stdout)
    except json.JSONDecodeError:
        raise ConnectorConfigurationError(
            "Database host resolved to invalid data"
        ) from None
    if not isinstance(addresses, list) or not all(
        isinstance(address, str) for address in addresses
    ):
        raise ConnectorConfigurationError(
            "Database host resolved to invalid data"
        )
    return addresses


def validate_resolved_host_addresses(host, allow_private=False):
    addresses = _lookup_host_addresses(host)
    if not addresses:
        raise ConnectorConfigurationError("Database host resolved to no addresses")

    parsed_addresses = []
    for address in addresses:
        try:
            parsed = ipaddress.ip_address(address)
        except ValueError:
            raise ConnectorConfigurationError(
                "Database host resolved to an invalid address"
            ) from None

        if any(parsed in network for network in METADATA_ADDRESSES):
            raise ConnectorConfigurationError(
                "Database host resolved to a cloud metadata address"
            )
        if (
            parsed.is_reserved
            or parsed.is_multicast
            or parsed.is_unspecified
            or (not allow_private and not parsed.is_global)
        ):
            raise ConnectorConfigurationError(
                "Database host resolved to a restricted network address"
            )
        parsed_addresses.append(parsed)

    return [
        str(address)
        for address in sorted(
            parsed_addresses,
            key=lambda item: (item.version, int(item)),
        )
    ]


def _connection_options(
    config,
    approved_hosts,
    secret_environment_variable,
    source_secret_prefix,
    timeout_seconds,
    allow_private_hosts,
    sslmode,
    sslrootcert,
):
    host, database, username, secret_reference, table = _validate_config(
        config,
        approved_hosts,
    )
    private_hosts = set(allow_private_hosts or [])
    addresses = validate_resolved_host_addresses(
        host,
        allow_private=host in private_hosts,
    )

    if sslmode not in {"verify-full", "disable"}:
        raise ConnectorConfigurationError("Invalid server PostgreSQL TLS mode")
    if sslmode == "disable" and host not in private_hosts:
        raise ConnectorConfigurationError(
            "TLS may only be disabled for an explicitly trusted private host"
        )
    if (
        isinstance(timeout_seconds, bool)
        or not isinstance(timeout_seconds, int)
        or not 1 <= timeout_seconds <= 60
    ):
        raise ConnectorConfigurationError("Invalid connection timeout")

    try:
        port = int(config.get("port", 5432))
    except (TypeError, ValueError):
        raise ConnectorConfigurationError("Invalid database port") from None
    if not 1 <= port <= 65535:
        raise ConnectorConfigurationError("Invalid database port")

    password = resolve_password_with_prefix(
        secret_environment_variable,
        source_secret_prefix,
    )
    return {
        "host": host,
        "hostaddr": addresses[0],
        "port": port,
        "dbname": database,
        "user": username,
        "password": password,
        "connect_timeout": timeout_seconds,
        "application_name": "enterprise-ai-platform-etl",
        "sslmode": sslmode,
        **({"sslrootcert": sslrootcert} if sslrootcert else {}),
    }, secret_reference, table


def _table_identifier(table):
    parts = table.split(".")
    if len(parts) == 1:
        parts.insert(0, "public")
    return sql.SQL(".").join(sql.Identifier(part) for part in parts)


def _column_identifiers(columns):
    if columns is None:
        return sql.SQL("*")
    if not isinstance(columns, (list, tuple)) or not columns:
        raise ConnectorConfigurationError(
            "At least one mapped source column is required"
        )
    if any(
        not isinstance(column, str)
        or not IDENTIFIER_PATTERN.fullmatch(column)
        for column in columns
    ):
        raise ConnectorConfigurationError("Invalid source column name")
    if len(set(columns)) != len(columns):
        raise ConnectorConfigurationError("Duplicate source column mapping")
    return sql.SQL(", ").join(sql.Identifier(column) for column in columns)


def _verify_read_only_role(connection, table):
    identifier = _table_identifier(table)
    relation_name = identifier.as_string(connection)
    schema_name = table.split(".")[0] if "." in table else "public"

    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT EXISTS (
                SELECT 1
                FROM pg_roles AS role
                WHERE pg_has_role(current_user, role.oid, 'SET')
                  AND (
                    role.rolsuper
                    OR role.rolcreatedb
                    OR role.rolcreaterole
                    OR role.rolbypassrls
                  )
            )
            OR has_database_privilege(
                current_user, current_database(), 'CREATE'
            )
            OR has_schema_privilege(current_user, %s, 'CREATE')
            """,
            (schema_name,),
        )
        role_can_administer = cursor.fetchone()[0]

        write_privileges = (
            "INSERT",
            "UPDATE",
            "DELETE",
            "TRUNCATE",
            "TRIGGER",
        )
        for privilege in write_privileges:
            cursor.execute(
                "SELECT has_table_privilege(current_user, %s, %s)",
                (relation_name, privilege),
            )
            if cursor.fetchone()[0]:
                raise ConnectorConfigurationError(
                    "Source database role has write access to the configured table"
                )
        if role_can_administer:
            raise ConnectorConfigurationError(
                "Source database role is not least-privilege read-only"
            )


def _set_read_only_transaction(connection):
    with connection.cursor() as cursor:
        cursor.execute("SET TRANSACTION READ ONLY")
        cursor.execute("SHOW transaction_read_only")
        if cursor.fetchone()[0].lower() != "on":
            raise ConnectorConfigurationError(
                "Could not enforce a read-only source transaction"
            )


def test_postgres_connection(
    config,
    approved_hosts,
    secret_environment_variable=None,
    source_secret_prefix="ETL_SOURCE_SECRET_",
    timeout_seconds=5,
    allow_private_hosts=None,
    sslmode="verify-full",
    sslrootcert=None,
):
    options, _, table = _connection_options(
        config,
        approved_hosts,
        secret_environment_variable,
        source_secret_prefix,
        timeout_seconds,
        allow_private_hosts,
        sslmode,
        sslrootcert,
    )
    try:
        with psycopg.connect(**options) as connection:
            _set_read_only_transaction(connection)
            if table:
                _verify_read_only_role(connection, table)
                with connection.cursor() as cursor:
                    cursor.execute(
                        sql.SQL("SELECT * FROM {} LIMIT 0").format(
                            _table_identifier(table)
                        )
                    )
    except ConnectorConfigurationError:
        raise
    except psycopg.Error:
        raise ConnectorConfigurationError(
            "PostgreSQL connection test failed"
        ) from None
    return {
        "connected": True,
        "transaction_read_only": True,
        "source_table_role_checked": bool(table),
        "table": table or None,
    }


def extract_postgres_table(
    config,
    approved_hosts,
    secret_environment_variable=None,
    source_secret_prefix="ETL_SOURCE_SECRET_",
    max_rows=1000,
    timeout_seconds=5,
    allow_private_hosts=None,
    sslmode="verify-full",
    sslrootcert=None,
    columns=None,
):
    if isinstance(max_rows, bool) or not isinstance(max_rows, int) or max_rows < 1:
        raise ConnectorConfigurationError("Invalid maximum row count")

    options, _, table = _connection_options(
        config,
        approved_hosts,
        secret_environment_variable,
        source_secret_prefix,
        timeout_seconds,
        allow_private_hosts,
        sslmode,
        sslrootcert,
    )
    if not table:
        raise ConnectorConfigurationError("A controlled table is required")
    selected_columns = _column_identifiers(columns)

    try:
        with psycopg.connect(**options) as connection:
            _set_read_only_transaction(connection)
            _verify_read_only_role(connection, table)
            with connection.cursor() as cursor:
                cursor.execute(
                    sql.SQL("SELECT {} FROM {} LIMIT %s").format(
                        selected_columns,
                        _table_identifier(table),
                    ),
                    (max_rows + 1,),
                )
                rows = cursor.fetchall()
                if len(rows) > max_rows:
                    raise ConnectorConfigurationError(
                        "Source table exceeds the configured row limit"
                    )
                names = [description.name for description in cursor.description]
    except ConnectorConfigurationError:
        raise
    except psycopg.Error:
        raise ConnectorConfigurationError(
            "PostgreSQL source extraction failed"
        ) from None

    extracted = []
    for row_number, values in enumerate(rows, start=2):
        extracted.append({
            "row_number": row_number,
            "values": {
                str(name): value for name, value in zip(names, values)
            },
        })
    return names, extracted
