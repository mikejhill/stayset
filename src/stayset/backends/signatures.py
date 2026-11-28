"""Authenticode signers of the DLLs and programs behind shell entries."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Protocol

from stayset.backends.packages import POWERSHELL
from stayset.backends.system import CommandRunner
from stayset.exceptions import BackendError, UnsupportedError
from stayset.values import JsonObject

# Paths per PowerShell call, to stay well below the command-line length limit.
BATCH: Final = 40


@dataclass(frozen=True, slots=True)
class Signature:
    """What Windows says about a file's digital signature."""

    status: str
    signer: str = ""

    @property
    def valid(self) -> bool:
        """Whether the signature verified."""
        return self.status == "Valid"

    def to_dict(self) -> JsonObject:
        """Serialize for JSON output."""
        return {"status": self.status, "signer": self.signer, "valid": self.valid}


class SignatureBackend(Protocol):
    """Looks up file signatures."""

    def signatures(self, paths: Sequence[str]) -> dict[str, Signature]:
        """Signature per path; paths that do not exist are left out."""
        ...


class PowerShellSignatures:
    """``Get-AuthenticodeSignature`` in batches. Read-only."""

    def __init__(self, runner: CommandRunner) -> None:
        self._runner = runner

    def signatures(self, paths: Sequence[str]) -> dict[str, Signature]:
        """Query every path.

        Raises:
            BackendError: If PowerShell fails or prints something unexpected.
        """
        unique = sorted({p for p in paths if p})
        found: dict[str, Signature] = {}
        for start in range(0, len(unique), BATCH):
            found.update(self._batch(unique[start : start + BATCH]))
        return found

    def _batch(self, paths: list[str]) -> dict[str, Signature]:
        """Query one batch of paths."""
        # Single-quoted PowerShell strings only need embedded quotes doubled.
        quoted = ",".join("'" + p.replace("'", "''") + "'" for p in paths)
        # Windows PowerShell started from PowerShell 7 inherits a PSModulePath that
        # can hide its own Microsoft.PowerShell.Security module; reset it, and make
        # any error terminating so a failure is never mistaken for "no files".
        script = (
            "$ErrorActionPreference = 'Stop'; "
            "$env:PSModulePath = [Environment]::GetEnvironmentVariable("
            "'PSModulePath', 'Machine'); "
            f"@({quoted}) | Where-Object {{ Test-Path -LiteralPath $_ }} | "
            "ForEach-Object { Get-AuthenticodeSignature -LiteralPath $_ } | "
            "ForEach-Object { [pscustomobject]@{ path = $_.Path; "
            "status = [string]$_.Status; signer = if ($_.SignerCertificate) "
            "{ $_.SignerCertificate.GetNameInfo('SimpleName', $false) } "
            "else { '' } } } "
            "| ConvertTo-Json -Compress"
        )
        result = self._runner.run([*POWERSHELL, script])
        if not result.ok:
            raise BackendError(f"Get-AuthenticodeSignature failed: {result.stderr}")
        text = result.stdout.strip()
        if not text:
            return {}
        try:
            data = json.loads(text)
        except json.JSONDecodeError as err:
            raise BackendError(f"Unexpected signature output: {text[:200]!r}") from err
        items = data if isinstance(data, list) else [data]
        by_lower = {p.lower(): p for p in paths}
        found: dict[str, Signature] = {}
        for item in items:
            if not isinstance(item, dict):
                continue
            path = by_lower.get(str(item.get("path", "")).lower())
            if path is not None:
                found[path] = Signature(
                    str(item.get("status") or "Unknown"), str(item.get("signer") or "")
                )
        return found


class MemorySignatures:
    """Fixed answers for tests and the sandbox."""

    def __init__(self, known: dict[str, Signature] | None = None) -> None:
        self.known = dict(known or {})

    def signatures(self, paths: Sequence[str]) -> dict[str, Signature]:
        """Known signatures for the given paths."""
        return {p: self.known[p] for p in paths if p in self.known}


class UnavailableSignatures:
    """Where signatures cannot be checked (no Windows or no PowerShell)."""

    def signatures(self, paths: Sequence[str]) -> dict[str, Signature]:
        """Raise: nothing can be checked.

        Raises:
            UnsupportedError: Always.
        """
        raise UnsupportedError(
            f"Signatures cannot be checked here ({len(paths)} files)"
        )
