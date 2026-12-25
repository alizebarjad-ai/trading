"""Domain error types shared by all services."""

from __future__ import annotations


class AatError(Exception):
    """Base error for the platform."""


class ContractViolation(AatError):
    """Raised when a message breaks the contract in an unrecoverable way."""


class SecretNotFound(AatError):
    """Raised when a secret reference cannot be resolved."""


class SecretAccessDenied(AatError):
    """Raised when a service asks for a secret outside its allowed scope."""


class AuditChainBroken(AatError):
    """Raised when the audit hash chain fails verification."""
