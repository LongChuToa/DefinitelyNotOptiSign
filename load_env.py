import os
from pathlib import Path

ENV_PATH = Path(__file__).resolve().parent / ".env"


def load_env(env_path: Path | str = ENV_PATH, override: bool = False) -> bool:
    """Nạp biến môi trường từ file .env vào os.environ."""
    path = Path(env_path)
    if not path.is_file():
        return False

    try:
        from dotenv import load_dotenv

        return load_dotenv(dotenv_path=path, override=override)
    except ImportError:
        loaded = False
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[len("export ") :].strip()
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip("'\"")
            if key and (override or key not in os.environ):
                os.environ[key] = value
                loaded = True
        return loaded


# Tự động nạp biến môi trường ngay khi import module
load_env()
