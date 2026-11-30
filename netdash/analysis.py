"""Evidence for one flag and a checked answer from a local Ollama model."""
from __future__ import annotations

import datetime
import http.client
import json

from . import store, survey
from .config import ROOT

PROMPT = ROOT / "prompts" / "decompose_flow.md"
PROMPT_VERSION = "1"  # Bump when the prompt or the answer contract changes.
TEXT_FIELDS = ("unknowns", "next_checks")
CITED_FIELDS = ("observations", "possible_explanations")
MAX_RESPONSE_BYTES = 2 * 1024 * 1024


class InvalidAnswer(Exception):
    pass


class OllamaUnavailable(Exception):
    pass


def _stamp(ms):
    return datetime.datetime.fromtimestamp(ms / 1000).astimezone().isoformat(timespec="seconds")


def _app_usage(db, mac, key, start):
    row = db.execute(
        "SELECT a.name, a.category, u.bytes_up, u.bytes_down FROM app_usage u "
        "JOIN apps a USING (app_key) WHERE u.mac = ? AND u.app_key = ? "
        "AND u.window_start_ms = ? AND u.window_end_ms = ?",
        (mac, key, start, start + survey.HOUR)).fetchone()
    if row is None:
        return None
    name, category, up, down = row
    return dict(application=name, category=category, bytes_up=up, bytes_down=down,
                window_start=_stamp(start), window_end=_stamp(start + survey.HOUR))


def _daily_usage(db, mac, start, end):
    rows = db.execute(
        "SELECT a.name, SUM(u.bytes_up), SUM(u.bytes_down) FROM app_usage u "
        "JOIN apps a USING (app_key) WHERE u.mac = ? AND u.window_start_ms >= ? "
        "AND u.window_end_ms <= ? GROUP BY u.app_key ORDER BY SUM(u.bytes_up) DESC, u.app_key",
        (mac, start, end)).fetchall()
    return dict(bytes_up=sum(row[1] for row in rows), bytes_down=sum(row[2] for row in rows),
                known_hours=len(survey._known_hours(db, start, end)),
                day_hours=(end - start) // survey.HOUR,
                top_upload_apps=[dict(application=name, bytes_up=up) for name, up, _ in rows[:5]])


def _blocked_flows(db, mac, policy, start, end):
    records, hits, first, last = db.execute(
        "SELECT COUNT(*), SUM(count), MIN(ts_ms), MAX(ts_ms) FROM flows "
        "WHERE device_mac = ? AND policy = ? AND action = 'blocked' AND ts_ms >= ? AND ts_ms < ?",
        (mac, policy, start, end)).fetchone()
    if not records:
        return None
    return dict(policy=policy, records=records, hits=hits, first_block=_stamp(first),
                last_block=_stamp(last))


def build_case(db, flag_seq: int):
    row = db.execute(
        "SELECT rule, mac, subject, day, title, detail, event_ms, stored_ms FROM flags WHERE rowid = ?",
        (flag_seq,)).fetchone()
    if row is None:
        return None
    rule, mac, subject, day, title, detail, event, stored = row
    flag = dict(rule=rule, title=title, detail=detail, event_time=_stamp(event),
                first_stored=_stamp(stored))
    if day:
        flag["local_day"] = day
    evidence = {"flag": flag}
    device = db.execute("SELECT name, vendor, kind, first_seen_ms FROM devices WHERE mac = ?",
                        (mac,)).fetchone()
    if device is not None:
        name, vendor, kind, first_seen = device
        evidence["device"] = dict(name=name or None, vendor=vendor or None, kind=kind or None,
                                  router_first_seen=_stamp(first_seen) if first_seen else None)
    if rule == "new_app":
        usage = _app_usage(db, mac, subject, event)
        if usage is not None:
            evidence["app_usage"] = usage
    if rule in ("upload_spike", "owner_block"):
        local_day = datetime.date.fromisoformat(day)
        start = survey._midnight_ms(local_day)
        end = survey._midnight_ms(local_day + datetime.timedelta(days=1))
        if rule == "upload_spike":
            evidence["app_usage"] = _daily_usage(db, mac, start, end)
        else:
            blocks = _blocked_flows(db, mac, subject, start, end)
            if blocks is not None:
                evidence["blocked_flows"] = blocks
    return evidence


def _answer_schema(evidence):
    string = {"type": "string", "minLength": 1}

    def obj(properties):
        return dict(type="object", properties=properties, required=list(properties),
                    additionalProperties=False)

    claim = obj({"text": string, "evidence": {"type": "array", "minItems": 1,
                "items": {"type": "string", "enum": list(evidence)}}})
    return obj({"summary": string,
                "observations": {"type": "array", "minItems": 1, "items": claim},
                "possible_explanations": {"type": "array", "items": claim},
                **{key: {"type": "array", "items": string} for key in TEXT_FIELDS}})


def _validate(content, evidence):
    def is_text(value):
        return isinstance(value, str) and bool(value.strip())

    try:
        answer = json.loads(content)
    except (ValueError, TypeError, RecursionError):
        raise InvalidAnswer from None
    if not isinstance(answer, dict) or answer.keys() != {"summary", *TEXT_FIELDS, *CITED_FIELDS}:
        raise InvalidAnswer
    if not is_text(answer["summary"]) or not answer["observations"]:
        raise InvalidAnswer
    for key in TEXT_FIELDS:
        if not isinstance(answer[key], list) or not all(map(is_text, answer[key])):
            raise InvalidAnswer
    for key in CITED_FIELDS:
        if not isinstance(answer[key], list):
            raise InvalidAnswer
        for claim in answer[key]:
            if (not isinstance(claim, dict) or claim.keys() != {"text", "evidence"}
                    or not is_text(claim["text"]) or not isinstance(claim["evidence"], list)
                    or not claim["evidence"] or not all(is_text(ref) and ref in evidence
                                                        for ref in claim["evidence"])):
                raise InvalidAnswer
    return answer


class Ollama:
    def __init__(self, model: str):
        self.model = model

    def _request(self, path, payload, timeout=10):
        # Connect directly. The system proxy and HTTP redirects cannot see the case.
        connection = http.client.HTTPConnection("127.0.0.1", 11434, timeout=timeout)
        try:
            connection.request("POST", path, json.dumps(payload).encode(),
                               {"Content-Type": "application/json"})
            reply = connection.getresponse()
            if reply.status != 200:
                raise OllamaUnavailable("Ollama could not run the configured model. Check that it is installed locally.")
            data = reply.read(MAX_RESPONSE_BYTES + 1)
            if len(data) > MAX_RESPONSE_BYTES:
                raise OllamaUnavailable("Ollama returned a response that was too large.")
            return json.loads(data)
        except (OSError, http.client.HTTPException, ValueError, RecursionError):
            raise OllamaUnavailable("Ollama did not return a usable response. Check that it is running locally.") from None
        finally:
            connection.close()

    def check_local(self):
        # Ollama can route these selectors to its cloud even through loopback.
        if self.model.lower().endswith((":cloud", "-cloud")):
            raise OllamaUnavailable("Choose an installed local Ollama model for flag analysis.")
        info = self._request("/api/show", {"model": self.model})
        if (not isinstance(info, dict) or info.get("remote_host") or info.get("remote_model")
                or not info.get("model_info")):
            raise OllamaUnavailable("Choose an installed local Ollama model for flag analysis.")

    def chat(self, messages, schema):
        # Thinking off: a thinking model (Gemma 4) otherwise reasons past
        # the timeout without writing the answer. Others accept it too.
        reply = self._request("/api/chat", dict(model=self.model, messages=messages, format=schema,
                                               stream=False, think=False,
                                               options={"temperature": 0}), timeout=120)
        if not isinstance(reply, dict) or not isinstance(reply.get("message"), dict):
            return None
        return reply["message"].get("content")


def analyze(db, flag_seq: int, client: Ollama):
    evidence = build_case(db, flag_seq)
    if evidence is None:
        return None
    case = json.dumps(evidence, sort_keys=True)
    key = (flag_seq, client.model, PROMPT_VERSION)
    saved = store.saved_analysis(db, key, case)
    if saved is None:
        client.check_local()
        system = PROMPT.read_text(encoding="utf-8")
        messages = [{"role": "system", "content": system}, {"role": "user", "content": case}]
        schema = _answer_schema(evidence)
        try:
            answer = _validate(client.chat(messages, schema), evidence)
        except InvalidAnswer:
            retry_system = system + "\nReturn valid JSON in the requested schema. Cite only keys in the case."
            retry = [{"role": "system", "content": retry_system}, messages[1]]
            answer = _validate(client.chat(retry, schema), evidence)
        with db:
            store.save_analysis(db, key, case, json.dumps(answer))
    else:
        answer = json.loads(saved)
    return dict(model=client.model, prompt_version=PROMPT_VERSION, evidence=evidence, answer=answer)
