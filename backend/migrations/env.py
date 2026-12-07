from alembic import context

from app.db import admin_engine

config = context.config
target_metadata = None


def run_migrations_online() -> None:
    connectable = admin_engine()
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
    connectable.dispose()


run_migrations_online()
