"""Where a market's files are. The first market is this folder; another one is a folder inside it."""

import shutil
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from market.engine import Prospect, read_prospects

HERE = Path(__file__).resolve().parent
REGISTRIES = HERE.parent / "registries"
# another market brings its own of these; from the rest it only replaces the files it names
OWN = ("jobs", "products", "templates")


@dataclass(frozen=True)
class MarketFiles:
    folder: Path = HERE
    hears: dict[str, str] = field(default_factory=dict)
    buys: str = "Yes, please go ahead and order the pilot."

    def script(self, name: str) -> Path:
        """This market's own owner or staff, or the first market's when it has none."""
        own = self.folder / name
        return own if own.exists() else HERE / name

    def prospects(self) -> list[Prospect]:
        return read_prospects(self.folder / "prospects.yaml")

    def copy_registries(self, to: Path):
        shutil.copytree(REGISTRIES, to)
        if (self.folder / "registries").is_dir():
            for name in OWN:
                shutil.rmtree(to / name)
            shutil.copytree(self.folder / "registries", to, dirs_exist_ok=True)


def market_files(name: str | None = None) -> MarketFiles:
    if not name:
        return MarketFiles()
    folder = HERE / name
    if not (folder / "market.yaml").exists():
        return MarketFiles(folder)
    return MarketFiles(folder, **yaml.safe_load((folder / "market.yaml").read_text(encoding="utf-8")))
