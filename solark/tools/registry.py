"""Tool definitions shared by the brain. Each tool says how risky a given call is."""
from dataclasses import dataclass, field
from typing import Callable

import jsonschema


class ToolError(Exception):
    """An expected failure whose message is useful to the model."""


class Cancelled(Exception):
    """The user pressed stop."""


@dataclass
class Tool:
    name: str
    description: str
    properties: dict
    run: Callable
    required: list = field(default_factory=list)
    changes_pc: bool = False
    # Returns a short spoken description of the action when it needs a yes, else None.
    risk: Callable[[dict], str | None] = lambda args: None
    # The result holds text written by other people, such as an email or a web page.
    untrusted: bool | Callable[[dict], bool] = False
    # Needs a yes once untrusted text has been read, because that text may be steering the model.
    guarded: Callable[[dict], str | None] = lambda args: None
    # Could carry private text off the PC. Needs a yes once mail or Slack has been read.
    outlet: Callable[[dict], str | None] = lambda args: None
    # Acts on the screen: runs in order, stops at the first failure, and a new screenshot follows.
    screen: bool = False

    def reads_outside(self, args: dict) -> bool:
        """Whether this call can bring in text that someone else wrote. A screenshot can show anything."""
        return self.screen or (self.untrusted(args) if callable(self.untrusted) else self.untrusted)

    def schema(self) -> dict:
        return {"type": "object", "properties": self.properties, "required": self.required}

    def definition(self):
        from google.genai import types
        return types.FunctionDeclaration(name=self.name, description=self.description,
                                         parameters_json_schema=self.schema())

    def validate(self, args: dict | None) -> dict:
        """Check the model's arguments and return them with whole floats turned into ints."""
        args = dict(args or {})
        for key, value in args.items():
            if self.properties.get(key, {}).get("type") == "integer" and isinstance(value, float) \
                    and value.is_integer():
                args[key] = int(value)
        try:
            jsonschema.validate(args, {**self.schema(), "additionalProperties": False})
        except jsonschema.ValidationError as e:
            raise ToolError(f"Invalid arguments: {e.message}") from e
        return args


def s(description, **extra):
    return {"type": "string", "description": description, **extra}


def i(description, **extra):
    return {"type": "integer", "description": description, **extra}


def b(description):
    return {"type": "boolean", "description": description}


def strings(description):
    return {"type": "array", "description": description, "items": {"type": "string"}}
