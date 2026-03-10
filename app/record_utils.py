from decimal import Decimal
from typing import Any, Mapping


def get_value(record: Any, key: str, default: Any = None) -> Any:
    if record is None:
        return default
    if isinstance(record, Mapping):
        value = record.get(key, default)
    else:
        value = getattr(record, key, default)
    if isinstance(value, Decimal):
        return int(value) if value % 1 == 0 else float(value)
    return value
