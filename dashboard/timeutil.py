"""Time helpers. The Windows Python install has no IANA time-zone database unless `tzdata` is installed, so a few common zones
fall back to a fixed offset (no daylight saving). A Linux host has the real database."""

from datetime import datetime, timedelta, timezone

FALLBACK_HOURS = {
    "UTC": 0, "Asia/Dhaka": 6, "Asia/Kolkata": 5.5, "Asia/Karachi": 5, "Asia/Dubai": 4, "Asia/Singapore": 8, "Asia/Tokyo": 9,
    "Asia/Bangkok": 7, "Asia/Manila": 8, "Africa/Cairo": 2, "Africa/Lagos": 1, "Africa/Johannesburg": 2, "Europe/London": 0,
    "Europe/Paris": 1, "Europe/Berlin": 1, "Europe/Madrid": 1, "Europe/Rome": 1, "Europe/Istanbul": 3, "America/New_York": -5,
    "America/Chicago": -6, "America/Denver": -7, "America/Los_Angeles": -8, "America/Sao_Paulo": -3, "Australia/Sydney": 10,
}


def tzinfo_for(name):
    name = (name or "").strip() or "UTC"
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:
        hours = FALLBACK_HOURS.get(name)
        if hours is None:
            return timezone.utc
        return timezone(timedelta(hours=hours), name)


def now_utc():
    return datetime.now(timezone.utc)


def iso(dt):
    """2026-11-02T06:24:11.704Z, the shape the sheet and the runner already use."""
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_iso(text):
    s = str(text or "").strip()
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return None


def normalize_hhmm(v):
    """'9:5', '09:00', '09:00:00' -> 'HH:MM' (or None)."""
    import re
    m = re.match(r"^(\d{1,2}):(\d{2})", str(v or "").strip())
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    if h > 23 or mi > 59:
        return None
    return f"{h:02d}:{m.group(2)}"


def minutes_of(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def valid_tz(name):
    """True for a name the host knows (IANA database) or one of the fixed-offset fallbacks."""
    name = (name or "").strip()
    if not name:
        return True
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo(name)
        return True
    except Exception:
        return name in FALLBACK_HOURS
