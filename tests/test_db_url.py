from haggle.db.session import normalize_url


def test_render_and_neon_urls_use_psycopg() -> None:
    assert normalize_url("postgres://u:p@h:5432/d") == "postgresql+psycopg://u:p@h:5432/d"
    assert (
        normalize_url("postgresql://u:p@h/d?sslmode=require")
        == "postgresql+psycopg://u:p@h/d?sslmode=require"
    )


def test_other_urls_unchanged() -> None:
    assert normalize_url("postgresql+psycopg://u@h/d") == "postgresql+psycopg://u@h/d"
    assert normalize_url("sqlite:///./var/haggle.db") == "sqlite:///./var/haggle.db"
