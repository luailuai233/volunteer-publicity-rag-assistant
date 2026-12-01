from app.config.settings import Settings


def test_render_postgres_url_uses_asyncpg() -> None:
    settings = Settings(
        _env_file=None,
        database_url="postgresql://demo:secret@database/demo",
    )
    assert settings.database_url == "postgresql+asyncpg://demo:secret@database/demo"


def test_sqlite_url_is_unchanged() -> None:
    settings = Settings(_env_file=None, database_url="sqlite+aiosqlite:///:memory:")
    assert settings.database_url == "sqlite+aiosqlite:///:memory:"
