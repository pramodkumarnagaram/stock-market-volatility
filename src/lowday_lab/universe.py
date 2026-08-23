from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass(frozen=True)
class UniverseCategory:
    name: str
    symbols: tuple[str, ...]


@dataclass(frozen=True)
class Universe:
    categories: tuple[UniverseCategory, ...]

    @property
    def unique_symbols(self) -> tuple[str, ...]:
        seen: set[str] = set()
        symbols: list[str] = []
        for category in self.categories:
            for symbol in category.symbols:
                if symbol not in seen:
                    seen.add(symbol)
                    symbols.append(symbol)
        return tuple(symbols)


def load_universe(path: str | Path) -> Universe:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    categories = []
    for name, category in raw["categories"].items():
        categories.append(
            UniverseCategory(
                name=name,
                symbols=tuple(category.get("seed_symbols", [])),
            )
        )
    return Universe(categories=tuple(categories))
