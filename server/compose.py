"""Compose box and conversation assist via Databricks Foundation Model APIs.

The Azure realtime translation sessions are audio-in only, so the typed
compose box ("I want to ask this in English") and the assist buttons
("how should I answer?", "what should I ask?") go through the Databricks
workspace's pay-per-token chat endpoints instead. On Databricks Apps the
service principal credentials are ambient; locally the SDK authenticates
with the profile named in COMPOSE_PROFILE (or default env auth).

Both can take the recent subtitles (source-language lines only) and an
optional meeting brief. The subtitles carry no speaker identity, so each line
is labelled by its language: in a ja/en meeting the English lines are mostly
the other side and the Japanese lines mostly the user.
"""

import json
import re
from collections.abc import Iterator
from functools import lru_cache
from typing import Literal

import requests
from databricks.sdk import WorkspaceClient

# Newest lines win when the transcript is longer than this.
MAX_TRANSCRIPT_CHARS = 4000

COMPOSE_SYSTEM_PROMPT = (
    "You are helping a Japanese speaker take part in an English business "
    "meeting. Translate the user's Japanese message into natural, concise "
    "spoken English they can say aloud in the meeting. If the message is "
    "already in English, polish it instead. Return only the English text, "
    "nothing else."
)

COMPOSE_CONTEXT_NOTE = (
    "The recent conversation and meeting brief are given only so you can pick "
    "the right terms and fit the message to the flow. Translate what the user "
    "wrote; do not add new content or answer for them."
)

ASSIST_SYSTEM_PROMPT = (
    "You are coaching a Japanese speaker during a live English business "
    "meeting. You see the recent live subtitles, where each line is labelled "
    "by language: [EN] lines are mostly the other participants and [JA] lines "
    "mostly the user (the user's own voice is often missing). Subtitles come "
    "from speech recognition and may contain errors.\n\n"
    "Output format, strictly: 2 or 3 suggestions. Each suggestion is one line "
    "of natural, concise spoken English the user can say as is, followed by "
    "one line with its Japanese meaning in full-width parentheses （…）. "
    "Separate suggestions with a blank line. No numbering, headings, "
    "markdown or extra commentary."
)

ASSIST_TASKS = {
    "answer": (
        "Find the most recent question or request addressed to the user's side "
        "and suggest good ways to answer it, grounded in what has been said and "
        "in the meeting brief. Do not invent facts or numbers; where a fact is "
        "needed and unknown, use a placeholder like [number] or offer to follow "
        "up. If there is no open question, suggest what the user could say next "
        "to move the conversation forward."
    ),
    "ask": (
        "Suggest questions the user could ask next: ones that clarify what was "
        "just said, uncover the other side's needs, or move the discussion "
        "toward the meeting's goal. Avoid questions already answered above."
    ),
}

AssistMode = Literal["answer", "ask"]

_JAPANESE = re.compile(r"[぀-ヿ㐀-䶿一-鿿]")


def label_language(text: str) -> str:
    """Kana or kanji anywhere marks a line Japanese, the same rule as the client's routing."""
    return "JA" if _JAPANESE.search(text) else "EN"


def format_transcript(lines: list[dict], max_chars: int = MAX_TRANSCRIPT_CHARS) -> str:
    """Render lines as "[HH:MM:SS] [EN] text", keeping the newest within max_chars."""
    rendered: list[str] = []
    total = 0
    for line in reversed(lines):
        text = " ".join(str(line.get("text", "")).split())
        if not text:
            continue
        time = str(line.get("time", "")).strip()
        prefix = f"[{time}] " if time else ""
        entry = f"{prefix}[{label_language(text)}] {text}"
        if rendered and total + len(entry) + 1 > max_chars:
            break
        rendered.append(entry[:max_chars])
        total += len(entry) + 1
    return "\n".join(reversed(rendered))


def _context_block(transcript: list[dict], brief: str) -> str:
    parts = []
    if brief.strip():
        parts.append(f"Meeting brief (written by the user):\n{brief.strip()}")
    rendered = format_transcript(transcript)
    if rendered:
        parts.append(f"Recent subtitles (oldest first):\n{rendered}")
    return "\n\n".join(parts)


def build_compose_messages(
    text: str, transcript: list[dict] | None = None, brief: str = ""
) -> list[dict]:
    context = _context_block(transcript or [], brief)
    if not context:
        return [
            {"role": "system", "content": COMPOSE_SYSTEM_PROMPT},
            {"role": "user", "content": text},
        ]
    return [
        {"role": "system", "content": f"{COMPOSE_SYSTEM_PROMPT}\n\n{COMPOSE_CONTEXT_NOTE}"},
        {"role": "user", "content": f"{context}\n\nMessage to translate:\n{text}"},
    ]


def build_assist_messages(
    mode: AssistMode, transcript: list[dict], brief: str = ""
) -> list[dict]:
    context = _context_block(transcript, brief) or "(No subtitles yet and no brief.)"
    return [
        {"role": "system", "content": ASSIST_SYSTEM_PROMPT},
        {"role": "user", "content": f"{context}\n\nTask: {ASSIST_TASKS[mode]}"},
    ]


@lru_cache
def _workspace_client(profile: str) -> WorkspaceClient:
    return WorkspaceClient(profile=profile) if profile else WorkspaceClient()


def stream_chat(
    messages: list[dict], endpoint: str, profile: str = "", temperature: float | None = None
) -> Iterator[str]:
    """Open a streaming chat completion; yields text chunks as the model emits them.

    temperature is sent only when given: newer models (Claude Sonnet 5.5) reject it.

    Connect/HTTP errors raise before the iterator is returned, so the caller
    can still answer with a proper error status.
    """
    config = _workspace_client(profile).config
    response = requests.post(
        f"{config.host}/serving-endpoints/{endpoint}/invocations",
        headers=config.authenticate(),
        json={
            "messages": messages,
            "stream": True,
            **({} if temperature is None else {"temperature": temperature}),
        },
        stream=True,
        timeout=(10, 120),
    )
    if response.status_code != 200:
        detail = response.text[:300]
        response.close()
        raise RuntimeError(f"serving endpoint HTTP {response.status_code}: {detail}")
    return _iter_sse_content(response)


def stream_compose_text(
    text: str,
    endpoint: str,
    profile: str = "",
    transcript: list[dict] | None = None,
    brief: str = "",
) -> Iterator[str]:
    return stream_chat(
        build_compose_messages(text, transcript, brief), endpoint, profile, temperature=0.2
    )


def stream_assist_text(
    mode: AssistMode, transcript: list[dict], brief: str, endpoint: str, profile: str = ""
) -> Iterator[str]:
    return stream_chat(build_assist_messages(mode, transcript, brief), endpoint, profile)


def _iter_sse_content(response: requests.Response) -> Iterator[str]:
    try:
        for line in response.iter_lines():
            if not line or not line.startswith(b"data: "):
                continue
            payload = line[len(b"data: ") :]
            if payload == b"[DONE]":
                break
            chunk = json.loads(payload)
            choices = chunk.get("choices") or []
            delta = choices[0].get("delta", {}).get("content") if choices else None
            if delta:
                yield delta
    finally:
        response.close()
