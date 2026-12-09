"""Recover the expected Module 2 schema and backfill import identities.

Revision ID: d3e2f1a4c6b8
Revises: c9d14e6a8b30
"""

from collections import defaultdict
import hashlib
import json

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "d3e2f1a4c6b8"
down_revision = "c9d14e6a8b30"
branch_labels = None
depends_on = None


_COLUMN_SPECS = {
    ("workflow_definitions", "id"): (sa.Uuid(), False),
    ("workflow_definitions", "tenant_id"): (sa.Uuid(), False),
    ("workflow_definitions", "name"): (sa.String(150), False),
    ("workflow_definitions", "workflow_type"): (sa.String(80), False),
    ("workflow_definitions", "description"): (sa.Text(), True),
    ("workflow_definitions", "version"): (sa.String(40), False),
    ("workflow_definitions", "enabled"): (sa.Boolean(), False),
    (
        "workflow_definitions",
        "configuration",
    ): (postgresql.JSONB(astext_type=sa.Text()), False),
    ("workflow_definitions", "created_at"): (sa.DateTime(timezone=True), False),
    ("workflow_definitions", "updated_at"): (sa.DateTime(timezone=True), False),
    ("request_events", "actor_user_id"): (sa.Uuid(), True),
    ("request_events", "previous_state"): (sa.String(40), True),
    ("request_events", "new_state"): (sa.String(40), True),
    ("request_events", "reason"): (sa.Text(), True),
    ("workflow_runs", "workflow_definition_id"): (sa.Uuid(), True),
    ("workflow_runs", "current_step"): (sa.String(80), True),
    ("workflow_runs", "failure_reason"): (sa.Text(), True),
    (
        "workflow_runs",
        "metadata",
    ): (postgresql.JSONB(astext_type=sa.Text()), False),
    ("agent_tasks", "attempt_count"): (sa.Integer(), False),
    ("agent_tasks", "started_at"): (sa.DateTime(timezone=True), True),
    ("agent_tasks", "finished_at"): (sa.DateTime(timezone=True), True),
    ("agent_tasks", "failure_reason"): (sa.Text(), True),
    ("approval_tasks", "comments"): (sa.Text(), True),
    ("approval_tasks", "due_date"): (sa.DateTime(timezone=True), True),
    ("approval_tasks", "decision_actor_id"): (sa.Uuid(), True),
    ("approval_tasks", "created_at"): (sa.DateTime(timezone=True), False),
}

_TABLES = {"workflow_definitions"}
_UNIQUE_CONSTRAINTS = {
    ("workflow_definitions", "uq_workflow_definitions_tenant_id"): (
        "tenant_id",
        "id",
    ),
    (
        "workflow_definitions",
        "uq_workflow_definitions_tenant_name_version",
    ): ("tenant_id", "name", "version"),
    ("agent_tasks", "uq_agent_tasks_run_step"): (
        "tenant_id",
        "workflow_run_id",
        "task_type",
    ),
}
_FOREIGN_KEYS = {
    ("workflow_definitions", "fk_workflow_definitions_tenant_id_tenants"): (
        ("tenant_id",),
        "tenants",
        ("id",),
        "CASCADE",
    ),
    ("request_events", "fk_request_events_tenant_id_users"): (
        ("tenant_id", "actor_user_id"),
        "users",
        ("tenant_id", "id"),
        None,
    ),
    (
        "workflow_runs",
        "fk_workflow_runs_tenant_id_workflow_definitions",
    ): (
        ("tenant_id", "workflow_definition_id"),
        "workflow_definitions",
        ("tenant_id", "id"),
        None,
    ),
}
_INDEXES = {
    ("workflow_definitions", "ix_workflow_definitions_tenant_enabled"): (
        ("tenant_id", "enabled"),
        False,
    ),
    ("business_requests", "ix_business_requests_tenant_creator"): (
        ("tenant_id", "submitted_by"),
        False,
    ),
    ("business_requests", "ix_business_requests_tenant_type"): (
        ("tenant_id", "request_type"),
        False,
    ),
    ("approval_tasks", "ix_approval_tasks_tenant_status"): (
        ("tenant_id", "status"),
        False,
    ),
}

_EXPECTED_OBJECTS = (
    {("table", table) for table in _TABLES}
    | {("column", *key) for key in _COLUMN_SPECS}
    | {("unique", *key) for key in _UNIQUE_CONSTRAINTS}
    | {("foreign_key", *key) for key in _FOREIGN_KEYS}
    | {("index", *key) for key in _INDEXES}
)
_BASE_TABLES = {
    "tenants",
    "users",
    "business_requests",
    "request_events",
    "workflow_runs",
    "agent_tasks",
    "approval_tasks",
}

_IDENTITY_FIELDS = {
    "purchase_request": ("external_request_id",),
    "customer_complaint": ("external_ticket_id",),
    "financial_transaction": ("external_transaction_id",),
    "employee_request": ("external_request_id",),
    "vendor_invoice": ("vendor_id", "invoice_number"),
    "operational_issue": ("external_incident_id",),
}


def _column_type_matches(actual, expected, dialect):
    return actual.compile(dialect=dialect).lower() == expected.compile(
        dialect=dialect
    ).lower()


def _foreign_key_signature(foreign_key):
    options = foreign_key.get("options") or {}
    return (
        tuple(foreign_key["constrained_columns"]),
        foreign_key["referred_table"],
        tuple(foreign_key["referred_columns"]),
        (options.get("ondelete") or "").upper() or None,
    )


def _assert_no_equivalent_renamed_objects(inspector):
    tables = set(inspector.get_table_names())
    for (table, name), expected_columns in _UNIQUE_CONSTRAINTS.items():
        if table not in tables:
            continue
        for existing in inspector.get_unique_constraints(table):
            if (
                tuple(existing.get("column_names") or ()) == expected_columns
                and existing.get("name") != name
            ):
                raise RuntimeError(
                    f"Unexpected equivalent unique constraint on {table}; "
                    "manual migration review is required"
                )

    for (table, name), (expected_columns, expected_unique) in _INDEXES.items():
        if table not in tables:
            continue
        for existing in inspector.get_indexes(table):
            if (
                tuple(existing.get("column_names") or ()) == expected_columns
                and bool(existing.get("unique")) == expected_unique
                and existing.get("name") != name
            ):
                raise RuntimeError(
                    f"Unexpected equivalent index on {table}; "
                    "manual migration review is required"
                )

    for (table, name), expected_signature in _FOREIGN_KEYS.items():
        if table not in tables:
            continue
        for existing in inspector.get_foreign_keys(table):
            if (
                _foreign_key_signature(existing) == expected_signature
                and existing.get("name") != name
            ):
                raise RuntimeError(
                    f"Unexpected equivalent foreign key on {table}; "
                    "manual migration review is required"
                )


def _validate_existing_objects(bind, inspector, tables):
    dialect = bind.dialect
    for table in _BASE_TABLES:
        if table not in tables:
            raise RuntimeError(
                f"Required base table {table} is missing; "
                "the existing schema cannot be recovered safely"
            )

    for (table, column), (expected_type, expected_nullable) in _COLUMN_SPECS.items():
        if table not in tables:
            continue
        columns = {
            entry["name"]: entry
            for entry in inspector.get_columns(table)
        }
        actual = columns.get(column)
        if actual is None:
            continue
        if (
            not _column_type_matches(actual["type"], expected_type, dialect)
            or actual["nullable"] != expected_nullable
            or actual.get("default") is not None
        ):
            raise RuntimeError(
                f"Existing column {table}.{column} does not match the "
                "expected Module 2 schema"
            )

    for table in _TABLES:
        if table not in tables:
            continue
        actual_names = {
            entry["name"] for entry in inspector.get_columns(table)
        }
        expected_names = {
            column for candidate, column in _COLUMN_SPECS if candidate == table
        }
        if actual_names != expected_names:
            raise RuntimeError(
                "Existing workflow_definitions columns do not match the "
                "expected Module 2 schema"
            )
        primary_key = inspector.get_pk_constraint(table)
        if (
            primary_key.get("name") != "pk_workflow_definitions"
            or tuple(primary_key.get("constrained_columns") or ()) != ("id",)
        ):
            raise RuntimeError(
                "Existing workflow_definitions primary key is incompatible"
            )

    for (table, name), expected_columns in _UNIQUE_CONSTRAINTS.items():
        if table not in tables:
            continue
        existing = {
            entry.get("name"): tuple(entry.get("column_names") or ())
            for entry in inspector.get_unique_constraints(table)
        }
        if name in existing and existing[name] != expected_columns:
            raise RuntimeError(
                f"Existing constraint {name} has an incompatible definition"
            )

    for (table, name), expected_signature in _FOREIGN_KEYS.items():
        if table not in tables:
            continue
        existing = {
            entry.get("name"): _foreign_key_signature(entry)
            for entry in inspector.get_foreign_keys(table)
        }
        if name in existing and existing[name] != expected_signature:
            raise RuntimeError(
                f"Existing foreign key {name} has an incompatible definition"
            )

    for (table, name), (expected_columns, expected_unique) in _INDEXES.items():
        if table not in tables:
            continue
        existing = {
            entry.get("name"): (
                tuple(entry.get("column_names") or ()),
                bool(entry.get("unique")),
            )
            for entry in inspector.get_indexes(table)
        }
        if name in existing and existing[name] != (
            expected_columns,
            expected_unique,
        ):
            raise RuntimeError(
                f"Existing index {name} has an incompatible definition"
            )


def _module2_schema_state(bind):
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    _validate_existing_objects(bind, inspector, tables)
    _assert_no_equivalent_renamed_objects(inspector)

    present = set()
    for table in _TABLES & tables:
        present.add(("table", table))

    for table, column in _COLUMN_SPECS:
        if table in tables and column in {
            entry["name"] for entry in inspector.get_columns(table)
        }:
            present.add(("column", table, column))

    for table, name in _UNIQUE_CONSTRAINTS:
        if table in tables and name in {
            entry.get("name") for entry in inspector.get_unique_constraints(table)
        }:
            present.add(("unique", table, name))

    for table, name in _FOREIGN_KEYS:
        if table in tables and name in {
            entry.get("name") for entry in inspector.get_foreign_keys(table)
        }:
            present.add(("foreign_key", table, name))

    for table, name in _INDEXES:
        if table in tables and name in {
            entry.get("name") for entry in inspector.get_indexes(table)
        }:
            present.add(("index", table, name))

    if "workflow_definitions" in tables:
        primary_key = inspector.get_pk_constraint("workflow_definitions")
        if (
            primary_key.get("name") == "pk_workflow_definitions"
            and tuple(primary_key.get("constrained_columns") or ()) == ("id",)
        ):
            present.add(("primary_key", "workflow_definitions"))
        else:
            raise RuntimeError(
                "Existing workflow_definitions primary key is incompatible"
            )
    expected = _EXPECTED_OBJECTS | {("primary_key", "workflow_definitions")}
    return present, expected


def _create_module2_schema():
    json_type = sa.JSON().with_variant(
        postgresql.JSONB(astext_type=sa.Text()),
        "postgresql",
    )
    op.create_table(
        "workflow_definitions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("workflow_type", sa.String(length=80), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("version", sa.String(length=40), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("configuration", json_type, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_workflow_definitions_tenant_id_tenants",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_workflow_definitions"),
        sa.UniqueConstraint(
            "tenant_id",
            "id",
            name="uq_workflow_definitions_tenant_id",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "name",
            "version",
            name="uq_workflow_definitions_tenant_name_version",
        ),
    )
    op.create_index(
        "ix_workflow_definitions_tenant_enabled",
        "workflow_definitions",
        ["tenant_id", "enabled"],
        unique=False,
    )
    op.create_index(
        "ix_business_requests_tenant_creator",
        "business_requests",
        ["tenant_id", "submitted_by"],
        unique=False,
    )
    op.create_index(
        "ix_business_requests_tenant_type",
        "business_requests",
        ["tenant_id", "request_type"],
        unique=False,
    )

    op.add_column(
        "request_events",
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
    )
    op.add_column(
        "request_events",
        sa.Column("previous_state", sa.String(length=40), nullable=True),
    )
    op.add_column(
        "request_events",
        sa.Column("new_state", sa.String(length=40), nullable=True),
    )
    op.add_column("request_events", sa.Column("reason", sa.Text(), nullable=True))
    op.create_foreign_key(
        "fk_request_events_tenant_id_users",
        "request_events",
        "users",
        ["tenant_id", "actor_user_id"],
        ["tenant_id", "id"],
    )

    op.add_column(
        "workflow_runs",
        sa.Column("workflow_definition_id", sa.Uuid(), nullable=True),
    )
    op.add_column(
        "workflow_runs",
        sa.Column("current_step", sa.String(length=80), nullable=True),
    )
    op.add_column(
        "workflow_runs",
        sa.Column("failure_reason", sa.Text(), nullable=True),
    )
    op.add_column(
        "workflow_runs",
        sa.Column(
            "metadata",
            sa.JSON().with_variant(
                postgresql.JSONB(astext_type=sa.Text()),
                "postgresql",
            ),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.alter_column("workflow_runs", "metadata", server_default=None)
    op.create_foreign_key(
        "fk_workflow_runs_tenant_id_workflow_definitions",
        "workflow_runs",
        "workflow_definitions",
        ["tenant_id", "workflow_definition_id"],
        ["tenant_id", "id"],
    )

    op.add_column(
        "agent_tasks",
        sa.Column(
            "attempt_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )
    op.alter_column("agent_tasks", "attempt_count", server_default=None)
    op.add_column(
        "agent_tasks",
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "agent_tasks",
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "agent_tasks",
        sa.Column("failure_reason", sa.Text(), nullable=True),
    )
    op.create_unique_constraint(
        "uq_agent_tasks_run_step",
        "agent_tasks",
        ["tenant_id", "workflow_run_id", "task_type"],
    )

    op.add_column(
        "approval_tasks",
        sa.Column("comments", sa.Text(), nullable=True),
    )
    op.add_column(
        "approval_tasks",
        sa.Column("due_date", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "approval_tasks",
        sa.Column("decision_actor_id", sa.Uuid(), nullable=True),
    )
    op.add_column(
        "approval_tasks",
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.alter_column("approval_tasks", "created_at", server_default=None)
    op.create_index(
        "ix_approval_tasks_tenant_status",
        "approval_tasks",
        ["tenant_id", "status"],
        unique=False,
    )


def _identity_key(request_type, payload):
    fields = _IDENTITY_FIELDS.get(request_type)
    if fields is None:
        return None, "invalid"
    if not isinstance(payload, dict):
        return None, "invalid"

    identity = {}
    for field in fields:
        value = payload.get(field)
        if not isinstance(value, str) or not value.strip():
            return None, "missing"
        identity[field] = value.strip()

    canonical = json.dumps(
        {"request_type": request_type, "identity": identity},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest(), None


def backfill_legacy_identity_keys(bind):
    rows = bind.execute(
        sa.text(
            """
            SELECT id, tenant_id, request_type, payload, import_identity_key
            FROM business_requests
            ORDER BY tenant_id, request_type, id
            FOR UPDATE
            """
        )
    ).mappings()

    planned = []
    identities = defaultdict(list)
    counts = {"backfilled": 0, "already_present": 0, "missing": 0, "invalid": 0}
    for row in rows:
        key, reason = _identity_key(row["request_type"], row["payload"])
        existing_key = row["import_identity_key"]
        if key is None:
            if existing_key is not None:
                raise RuntimeError(
                    "A stored import identity cannot be verified against its "
                    f"request payload (request_id={row['id']})"
                )
            counts[reason] += 1
            continue
        if existing_key is not None and existing_key != key:
            raise RuntimeError(
                "A stored import identity does not match its request payload "
                f"(request_id={row['id']})"
            )
        scope = (str(row["tenant_id"]), row["request_type"], key)
        identities[scope].append(str(row["id"]))
        if existing_key is None:
            planned.append((row["id"], key))
        else:
            counts["already_present"] += 1

    collisions = [
        (scope, sorted(request_ids))
        for scope, request_ids in identities.items()
        if len(request_ids) > 1
    ]
    if collisions:
        collisions.sort(key=lambda item: item[0])
        report = "; ".join(
            "tenant={}, category={}, key={}, request_ids={}".format(
                tenant_id,
                request_type,
                key,
                ",".join(request_ids),
            )
            for (tenant_id, request_type, key), request_ids in collisions
        )
        raise RuntimeError(
            "Legacy import identity collisions detected: " + report
        )

    for request_id, key in planned:
        bind.execute(
            sa.text(
                """
                UPDATE business_requests
                SET import_identity_key = :identity_key
                WHERE id = :request_id AND import_identity_key IS NULL
                """
            ),
            {"identity_key": key, "request_id": request_id},
        )
        counts["backfilled"] += 1
    return counts


def upgrade():
    bind = op.get_bind()
    present, expected = _module2_schema_state(bind)
    if present == expected:
        pass
    elif not present:
        _create_module2_schema()
    else:
        missing = sorted(expected - present)
        raise RuntimeError(
            "The existing schema is only partially consistent with the "
            f"Module 2 baseline; missing expected objects: {missing}"
        )
    backfill_legacy_identity_keys(bind)


def downgrade():
    raise RuntimeError(
        "This forward recovery migration is intentionally irreversible. "
        "Restore a verified backup or use a new forward migration."
    )
