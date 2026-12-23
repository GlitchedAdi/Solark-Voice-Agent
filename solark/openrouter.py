"""Talks to OpenRouter in the shapes the brain already uses for Gemini, so either can carry on a conversation.

A model whose name has a slash in it, such as openrouter/auto, is one of OpenRouter's.
"""
import base64
import json
import logging
import re
import uuid

import httpx2
from google.genai import errors, types

log = logging.getLogger("solark.openrouter")
URL = "https://openrouter.ai/api/v1"
AUTO = "openrouter/auto"
MAX_TOKENS = 8192       # OpenRouter sets aside credit for the longest possible reply, so an open end can be refused
# Gemini wants a signature on every function call. This is the one Google gives for calls that another model made.
FOREIGN = b"skip_thought_signature_validator"
FINISH = {"stop": "STOP", "tool_calls": "STOP", "length": "MAX_TOKENS", "content_filter": "SAFETY"}


class RouterError(errors.ClientError):
    """An error from OpenRouter, with the same code and message fields as one from Gemini."""

    def __init__(self, code, body):
        error = body.get("error") if isinstance(body, dict) else None
        error = error if isinstance(error, dict) else {"message": str(body)[:300]}
        super().__init__(code, {"error": {"code": code, "status": "OPENROUTER", "message": str(error.get("message") or ""),
                                          "metadata": error.get("metadata")}})


def is_router(model: str) -> bool:
    return "/" in model


def _raise(error: dict):
    code = error.get("code")
    raise RouterError(code if isinstance(code, int) and code >= 400 else 502, {"error": error})


class Router:
    def __init__(self, key: str, url: str = URL):
        self.key = key
        self.http = httpx2.Client(base_url=url, timeout=60, headers={"Authorization": f"Bearer {key}"},
                                  limits=httpx2.Limits(max_keepalive_connections=5, keepalive_expiry=220))
        self.thoughts: dict[str, list] = {}     # first call id of a turn: the reasoning that has to go back with it
        self.new_session()

    def new_session(self):
        """Within a session OpenRouter prefers to stay with one model, which keeps its cache."""
        self.session = uuid.uuid4().hex
        self.thoughts.clear()

    def check(self) -> dict:
        """What OpenRouter says about the key."""
        r = self.http.get("/key")
        if r.status_code != 200:
            raise RouterError(r.status_code, _json(r.text))
        return r.json().get("data", {})

    # --- asking ---
    def stream(self, model: str, contents, config, brain: dict):
        """Yield the reply piece by piece, as Gemini's own library does. Function calls come last, whole."""
        body = self._body(model, contents, config, brain)
        calls, thoughts, finish, usage, used = {}, [], None, {}, model
        with self.http.stream("POST", "/chat/completions", json=body) as r:
            if r.status_code != 200:
                raise RouterError(r.status_code, _json(r.read().decode("utf-8", "replace")))
            for line in r.iter_lines():
                if not line.startswith("data:") or (data := line[5:].strip()) == "[DONE]":
                    continue        # lines that start with a colon only keep the connection open
                chunk = json.loads(data)
                if chunk.get("error"):
                    _raise(chunk["error"])
                used, usage = chunk.get("model") or used, chunk.get("usage") or usage
                for choice in (chunk.get("choices") or [])[:1]:
                    if choice.get("error"):
                        _raise(choice["error"])
                    delta = choice.get("delta") or {}
                    for piece in delta.get("reasoning_details") or []:
                        _join(thoughts, piece)
                    for piece in delta.get("tool_calls") or []:
                        call = calls.setdefault(piece.get("index", 0), {"id": "", "name": "", "args": ""})
                        function = piece.get("function") or {}
                        call["id"] = piece.get("id") or call["id"]
                        call["name"] = function.get("name") or call["name"]
                        call["args"] += function.get("arguments") or ""
                    if delta.get("content"):
                        yield _reply([types.Part(text=delta["content"])])
                    finish = choice.get("finish_reason") or finish
        if finish is None or finish == "error":
            raise RouterError(502, {"error": {"message": "The reply broke off"}})
        reason, parts = FINISH.get(finish, "STOP"), []
        try:
            for call in calls.values():
                args = json.loads(call["args"] or "{}")
                if not isinstance(args, dict) or not call["name"]:
                    raise ValueError("not a function call")
                parts.append(types.Part(thought_signature=FOREIGN, function_call=types.FunctionCall(
                    id=call["id"] or f"call_{uuid.uuid4().hex[:12]}", name=call["name"], args=args)))
        except ValueError:
            parts, reason = [], reason if reason == "MAX_TOKENS" else "MALFORMED_FUNCTION_CALL"
        if parts and thoughts:
            self.thoughts[parts[0].function_call.id] = thoughts
        log.info("OpenRouter answered with %s; cost %s", used, usage.get("cost"))
        cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
        yield _reply(parts, reason, types.GenerateContentResponseUsageMetadata(
            prompt_token_count=usage.get("prompt_tokens"), cached_content_token_count=cached,
            candidates_token_count=usage.get("completion_tokens")))

    def generate(self, model: str, prompt: str, config, brain: dict) -> types.GenerateContentResponse:
        """A whole reply at once."""
        contents = [types.Content(role="user", parts=[types.Part(text=prompt)])]
        text, last = "", None
        for last in self.stream(model, contents, config, brain):
            text += "".join(p.text or "" for p in last.candidates[0].content.parts)
        if config.response_json_schema:     # some models wrap it as a code block
            text = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", text)
        reason = last.candidates[0].finish_reason.name
        return _reply([types.Part(text=text)], reason, last.usage_metadata)

    # --- translating ---
    def _body(self, model, contents, config, brain) -> dict:
        messages = [{"role": "system", "content": config.system_instruction}] if config.system_instruction else []
        body = {"model": model, "messages": messages + self._messages(contents), "stream": True,
                "usage": {"include": True}, "max_tokens": MAX_TOKENS, "session_id": self.session}
        if brain["openrouter_private"]:
            body["provider"] = {"data_collection": "deny"}      # only companies that don't keep or train on it
        if model == AUTO:       # it chooses how long to think as well
            body["plugins"] = [{"id": "auto-router", "cost_tier": brain["openrouter_spend"]}]
        else:
            body["reasoning"] = {"effort": brain["thinking"]}
        declared = [f for tool in config.tools or [] for f in tool.function_declarations or []]
        if declared:
            body["tools"] = [{"type": "function", "function": {
                "name": f.name, "description": f.description, "parameters": f.parameters_json_schema}} for f in declared]
        if config.response_json_schema:
            body["response_format"] = {"type": "json_schema", "json_schema": {
                "name": "answer", "strict": False, "schema": config.response_json_schema}}
        return body

    def _messages(self, contents) -> list[dict]:
        out, waiting, made = [], [], 0
        for content in contents:
            parts = content.parts or []
            text = "\n".join(p.text for p in parts if p.text and not p.thought) if content.role == "user" else \
                "".join(p.text for p in parts if p.text and not p.thought)
            calls = [p.function_call for p in parts if p.function_call]
            answers = [p.function_response for p in parts if p.function_response]
            if content.role == "model":
                waiting = []
                for call in calls:      # Gemini doesn't always number its calls
                    made += 1
                    waiting.append(call.id or f"call_{made}")
                if text or calls:
                    message = {"role": "assistant", "content": text or None}
                    if calls:
                        message["tool_calls"] = [{"id": i, "type": "function", "function": {
                            "name": c.name, "arguments": json.dumps(c.args or {}, ensure_ascii=False)}}
                            for i, c in zip(waiting, calls)]
                        if thoughts := self.thoughts.get(waiting[0]):
                            message["reasoning_details"] = thoughts
                    out.append(message)
                continue
            pictures = []
            for i, answer in zip(waiting, answers):
                out.append({"role": "tool", "tool_call_id": i,
                            "content": json.dumps(answer.response, ensure_ascii=False, default=str)})
                pictures += [p.inline_data for p in answer.parts or [] if p.inline_data]
            if pictures:        # a tool result can only hold text here
                out.append({"role": "user", "content": [
                    {"type": "text", "text": "[The image that the tool above returned]"},
                    *({"type": "image_url", "image_url": {
                        "url": f"data:{p.mime_type};base64,{base64.b64encode(p.data).decode()}"}} for p in pictures)]})
            if text:
                out.append({"role": "user", "content": text})
        return out


def _join(thoughts: list[dict], piece: dict):
    """Reasoning arrives in fragments, but has to go back whole."""
    last = thoughts[-1] if thoughts else {}
    if last.get("type") != piece.get("type") or last.get("index") != piece.get("index") or "index" not in piece:
        thoughts.append(dict(piece))
        return
    for key, value in piece.items():
        if key in ("text", "summary", "data") and isinstance(value, str):
            last[key] = (last.get(key) or "") + value
        elif value is not None:
            last[key] = value


def _json(text: str):
    try:
        return json.loads(text)
    except ValueError:
        return text


def _reply(parts, reason=None, usage=None) -> types.GenerateContentResponse:
    return types.GenerateContentResponse(usage_metadata=usage, candidates=[types.Candidate(
        content=types.Content(role="model", parts=parts), finish_reason=reason)])
