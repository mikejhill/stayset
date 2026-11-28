"""The catalog: every setting the tool knows about, from all sources."""

from __future__ import annotations

import difflib
import fnmatch
import importlib
import importlib.util
import logging
import pkgutil
from collections.abc import Iterable, Iterator
from pathlib import Path
from types import ModuleType

from stayset import definitions
from stayset.contract import Setting
from stayset.exceptions import CatalogError, UnknownSettingError
from stayset.models import Category

logger = logging.getLogger(__name__)


class Catalog:
    """An immutable, id-indexed collection of settings."""

    def __init__(self, settings: Iterable[Setting]) -> None:
        self._settings: dict[str, Setting] = {}
        for setting in settings:
            if setting.id in self._settings:
                raise CatalogError(f"Setting id '{setting.id}' is defined twice")
            self._settings[setting.id] = setting

    def __len__(self) -> int:
        """Return the number of settings in the catalog."""
        return len(self._settings)

    def __iter__(self) -> Iterator[Setting]:
        """Iterate settings in id order."""
        return iter(sorted(self._settings.values(), key=lambda s: s.id))

    def __contains__(self, setting_id: object) -> bool:
        """Return True when a setting with this id exists."""
        return setting_id in self._settings

    @property
    def ids(self) -> list[str]:
        """Sorted setting ids."""
        return sorted(self._settings)

    def get(self, setting_id: str) -> Setting:
        """Return a setting by id.

        Raises:
            UnknownSettingError: With close matches as suggestions.
        """
        setting = self._settings.get(setting_id)
        if setting is None:
            raise UnknownSettingError(setting_id, self.suggest(setting_id))
        return setting

    def suggest(self, setting_id: str) -> list[str]:
        """Ids that look like ``setting_id``."""
        return difflib.get_close_matches(setting_id, self.ids, n=3, cutoff=0.6)

    def search(
        self, text: str | None = None, category: Category | None = None
    ) -> list[Setting]:
        """Settings matching free text and/or a category."""
        return [
            setting
            for setting in self
            if (category is None or setting.info.category is category)
            and (text is None or text == "" or setting.info.matches(text))
        ]

    def select(self, patterns: Iterable[str]) -> list[Setting]:
        """Settings whose id matches any glob-like pattern (``edge.*``)."""
        compiled = list(patterns)
        if not compiled:
            return list(self)
        return [s for s in self if any(_GlobMatcher.match(s.id, p) for p in compiled)]

    def merged(self, extra: Iterable[Setting]) -> Catalog:
        """A new catalog with ``extra`` settings added."""
        return Catalog([*self._settings.values(), *extra])


class _GlobMatcher:
    """Matches ids against ``*`` wildcards, prefix ``area.`` and exact ids."""

    @staticmethod
    def match(setting_id: str, pattern: str) -> bool:
        """Return True when the id matches an exact id, ``area.`` prefix, or glob."""
        if pattern.endswith("."):
            return setting_id.startswith(pattern)
        if "*" in pattern or "?" in pattern:
            return fnmatch.fnmatchcase(setting_id, pattern)
        return setting_id == pattern or setting_id.startswith(pattern + ".")


class CatalogLoader:
    """Discovers settings from built-in modules and the user's plugin folder.

    Adding a setting means adding an object to a ``SETTINGS`` tuple in any
    module under :mod:`stayset.definitions` (or a ``*.py`` file in
    the plugin folder). Nothing has to be registered anywhere else.
    """

    def __init__(self, plugin_dir: Path | None = None) -> None:
        self._plugin_dir = plugin_dir

    def load(self) -> Catalog:
        """Load built-in and plugin settings.

        Raises:
            CatalogError: If a module is malformed or ids collide.
        """
        settings = list(self.builtin())
        settings.extend(self.plugins())
        return Catalog(settings)

    def builtin(self) -> Iterator[Setting]:
        """Settings from every module in :mod:`stayset.definitions`."""
        for module_info in pkgutil.iter_modules(definitions.__path__):
            module = importlib.import_module(
                f"{definitions.__name__}.{module_info.name}"
            )
            yield from self._settings_of(module)

    def plugins(self) -> Iterator[Setting]:
        """Settings from ``*.py`` files in the plugin folder."""
        if self._plugin_dir is None or not self._plugin_dir.is_dir():
            return
        for path in sorted(self._plugin_dir.glob("*.py")):
            if path.name.startswith("_"):
                continue
            yield from self._settings_of(self._import_file(path))

    @staticmethod
    def _import_file(path: Path) -> ModuleType:
        """Import a plugin module from a file path."""
        name = f"stayset_plugin_{path.stem}"
        spec = importlib.util.spec_from_file_location(name, path)
        if spec is None or spec.loader is None:
            raise CatalogError(f"Cannot load plugin {path}")
        module = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(module)
        except (ImportError, SyntaxError, AttributeError, NameError) as err:
            raise CatalogError(f"Plugin {path} failed to load: {err}") from err
        logger.debug("Loaded plugin %s", path)
        return module

    @staticmethod
    def _settings_of(module: ModuleType) -> list[Setting]:
        """Return the SETTINGS a plugin module exports, checking their types."""
        found = getattr(module, "SETTINGS", None)
        if found is None:
            raise CatalogError(f"{module.__name__} does not define SETTINGS")
        settings: list[Setting] = []
        for item in found:
            if not isinstance(item, Setting):
                raise CatalogError(
                    f"{module.__name__}.SETTINGS contains {item!r}, not a Setting"
                )
            settings.append(item)
        return settings
