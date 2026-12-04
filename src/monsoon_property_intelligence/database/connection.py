from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
from psycopg import Connection

from monsoon_property_intelligence.config import Settings


def psycopg_dsn(settings: Settings) -> str:
    return settings.database_url.replace("postgresql+psycopg://", "postgresql://", 1)


@contextmanager
def database_connection(settings: Settings) -> Iterator[Connection[tuple[object, ...]]]:
    with psycopg.connect(psycopg_dsn(settings)) as connection:
        yield connection
