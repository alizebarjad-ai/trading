"""Alembic environment with fail-closed, explicitly pinned database targeting."""

from __future__ import annotations

import logging
import os

from alembic import context
from sqlalchemy import engine_from_config, pool
from sqlalchemy.engine import make_url

config = context.config

logging.basicConfig(level=logging.INFO, format="%(levelname)-5.5s [%(name)s] %(message)s")

env_url = os.environ.get("AAT_MIGRATION_DATABASE_URL", "").strip()
expected_host = os.environ.get("AAT_MIGRATION_EXPECTED_HOST", "").strip()
expected_database = os.environ.get("AAT_MIGRATION_EXPECTED_DATABASE", "").strip()

if not env_url:
    raise RuntimeError(
        "AAT_MIGRATION_DATABASE_URL is required; refusing to use an implicit alembic.ini URL."
    )
if not expected_host or not expected_database:
    raise RuntimeError(
        "AAT_MIGRATION_EXPECTED_HOST and AAT_MIGRATION_EXPECTED_DATABASE are required "
        "to pin the migration target."
    )

target_url = make_url(env_url)
if target_url.host != expected_host or target_url.database != expected_database:
    raise RuntimeError(
        "Migration target mismatch: the supplied URL does not match "
        "AAT_MIGRATION_EXPECTED_HOST / AAT_MIGRATION_EXPECTED_DATABASE."
    )

# configparser treats % specially; escape it.
config.set_main_option("sqlalchemy.url", env_url.replace("%", "%%"))


def run_migrations_offline() -> None:
    context.configure(url=config.get_main_option("sqlalchemy.url"), literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
