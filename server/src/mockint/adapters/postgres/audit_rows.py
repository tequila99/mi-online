from datetime import datetime
from typing import Any

from mockint.adapters.postgres.tables import AdminAuditRow
from mockint.ports.admin_audit import AdminAuditEntry


def audit_row(
    entry: AdminAuditEntry,
    *,
    at: datetime,
    target_type: str,
    target_id: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
) -> AdminAuditRow:
    """Audit row for a change; it must be added in the same transaction as the change itself."""
    return AdminAuditRow(
        **(
            entry.model_dump()
            | {
                "at": at,
                "target_type": target_type,
                "target_id": target_id,
                "before": before,
                "after": after,
            }
        )
    )
