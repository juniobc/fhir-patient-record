"""FHIR error model: exceptions that render as ``OperationOutcome``."""

from __future__ import annotations

from typing import Any


class FhirError(Exception):
    """An error with an HTTP status and an OperationOutcome representation."""

    def __init__(
        self,
        status: int,
        code: str,
        diagnostics: str,
        *,
        severity: str = "error",
        expression: list[str] | None = None,
        issues: list[dict[str, Any]] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(diagnostics)
        self.status = status
        self.code = code
        self.diagnostics = diagnostics
        self.severity = severity
        self.expression = expression
        self.extra_issues = issues or []
        self.headers = headers or {}

    def outcome(self) -> dict[str, Any]:
        issue: dict[str, Any] = {
            "severity": self.severity,
            "code": self.code,
            "diagnostics": self.diagnostics,
        }
        if self.expression:
            issue["expression"] = self.expression
        return {"resourceType": "OperationOutcome", "issue": [issue, *self.extra_issues]}


def not_found(rtype: str, rid: str) -> FhirError:
    return FhirError(404, "not-found", f"Resource {rtype}/{rid} is not known")


def gone(rtype: str, rid: str) -> FhirError:
    return FhirError(410, "deleted", f"Resource {rtype}/{rid} was deleted")


def invalid(diagnostics: str, expression: list[str] | None = None) -> FhirError:
    return FhirError(400, "invalid", diagnostics, expression=expression)


def unprocessable(
    diagnostics: str,
    expression: list[str] | None = None,
    issues: list[dict[str, Any]] | None = None,
) -> FhirError:
    return FhirError(422, "processing", diagnostics, expression=expression, issues=issues)


def forbidden(diagnostics: str) -> FhirError:
    return FhirError(403, "forbidden", diagnostics)


def unauthorized(diagnostics: str) -> FhirError:
    return FhirError(
        401,
        "login",
        diagnostics,
        headers={"WWW-Authenticate": 'Bearer realm="fhir"'},
    )


def operation_outcome(
    diagnostics: str, *, severity: str = "information", code: str = "informational"
) -> dict[str, Any]:
    return {
        "resourceType": "OperationOutcome",
        "issue": [{"severity": severity, "code": code, "diagnostics": diagnostics}],
    }
