"""Read security fields from JSON log lines.

The text parser (``AppController._parse_raw_log``) looks for ``key=value``
pairs, so JSON logs came out empty and every line was treated as benign.
``json_event_fields`` maps common JSON field names, including nested ones
such as ``{"source": {"ip": ...}}``, to the parser's fields.

Only events the detectors can judge get an ``event_type``: logins with a
known outcome, large transfers to external addresses, and events labelled
as floods. Everything else stays unlabelled and raises no alert here.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Optional

from soc_copilot.security.network import is_external_ip

# The text model learned that even a tiny external transfer is suspicious;
# its training data labels transfers from 100 MB up as suspicious.
MIN_TRANSFER_MB = 100

# Event type for traffic floods, handled by a rule (not the text model)
FLOOD_EVENT = "NetworkFlood"

_FIELDS = {
    "timestamp": ("timestamp", "time", "datetime", "event_time", "ts", "date"),
    "src_ip": ("src_ip", "source_ip", "srcip", "src", "source_address",
               "client_ip", "remote_ip", "ip", "ip_address"),
    "dst_ip": ("dst_ip", "dest_ip", "destination_ip", "dstip", "dst",
               "destination_address", "server_ip"),
    "user": ("username", "user", "user_name", "account", "account_name"),
    "host": ("host", "hostname", "host_name", "computer"),
    "file": ("file", "filename", "file_name", "file_path"),
}
_EVENT_KEYS = ("event_type", "event", "action", "event_action", "event_name",
               "activity", "attack_type", "type")
_OUTCOME_KEYS = ("status", "outcome", "event_outcome", "result", "success")
_ATTEMPT_KEYS = ("attempts", "attempt_count", "login_attempts", "failed_attempts")
_BYTES_OUT_KEYS = ("bytes_sent", "bytes_out", "sent_bytes", "source_bytes")
_MB_OUT_KEYS = ("size_mb", "data_size_mb")
_RATE_KEYS = ("packets_per_second", "pps", "packet_rate")

_LOGIN_WORDS = {"login", "logon", "signin", "auth", "authentication"}
_FLOOD_WORDS = {"flood", "flooding", "ddos", "dos"}
_FAILED_WORDS = {"failed", "failure", "fail", "denied", "invalid", "rejected",
                 "unsuccessful", "unauthorized", "false"}
_SUCCESS_WORDS = {"success", "succeeded", "successful", "ok", "accepted",
                  "allowed", "granted", "true"}
_BLOCKED_WORDS = {"blocked", "dropped", "denied", "mitigated"}


def _flatten(obj: dict, prefix: str = "", depth: int = 0) -> dict:
    """Nested objects as ``outer_inner`` keys, lower-case, first one wins."""
    flat: dict = {}
    for key, value in obj.items():
        name = re.sub(r"[^a-z0-9]+", "_", str(key).lower()).strip("_")
        name = f"{prefix}_{name}" if prefix else name
        if isinstance(value, dict):
            if depth < 3:
                for k, v in _flatten(value, name, depth + 1).items():
                    flat.setdefault(k, v)
        else:
            flat.setdefault(name, value)
    return flat


def _first(flat: dict, keys: tuple) -> Any:
    for key in keys:
        value = flat.get(key)
        if value is not None and value != "" and not isinstance(value, list):
            return value
    return None


def _number(value: Any) -> float:
    if isinstance(value, bool) or value is None:
        return 0.0
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if 0 <= number < 1e18 else 0.0  # also drops NaN


def _words(value: Any) -> set:
    """Lower-case words of a label: ``LoginFailed`` / ``login_failed``."""
    text = str(value)
    split = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    return set(re.findall(r"[a-z]+", text.lower())) | set(
        re.findall(r"[a-z]+", split.lower())
    )


def _timestamp(value: Any) -> str:
    """Text timestamps as they are; epoch seconds or milliseconds as ISO."""
    if isinstance(value, str) and not re.fullmatch(r"\d+(\.\d+)?", value):
        return value
    seconds = _number(value)
    if seconds > 1e11:
        seconds /= 1000
    try:
        return datetime.fromtimestamp(seconds).isoformat() if seconds else ""
    except (OverflowError, OSError, ValueError):
        return ""


def json_event_fields(line: str) -> Optional[dict]:
    """Parser fields found in a JSON object line, or None for other lines."""
    if not line.lstrip().startswith("{"):
        return None
    try:
        record = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(record, dict):
        return None

    flat = _flatten(record)
    fields: dict = {}
    for name, keys in _FIELDS.items():
        value = _first(flat, keys)
        if value is not None:
            fields[name] = _timestamp(value) if name == "timestamp" else str(value)

    # Malware markers count only in the file name: ".exe" or a "payload" key
    # elsewhere in a JSON record says nothing about an executed file.
    fields["file_text"] = fields.get("file", "")

    event_words: set = set()
    for key in _EVENT_KEYS:
        if key in flat:
            event_words |= _words(flat[key])
    outcome_words: set = set()
    for key in _OUTCOME_KEYS:
        if key in flat:
            outcome_words |= _words(flat[key])

    if event_words & _FLOOD_WORDS:
        fields["event_type"] = FLOOD_EVENT
        fields["packets_per_second"] = int(_number(_first(flat, _RATE_KEYS)))
        fields["blocked"] = bool(outcome_words & _BLOCKED_WORDS)
        return fields

    if event_words & _LOGIN_WORDS:
        attempts = int(_number(_first(flat, _ATTEMPT_KEYS)))
        if (event_words | outcome_words) & _FAILED_WORDS:
            fields["event_type"] = "LoginAttempt"
            fields["login_failed"] = True
            fields["login_attempts"] = max(attempts, 1)
        elif (event_words | outcome_words) & _SUCCESS_WORDS:
            fields["event_type"] = "UserLogin"
        return fields

    size_mb = _number(_first(flat, _MB_OUT_KEYS)) or (
        _number(_first(flat, _BYTES_OUT_KEYS)) / (1024 * 1024)
    )
    if size_mb >= MIN_TRANSFER_MB and is_external_ip(fields.get("dst_ip")):
        fields["event_type"] = "DataTransfer"
        fields["data_size_mb"] = int(size_mb)
    return fields
