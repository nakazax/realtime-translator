from server.compose import (
    build_assist_messages,
    build_compose_messages,
    format_transcript,
    label_language,
)


def test_label_language_marks_any_kana_or_kanji_as_japanese():
    assert label_language("Databricks の Genie を使う") == "JA"
    assert label_language("Can we use Genie here?") == "EN"


def test_format_transcript_labels_lines_and_keeps_the_newest():
    lines = [
        {"time": "10:00:00", "text": "old line " * 10},
        {"time": "10:00:05", "text": "What is the timeline?"},
        {"time": "10:00:09", "text": "来月を考えています"},
    ]
    rendered = format_transcript(lines, max_chars=80)
    assert rendered.splitlines() == [
        "[10:00:05] [EN] What is the timeline?",
        "[10:00:09] [JA] 来月を考えています",
    ]


def test_compose_without_context_keeps_the_original_prompt_shape():
    messages = build_compose_messages("質問です")
    assert [m["role"] for m in messages] == ["system", "user"]
    assert messages[1]["content"] == "質問です"


def test_compose_with_context_includes_brief_and_subtitles():
    messages = build_compose_messages(
        "来週送ります", [{"time": "10:00:01", "text": "Can you share the deck?"}], "Kickoff"
    )
    user = messages[1]["content"]
    assert "Meeting brief (written by the user):\nKickoff" in user
    assert "[10:00:01] [EN] Can you share the deck?" in user
    assert user.endswith("Message to translate:\n来週送ります")
    assert "do not add new content" in messages[0]["content"]


def test_assist_prompt_differs_by_mode():
    transcript = [{"time": "", "text": "Any questions?"}]
    answer = build_assist_messages("answer", transcript)[1]["content"]
    ask = build_assist_messages("ask", transcript)[1]["content"]
    assert "[EN] Any questions?" in answer
    assert "most recent question" in answer
    assert "Suggest questions" in ask
