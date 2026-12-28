"""Compare executed scenario inputs without changing saved tool results."""

import json


def condition_value(value):
    # 4 and 12 / 3 are the same setting. Never round a distinct fractional
    # observation, or treat True and the text "1" as the number 1.
    if type(value) is float and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {key: condition_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [condition_value(item) for item in value]
    return value


def condition_key(conditions):
    return json.dumps(condition_value(conditions), sort_keys=True, ensure_ascii=False)
