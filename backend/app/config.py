"""Runtime configuration, read from environment variables (or a .env file)."""
import os
from pathlib import Path


def _load_dotenv() -> None:
    for candidate in (Path.cwd() / ".env", Path(__file__).resolve().parents[2] / ".env"):
        if candidate.is_file():
            for raw in candidate.read_text().splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
            return


_load_dotenv()


def _bool(name: str, default: str) -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")


class Settings:
    def __init__(self) -> None:
        # Any SQLAlchemy URL works: sqlite, postgresql+psycopg, mysql+pymysql, mssql+pyodbc ...
        self.database_url: str = os.getenv("WMS_DATABASE_URL", "sqlite:///./wms.db")
        self.secret_key: str = os.getenv("WMS_SECRET_KEY", "dev-secret-change-me")
        self.token_ttl_hours: int = int(os.getenv("WMS_TOKEN_TTL_HOURS", "12"))
        self.admin_username: str = os.getenv("WMS_ADMIN_USERNAME", "admin")
        self.admin_password: str = os.getenv("WMS_ADMIN_PASSWORD", "admin")
        self.seed_demo_data: bool = _bool("WMS_SEED_DEMO_DATA", "true")
        self.cors_origins: list[str] = [
            o.strip() for o in os.getenv("WMS_CORS_ORIGINS", "http://localhost:5173").split(",") if o.strip()
        ]
        self.app_name: str = os.getenv("WMS_APP_NAME", "Dockyard WMS")
        # Base URL external systems use to call back into this WMS (included in outbound payloads)
        self.public_url: str = os.getenv("WMS_PUBLIC_URL", "http://localhost:8000").rstrip("/")
        # Background delivery of outbound integration messages
        self.dispatcher_enabled: bool = _bool("WMS_DISPATCHER_ENABLED", "true")
        self.shopify_sync_enabled: bool = _bool("WMS_SHOPIFY_SYNC_ENABLED", "true")
        self.dispatch_interval: float = float(os.getenv("WMS_DISPATCH_INTERVAL_SECONDS", "2"))
        # Demo / test tools (routers/demo.py): failure switches for recording failure scenarios. Off by default.
        self.demo_tools: bool = _bool("WMS_DEMO_TOOLS", "false")
        self.mock_picking_url: str = os.getenv("MOCK_PICKING_URL", "http://mock-picking:9100").rstrip("/")
        self.mock_picking_api_key: str = os.getenv("MOCK_PICKING_API_KEY", "")
        # mock KFX finishing orders (demo tools): where KFX's "order updated" notifications go. Empty = the address of
        # the integration endpoint the task was handed over to (the SOFTBOT Platform), with that endpoint's sign-in
        self.mock_kfx_sbp_url: str = os.getenv("MOCK_KFX_SBP_URL", "").rstrip("/")
        self.mock_kfx_goods_out_path: str = os.getenv("MOCK_KFX_GOODS_OUT_PATH", "/kfx/goods-out-order")
        self.mock_kfx_goods_in_path: str = os.getenv("MOCK_KFX_GOODS_IN_PATH", "/kfx/goods-in-order")
        self.mock_kfx_goods_in_partial_path: str = os.getenv("MOCK_KFX_GOODS_IN_PARTIAL_PATH", "/kfx/goods-in-line/partial")


settings = Settings()
