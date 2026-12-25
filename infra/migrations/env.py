"""Alembic environment. URL comes from AAT_MIGRATION_DATABASE_URL or [alembic] sqlalchemy.url."""

from __future__ import annotations

import logging
import os

from alembic import context
from sqlalchemy import engine_from_config, pool

config = context.config

logging.basicConfig(level=logging.INFO, format="%(levelname)-5.5s [%(name)s] %(message)s")

env_url = os.environ.get("AAT_MIGRATION_DATABASE_URL")
if env_url:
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
