"""Answer and question suggestions via Databricks Foundation Model APIs.

The Azure realtime translation sessions are audio-in only, so the assist
buttons ("how should I answer this?", "what should I ask?") go through the
Databricks workspace's pay-per-token chat endpoints instead. On Databricks
Apps the service principal credentials are ambient; locally the SDK
authenticates with the profile named in ASSIST_PROFILE (or default env auth).

A request carries:
- focus: subtitle paragraphs the user clicked ("this is the point"), either
  source text or its machine translation
- draft: optional Japanese note of what the user wants to say or ask
- transcript: source-language subtitles of the whole conversation so far
- brief: optional meeting brief kept in the browser

The subtitles carry no speaker identity, so each transcript line is labelled
by its language: in a ja/en meeting the English lines are mostly the other
side and the Japanese lines mostly the user.
"""

import json
import re
from collections.abc import Iterator
from functools import lru_cache
from typing import Literal

import requests
from databricks.sdk import WorkspaceClient

# The whole conversation is sent; newest lines win past this (about 3-4 hours of talk).
MAX_TRANSCRIPT_CHARS = 200000

SYSTEM_PROMPT = (
    "You are coaching a Japanese speaker during a live English business "
    "meeting. You see the live subtitles of the meeting so far, where each line is labelled "
    "by language: [EN] lines are mostly the other participants and [JA] lines "
    "mostly the user (the user's own voice is often missing). Subtitles come "
    "from speech recognition and may contain errors. The user may point at "
    "specific subtitle paragraphs (the focus), and may add a Japanese note of "
    "what they want to say or ask.\n\n"
    "Never invent facts, numbers, dates or commitments that are not in the "
    "user's note, the brief or the subtitles; where one is needed, use a "
    "placeholder like [number] or offer to follow up.\n\n"
    "Output format, strictly: 2 or 3 suggestions. Each suggestion is one line "
    "of natural, concise spoken English the user can say as is, and directly "
    "on the next line (no blank line in between) its Japanese meaning in "
    "full-width parentheses （…）. Put one blank line between suggestions, "
    "and nowhere else. No numbering, headings, "
    "markdown or extra commentary."
)

# (no note, with note) instructions per mode.
TASKS = {
    "answer": (
        "Suggest good ways for the user to answer the question or request in "
        "the focus (if there is no focus, the most recent one addressed to the "
        "user's side), grounded in the conversation and the brief.",
        "Turn the user's note into an answer to the question or request in the "
        "focus (if there is no focus, the most recent one addressed to the "
        "user's side). Keep the meaning of the note; the first suggestion is "
        "the most faithful, the others vary the phrasing or add a natural "
        "lead-in that fits the flow.",
    ),
    "ask": (
        "Suggest questions the user could ask next about the focus (if there "
        "is no focus, about the flow of the conversation): ones that clarify "
        "what was said, uncover the other side's needs, or move toward the "
        "meeting's goal. Avoid questions already answered in the subtitles.",
        "Turn the user's note into a question to ask the other side, referring "
        "to the focus so they know what it is about (if there is no focus, fit "
        "it to the flow). Keep the meaning of the note; the first suggestion "
        "is the most faithful, the others vary the phrasing or the level of "
        "politeness.",
    ),
}

AssistMode = Literal["answer", "ask"]

_JAPANESE = re.compile(r"[぀-ヿ㐀-䶿一-鿿]")


def label_language(text: str) -> str:
    """Kana or kanji anywhere marks a line Japanese, the same rule as the client's routing."""
    return "JA" if _JAPANESE.search(text) else "EN"


def _clean(text: object) -> str:
    return " ".join(str(text).split())


def format_transcript(lines: list[dict], max_chars: int = MAX_TRANSCRIPT_CHARS) -> str:
    """Render lines as "[HH:MM:SS] [EN] text", keeping the newest within max_chars."""
    rendered: list[str] = []
    total = 0
    for line in reversed(lines):
        text = _clean(line.get("text", ""))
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


def format_focus(focus: list[dict]) -> str:
    """Render clicked paragraphs; translations are marked so the model reads them as such."""
    rendered = []
    for line in focus:
        text = _clean(line.get("text", ""))
        if not text:
            continue
        time = str(line.get("time", "")).strip()
        prefix = f"[{time}] " if time else ""
        kind = " (machine translation of what was said)" if line.get("kind") == "translated" else ""
        rendered.append(f"{prefix}{text}{kind}")
    return "\n".join(rendered)


def build_messages(
    mode: AssistMode,
    transcript: list[dict],
    brief: str = "",
    focus: list[dict] | None = None,
    draft: str = "",
) -> list[dict]:
    parts = []
    if brief.strip():
        parts.append(f"Meeting brief (written by the user):\n{brief.strip()}")
    rendered = format_transcript(transcript)
    if rendered:
        parts.append(f"Subtitles of the conversation so far (oldest first):\n{rendered}")
    focus_text = format_focus(focus or [])
    if focus_text:
        parts.append(f"Focus (paragraphs the user pointed at):\n{focus_text}")
    note = draft.strip()
    if note:
        parts.append(f"User's note (Japanese):\n{note}")
    task = TASKS[mode][1 if note else 0]
    context = "\n\n".join(parts) or "(No subtitles yet and no brief.)"
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"{context}\n\nTask: {task}"},
    ]


@lru_cache
def _workspace_client(profile: str) -> WorkspaceClient:
    return WorkspaceClient(profile=profile) if profile else WorkspaceClient()


def stream_chat(messages: list[dict], endpoint: str, profile: str = "") -> Iterator[str]:
    """Open a streaming chat completion; yields text chunks as the model emits them.

    No temperature is sent: newer models (Claude Sonnet 5.5) reject it.
    Connect/HTTP errors raise before the iterator is returned, so the caller
    can still answer with a proper error status.
    """
    config = _workspace_client(profile).config
    response = requests.post(
        f"{config.host}/serving-endpoints/{endpoint}/invocations",
        headers=config.authenticate(),
        json={"messages": messages, "stream": True},
        stream=True,
        timeout=(10, 120),
    )
    if response.status_code != 200:
        detail = response.text[:300]
        response.close()
        raise RuntimeError(f"serving endpoint HTTP {response.status_code}: {detail}")
    return _iter_sse_content(response)


def stream_assist_text(
    mode: AssistMode,
    transcript: list[dict],
    brief: str,
    endpoint: str,
    profile: str = "",
    focus: list[dict] | None = None,
    draft: str = "",
) -> Iterator[str]:
    return stream_chat(build_messages(mode, transcript, brief, focus, draft), endpoint, profile)


def _delta_text(content: object) -> str:
    """Text of one streamed delta. Plain strings pass through; content-part lists
    (Claude Sonnet 5.5 streams its reasoning as {"type": "reasoning"} parts) keep
    only the "text" parts, so the reasoning never reaches the user."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            part.get("text", "")
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        )
    return ""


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
            text = _delta_text(choices[0].get("delta", {}).get("content") if choices else None)
            if text:
                yield text
    finally:
        response.close()
