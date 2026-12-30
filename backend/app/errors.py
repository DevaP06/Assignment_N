import json


class ApiError(Exception):
    """Every expected failure, rendered as {"error": {...}}."""

    def __init__(self, status: int, code: str, message: str, field: str | None = None, **extra):
        super().__init__(message)
        self.status, self.code = status, code
        self.body = {"code": code, "message": message}
        if field:
            self.body["field"] = field
        self.body.update(extra)


def strict_json(raw: str | bytes):
    """json.loads that also refuses duplicate keys and NaN. Raises ValueError only."""

    def pairs(items):
        out = dict(items)
        if len(out) != len(items):
            raise ValueError("duplicate object key")
        return out

    def constant(name):
        raise ValueError(f"{name} is not valid JSON")

    try:
        return json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)
    except RecursionError:
        raise ValueError("JSON is nested too deeply") from None
