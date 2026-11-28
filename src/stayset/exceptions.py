"""Project-specific exception hierarchy."""

from __future__ import annotations


class AppError(Exception):
    """Base exception for the application."""


class ConfigurationError(AppError):
    """Raised when the configuration file is missing, unreadable, or invalid."""


class UnknownSettingError(AppError):
    """Raised when a setting id is not present in the catalog."""

    def __init__(self, setting_id: str, suggestions: list[str] | None = None) -> None:
        hint = (
            f" Did you mean: {', '.join(suggestions)}?"
            if suggestions is not None and suggestions
            else ""
        )
        super().__init__(f"Unknown setting '{setting_id}'.{hint}")
        self.setting_id = setting_id
        self.suggestions = suggestions or []


class InvalidValueError(AppError):
    """Raised when a value does not satisfy a setting's value spec."""


class CatalogError(AppError):
    """Raised when setting definitions are malformed or conflict."""


class BackendError(AppError):
    """Raised when a system backend (registry, file, command) fails."""


class AccessDeniedError(BackendError):
    """Raised when a backend operation needs administrator rights."""


class UnsupportedError(BackendError):
    """Raised when a backend is not available on this machine."""


class JournalError(AppError):
    """Raised when the change journal cannot be read or replayed."""
