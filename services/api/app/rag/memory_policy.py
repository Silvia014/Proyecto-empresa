from dataclasses import dataclass
from enum import Enum
import re


class ReportFormat(str, Enum):
    SUMMARY = "summary"
    BULLETS = "bullets"
    TABLE = "table"


@dataclass(frozen=True)
class ValidatedMemory:
    category: str
    scope_key: str
    topic: str
    fact: str


def validate_report_preference(
    *,
    actor_id: str,
    report_format: str,
    recurring: bool,
) -> ValidatedMemory | None:
    """Accept a recurring report-format preference for this manager."""
    if not actor_id or recurring is not True:
        return None

    try:
        selected_format = ReportFormat(report_format)
    except ValueError:
        return None

    return ValidatedMemory(
        category="communication_preference",
        scope_key=f"manager:{actor_id}",
        topic="report_format",
        fact=selected_format.value,
    )
class Weekday(str, Enum):
    MONDAY = "monday"
    TUESDAY = "tuesday"
    WEDNESDAY = "wednesday"
    THURSDAY = "thursday"
    FRIDAY = "friday"
    SATURDAY = "saturday"
    SUNDAY = "sunday"


class ScheduleEvent(str, Enum):
    OPEN = "open"
    CLOSE = "close"


def validate_location_hours(
    *,
    location_id: str,
    authorized_location_ids: set[str],
    weekday: str,
    event: str,
    local_time: str,
    recurring: bool,
) -> ValidatedMemory | None:
    """Accept a recurring opening or closing time for an authorized restaurant."""
    if recurring is not True or location_id not in authorized_location_ids:
        return None

    if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", local_time):
        return None

    try:
        day = Weekday(weekday)
        schedule_event = ScheduleEvent(event)
    except ValueError:
        return None

    return ValidatedMemory(
        category="operational_correction",
        scope_key=f"location:{location_id}",
        topic=f"hours:{day.value}:{schedule_event.value}",
        fact=local_time,
    )
def validate_supplier_delivery(
    *,
    location_id: str,
    supplier_id: str,
    authorized_suppliers: dict[str, set[str]],
    weekdays: list[str],
    recurring: bool,
) -> ValidatedMemory | None:
    """Accept a recurring delivery schedule for a verified supplier and location."""
    if recurring is not True or not 1 <= len(weekdays) <= 7:
        return None

    if supplier_id not in authorized_suppliers.get(location_id, set()):
        return None

    try:
        requested_days = {Weekday(day) for day in weekdays}
    except ValueError:
        return None

    ordered_days = [day.value for day in Weekday if day in requested_days]
    return ValidatedMemory(
        category="operational_correction",
        scope_key=f"location:{location_id}",
        topic=f"delivery:{supplier_id}",
        fact=",".join(ordered_days),
    )
class EscalationCause(str, Enum):
    SCHEDULED_POWER_OUTAGE = "scheduled_power_outage"
    POS_CONNECTIVITY = "pos_connectivity"


def validate_resolved_escalation(
    *,
    location_id: str,
    authorized_location_ids: set[str],
    cause: str,
    verified_resolved: bool,
    recurring: bool,
) -> ValidatedMemory | None:
    """Accept a confirmed, reusable cause of a zero-sales alert."""
    if location_id not in authorized_location_ids:
        return None
    if verified_resolved is not True or recurring is not True:
        return None

    try:
        confirmed_cause = EscalationCause(cause)
    except ValueError:
        return None

    return ValidatedMemory(
        category="resolved_escalation",
        scope_key=f"location:{location_id}",
        topic="alert:zero_sales",
        fact=confirmed_cause.value,
    )


def validate_memory_edit(
    pending: dict[str, str],
    edited_text: str,
) -> str | None:
    """Validate a replacement for the original proposal's value."""
    value = edited_text.strip().casefold()
    category = pending["category"]
    topic = pending["topic"]

    if category == "communication_preference" and topic == "report_format":
        aliases = {
            "resumen": "summary",
            "viñetas": "bullets",
            "tabla": "table",
        }
        try:
            return ReportFormat(aliases.get(value, value)).value
        except ValueError:
            return None

    if category == "operational_correction" and topic.startswith("hours:"):
        return value if re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value) else None

    if category == "operational_correction" and topic.startswith("delivery:"):
        aliases = dict(zip(
            ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"),
            (day.value for day in Weekday),
        ))
        parts = [part.strip() for part in value.split(",")]
        if not 1 <= len(parts) <= 7:
            return None

        try:
            days = {Weekday(aliases.get(part, part)) for part in parts}
        except ValueError:
            return None

        return ",".join(day.value for day in Weekday if day in days)

    # A different escalation cause needs fresh incident verification.
    return None
