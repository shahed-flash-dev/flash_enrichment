"""Schema introspection tests.

These tests inspect `Base.metadata` directly — they don't open a database
connection, so they pass whether or not Postgres is running. The point is
to catch schema regressions (missing columns, broken FKs, dropped
constraints) at unit-test speed.
"""
from __future__ import annotations

from sqlalchemy import CheckConstraint, ForeignKey, UniqueConstraint

from src.models import (
    AgentInstruction,
    Base,
    Company,
    CreditTransaction,
    EnrichmentLog,
    Person,
    SearchCache,
    TechSignature,
    TimestampMixin,
    User,
)

EXPECTED_TABLES = {
    "users",
    "companies",
    "people",
    "search_cache",
    "enrichment_logs",
    "agent_instructions",
    "tech_signatures",
    "credit_transactions",
}


def test_all_eight_tables_registered() -> None:
    """Importing src.models registers exactly the 8 expected tables."""
    actual = set(Base.metadata.tables.keys())

    assert actual == EXPECTED_TABLES, (
        f"Unexpected table set. Missing: {EXPECTED_TABLES - actual}, "
        f"extra: {actual - EXPECTED_TABLES}"
    )
    assert len(Base.metadata.tables) == 8


def test_users_has_required_columns() -> None:
    """The `users` table exposes every column the spec requires."""
    columns = {c.name for c in User.__table__.columns}

    required = {
        "id",
        "email",
        "password_hash",
        "product_description",
        "plan",
        "credits_balance",
        "created_at",
        "updated_at",
    }
    assert required.issubset(columns), f"Missing columns: {required - columns}"

    # email must be unique and indexed.
    email_col = User.__table__.c.email
    assert email_col.unique is True
    assert email_col.index is True


def test_companies_uses_domain_as_primary_key() -> None:
    """`companies.domain` is the primary key (string, not surrogate id)."""
    pk_columns = [c.name for c in Company.__table__.primary_key.columns]

    assert pk_columns == ["domain"]
    assert Company.__table__.c.domain.primary_key is True


def test_people_has_fk_to_companies_domain() -> None:
    """`people.company_domain` references `companies.domain`."""
    company_domain_col = Person.__table__.c.company_domain

    fks = list(company_domain_col.foreign_keys)
    assert len(fks) == 1
    fk: ForeignKey = fks[0]
    assert fk.column.table.name == "companies"
    assert fk.column.name == "domain"

    # The FK column should also be indexed for join performance.
    assert company_domain_col.index is True


def test_enrichment_logs_has_fk_to_users_id() -> None:
    """`enrichment_logs.user_id` references `users.id`."""
    user_id_col = EnrichmentLog.__table__.c.user_id

    fks = list(user_id_col.foreign_keys)
    assert len(fks) == 1
    fk: ForeignKey = fks[0]
    assert fk.column.table.name == "users"
    assert fk.column.name == "id"


def test_credit_transactions_has_fk_to_users_id() -> None:
    """`credit_transactions.user_id` references `users.id`."""
    user_id_col = CreditTransaction.__table__.c.user_id

    fks = list(user_id_col.foreign_keys)
    assert len(fks) == 1
    fk: ForeignKey = fks[0]
    assert fk.column.table.name == "users"
    assert fk.column.name == "id"


def test_agent_instructions_unique_on_name_and_version() -> None:
    """`agent_instructions` has a UNIQUE constraint on (agent_name, version)."""
    uniques = [
        c
        for c in AgentInstruction.__table__.constraints
        if isinstance(c, UniqueConstraint)
    ]

    assert any(
        {col.name for col in uc.columns} == {"agent_name", "version"}
        for uc in uniques
    ), "Missing UNIQUE constraint on (agent_name, version)"


def test_search_cache_has_index_on_expires_at() -> None:
    """`search_cache` has an index on `expires_at` for cleanup sweeps."""
    indexed_cols = {
        col.name
        for ix in SearchCache.__table__.indexes
        for col in ix.columns
    }

    assert "expires_at" in indexed_cols


def test_tech_signatures_has_check_on_confidence_weight() -> None:
    """`tech_signatures.confidence_weight` is bounded to 0–100 by CHECK."""
    checks = [
        c
        for c in TechSignature.__table__.constraints
        if isinstance(c, CheckConstraint)
    ]

    assert any(
        "confidence_weight" in str(c.sqltext) for c in checks
    ), "Missing CHECK constraint on confidence_weight"


def test_users_has_check_on_credits_balance_nonneg() -> None:
    """`users.credits_balance` has a non-negative CHECK constraint."""
    checks = [
        c for c in User.__table__.constraints if isinstance(c, CheckConstraint)
    ]

    assert any(
        "credits_balance" in str(c.sqltext) for c in checks
    ), "Missing non-negative CHECK on credits_balance"


def test_timestamp_mixin_provides_both_columns() -> None:
    """`TimestampMixin` is responsible for `created_at` and `updated_at`."""
    # Verify the mixin itself declares both attributes.
    assert hasattr(TimestampMixin, "created_at")
    assert hasattr(TimestampMixin, "updated_at")

    # And that a model using the mixin actually has those columns at
    # the table level (i.e. SQLAlchemy picked them up correctly).
    user_columns = {c.name for c in User.__table__.columns}
    assert "created_at" in user_columns
    assert "updated_at" in user_columns
