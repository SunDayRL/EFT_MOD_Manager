"""全局常量与官方链接。"""

APP_NAME = "EFT MOD Manager"
APP_SUBTITLE = "SPT / SPTushonka Mod 管理 · Forge 下载与版本兼容校验"
APP_VERSION = "1.0.0"
ORG_NAME = "EFT MOD Manager"

FORGE_BASE_URL = "https://sp-mod.com"
FORGE_API_BASE = "https://sp-mod.com/api/v0"
FORGE_MODS_URL = "https://sp-mod.com/mods"
FORGE_API_DOCS_URL = "https://sp-mod.com/developers"
API_USER_AGENT = "EFT-MOD-Manager/1.0 (+https://sp-mod.com)"
API_CACHE_TTL = 600  # 秒

DEFAULT_SPT_VERSION = "5.0.0"

CLIENT_EXE = "EscapeFromTarkov.exe"
SERVER_EXE = "SPT.Server.exe"
LAUNCHER_EXE = "SPT.Launcher.exe"
FIKA_CORE_DLL = "Fika.Core.dll"
SERVER_RUNTIME_DIR = "SPT_Runtime"
REQUIRED_DOTNET_MAJOR = "10."

ARCHIVE_SUFFIXES = (".zip", ".7z", ".rar", ".tar", ".gz")

STEP_LABELS = (
    "环境预检",
    "扫描已安装 Mod",
    "检查版本兼容",
    "下载与安装",
)
