"""A single measured route. Only private scratch holds reply bodies and checkpoint state."""

import json
import os
import threading
import time
from uuid import uuid4

import httpx

from .cases import BASE, digest
from research.go.longmem import MODEL

ENDPOINT = "https://opencode.ai/inference/go/"
CLIENT = httpx.Client(timeout=180, follow_redirects=False)
GATE = threading.BoundedSemaphore(4)
RUN = BASE / os.environ.get("SIX_RUN", "main")
T0 = time.monotonic
CEILINGS = {"rolling": 90, "weekly": 85, "monthly": 85}


class Pace:
    """Do not bunch up calls on the common subscription. Count waiting separately."""

    def __init__(self, gap=2.1):
        self.gap = gap
        self.lock = threading.Lock()
        self.next = 0.0

    def wait(self):
        with self.lock:
            pause = self.next - T0()
            if pause > 0:
                time.sleep(pause)
            self.next = T0() + self.gap

    def defer(self, seconds):
        with self.lock:
            self.next = max(self.next, T0() + seconds)


PACE = Pace()


def packet(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_name(path.name + ".writing")
    pending.write_text(packet(data) + "\n")
    pending.replace(path)


def load(path):
    return json.loads(path.read_bytes())


def ms(start):
    return round((T0() - start) * 1000, 3)


def headers(session):
    return {
        "Authorization": "Bearer " + os.environ["OPENCODE_API_KEY"],
        "User-Agent": "wiki-notes-comparison/1.0",
        "x-opencode-session": session,
    }


def allowance():
    req = CLIENT.get(ENDPOINT + "v1/usage", headers=headers(str(uuid4())))
    req.raise_for_status()
    values = req.json()["usage"]
    if any(values[k]["status"] != "ok" or values[k]["percent"] >= limit for k, limit in CEILINGS.items()):
        raise RuntimeError("Stopped at Go allowance guard")
    return {k: values[k]["percent"] for k in CEILINGS}


def receipt(data):
    usage, choice = data["usage"], data["choices"][0]
    go = usage["opencode"]
    result = dict(
        model=data["model"],
        id=digest(data["id"]),
        billing=go["billing_source"],
        input=usage["prompt_tokens"],
        output=usage["completion_tokens"],
        cached=usage.get("prompt_tokens_details", {}).get("cached_tokens", 0),
        reasoning=usage.get("completion_tokens_details", {}).get("reasoning_tokens", 0),
        list_cost=go["list_cost"],
        allowance=go["allowance"],
        cost=usage["cost"],
        finish=choice["finish_reason"],
    )
    if result["billing"] != "go" or result["model"] != MODEL or result["cost"] != 0:
        raise RuntimeError("Unexpected Go route, model or billing")
    if usage["total_tokens"] != result["input"] + result["output"]:
        raise RuntimeError("Inconsistent usage")
    return result


class Meter:
    def __init__(self, key):
        self.key = key
        self.receipts = []
        self.session = str(uuid4())

    def call(self, messages, limit=1200):
        payload = dict(
            model=MODEL,
            messages=messages,
            max_tokens=limit,
            reasoning_effort="low",
            temperature=0,
            response_format={"type": "json_object"},
        )
        key = self.key + f"-{len(self.receipts):03d}"
        checkpoint = RUN / "private" / (key + ".json")
        fingerprint = digest(packet(payload))
        if checkpoint.exists():
            data = load(checkpoint)
            if data["receipt"]["request"] != fingerprint:
                raise RuntimeError("Prompt changed since checkpoint " + key)
        else:
            data = self.send(key, payload, fingerprint, checkpoint)
        self.receipts.append(data["receipt"])
        return data["content"] if data["receipt"]["finish"] == "stop" else ""

    def send(self, key, payload, fingerprint, checkpoint):
        entered = T0()
        with GATE:
            if not (RUN / "enabled").is_file():
                raise RuntimeError("Live run is not enabled")
            attempts = [load(p) for p in sorted((RUN / "failures").glob(key + "-*.json"))]
            offset = len(attempts)
            for attempt in range(7):
                PACE.wait()
                if not attempt:
                    start = T0()
                    queued = ms(entered)
                stage = "allowance"
                try:
                    budget = allowance()
                    stage = "response"
                    sent = T0()
                    response = CLIENT.post(
                        ENDPOINT + "openai/v1/chat/completions", headers=headers(self.session), json=payload
                    )
                    response.raise_for_status()
                    output = response.json()
                    rec = receipt(output)
                    rec.update(
                        request=fingerprint,
                        ms=ms(start),
                        api_ms=ms(sent),
                        queued_ms=queued,
                        checks=budget,
                        key=key,
                        retries=attempts,
                    )
                    result = dict(receipt=rec, content=output["choices"][0]["message"].get("content") or "")
                    save(checkpoint, result)
                    return result
                except (httpx.HTTPError, json.JSONDecodeError) as exc:
                    code = getattr(getattr(exc, "response", None), "status_code", 0)
                    attempts.append(dict(stage=stage, code=code, at_ms=ms(start), error=type(exc).__name__))
                    save(RUN / "failures" / f"{key}-{offset + attempt}.json", attempts[-1])
                    if (code and code < 500 and code not in (408, 429)) or attempt == 6:
                        raise
                    retry = getattr(getattr(exc, "response", None), "headers", {}).get("Retry-After", "")
                    pause = float(retry) if retry.isdigit() else 0
                    if code == 429:
                        PACE.defer(max(pause, 8 * (attempt + 1)))
                    else:
                        time.sleep(max(pause, 2**attempt))
        raise RuntimeError("No response")


def pair(system, user):
    return [dict(role="system", content=system), dict(role="user", content=user)]


def obj(text):
    try:
        value = json.loads(text)
        return value if isinstance(value, dict) else {}
    except (json.JSONDecodeError, TypeError):
        return {}
