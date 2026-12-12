import math
import re
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = Path("output")
FBE_PREFIX = "FBE"
FBE_OUTPUT_DIR = OUTPUT_DIR / FBE_PREFIX
LOG_DIR = Path("logs")
DATA_DIR = Path("data")
DEMO_OUTPUT_DIR = DATA_DIR / "demo" / OUTPUT_DIR
LIVE_DB = ROOT / DATA_DIR / "contentflow.db"
DEMO_DB = ROOT / DATA_DIR / "contentflow-demo.db"
NOTEBOOK_URL = "https://notebook.google.com/"
NOTEBOOK_HOSTS = {"notebook.google.com", "notebooklm.google.com"}
FBE_REFERENCE_PATH = "/notebook/2070a6fd-9e9e-4629-86b0-c1dcdfc8c4cc"
FBE_REFERENCE_URL = NOTEBOOK_URL.rstrip("/") + FBE_REFERENCE_PATH
FBE_REFERENCE_SEQUENCE = "01"
FBE_REFERENCE_VIDEO_TITLE = "01-FBE- How Sales Funnels Book Local Service Clients"


@dataclass(frozen=True)
class BrowserConfig:
    navigation_ms: int = 30_000
    sign_in_seconds: float = 180

    def __post_init__(self):
        if type(self.navigation_ms) is not int or not 1 <= self.navigation_ms <= 120_000:
            raise ValueError("Navigation timeout must be between 1 and 120000 milliseconds.")
        if not math.isfinite(self.sign_in_seconds) or not 1 <= self.sign_in_seconds <= 900:
            raise ValueError("Observation timeout must be between 1 and 900 seconds.")

    def profile_path(self, key="contentflow") -> Path:
        if key != "contentflow" and not re.fullmatch(r"notebook-[0-9a-f]{32}", key):
            raise ValueError("Select a registered Notebook browser profile.")
        profiles = ROOT / "browser_profiles"
        profile = profiles / key
        if profiles.resolve() != profiles or profile.resolve() != profile:
            raise ValueError("The dedicated profile path must not be redirected.")
        if profile.exists() and not profile.is_dir():
            raise ValueError("The dedicated profile path must be a directory.")
        return profile
