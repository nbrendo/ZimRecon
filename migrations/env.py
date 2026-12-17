from alembic import context

from zimrecon.db import Base, engine

url = context.config.get_main_option("sqlalchemy.url")
with engine(url).connect() as connection:
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()
