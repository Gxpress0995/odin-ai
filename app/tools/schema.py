"""Turn our Pydantic tool schemas into a JSON-schema subset every provider
accepts (Groq/OpenAI-style and Gemini). Pydantic still validates the real
arguments in run_tool, so nothing is lost by dropping keywords here."""

from typing import Any

_KEEP = {
    "type", "description", "properties", "required", "items", "enum",
    "minimum", "maximum", "minLength", "maxLength",
}


def to_llm_schema(node: Any) -> Any:
    if not isinstance(node, dict):
        return node

    # Optional[X] -> X  (pydantic emits anyOf: [X, {"type": "null"}])
    any_of = node.get("anyOf")
    if any_of:
        real = []
        for s in any_of:
            if s.get("type") != "null":
                real.append(s)

        if len(real) == 1:
            rest = {}
            for k, v in node.items():
                if k != "anyOf":
                    rest[k] = v
            return to_llm_schema({**real[0], **rest})

    out: dict[str, Any] = {}
    for key, value in node.items():
        if key not in _KEEP:
            continue  # title, default, format, pattern, additionalProperties ...
        if key == "properties":
            props = {}
            for name, p in value.items():
                props[name] = to_llm_schema(p)
            out[key] = props
        elif key == "items":
            out[key] = to_llm_schema(value)
        else:
            out[key] = value
    return out
