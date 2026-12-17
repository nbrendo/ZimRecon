"""Environment-based settings. A local .env file is read if present."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_dotenv(path: Path = ROOT / ".env") -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


load_dotenv()


def database_url() -> str:
    url = os.getenv("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set (copy .env.example to .env)")
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


def raw_dir() -> Path:
    return Path(os.getenv("ZIMRECON_RAW_DIR", ROOT / "data" / "raw"))


def api_keys() -> dict[str, tuple[str, str]]:
    """ZIMRECON_API_KEYS="key:name:role,..." -> {key: (name, role)}."""
    keys = {}
    for item in filter(None, os.getenv("ZIMRECON_API_KEYS", "").split(",")):
        key, name, role = item.strip().split(":")
        if role not in {"viewer", "analyst", "operator"}:
            raise RuntimeError(f"unknown role {role!r}")
        if len(key) < 16:
            raise RuntimeError("API keys must be at least 16 characters")
        keys[key] = (name, role)
    return keys
