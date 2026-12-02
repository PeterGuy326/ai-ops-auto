"""Keep deleted account IDs out of future SQLite login profiles and publication targets."""

from alembic import op


revision = "a4d6732b9e10"
down_revision = "92c3e5f709ab"
branch_labels = None
depends_on = None


def _sqlite_account_ids(autoincrement: bool) -> None:
    connection = op.get_bind()
    if connection.dialect.name != "sqlite":
        return
    ddl = connection.exec_driver_sql(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'accounts'"
    ).scalar_one()
    if ("AUTOINCREMENT" in ddl.upper()) == autoincrement:
        return

    # sqlite3 in legacy transaction mode does not start a transaction for DDL.
    # Keep the parent table copy, indexes and FK checks in the same transaction.
    if not connection.connection.driver_connection.in_transaction:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
    connection.exec_driver_sql("PRAGMA defer_foreign_keys = ON")
    with op.batch_alter_table(
        "accounts", recreate="always", table_kwargs={"sqlite_autoincrement": autoincrement},
    ):
        pass

    if connection.exec_driver_sql("PRAGMA foreign_key_check").first() is not None:
        raise RuntimeError("Foreign key violation after rebuilding accounts")
    # DROP of the old parent increments SQLite's deferred violation counter.
    # The replacement now has the same IDs, as verified above.
    connection.exec_driver_sql("PRAGMA defer_foreign_keys = OFF")


def upgrade() -> None:
    _sqlite_account_ids(True)


def downgrade() -> None:
    _sqlite_account_ids(False)
