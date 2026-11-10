from server.assist import build_messages, format_focus, format_transcript, label_language


def test_label_language_marks_any_kana_or_kanji_as_japanese():
    assert label_language("Databricks の Genie を使う") == "JA"
    assert label_language("Can we use Genie here?") == "EN"


def test_format_transcript_labels_lines_and_keeps_the_newest():
    lines = [
        {"time": "10:00:00", "text": "old line " * 10},
        {"time": "10:00:05", "text": "What is the timeline?"},
        {"time": "10:00:09", "text": "来月を考えています"},
    ]
    assert format_transcript(lines, max_chars=80).splitlines() == [
        "[10:00:05] [EN] What is the timeline?",
        "[10:00:09] [JA] 来月を考えています",
    ]


def test_format_focus_marks_translations():
    focus = [
        {"time": "10:00:05", "text": "What is the timeline?", "kind": "original"},
        {"time": "10:00:05", "text": "期間はどのくらい？", "kind": "translated"},
    ]
    assert format_focus(focus).splitlines() == [
        "[10:00:05] What is the timeline?",
        "[10:00:05] 期間はどのくらい？ (machine translation of what was said)",
    ]


def test_focus_and_note_are_sent_and_switch_the_task():
    transcript = [{"time": "10:00:05", "text": "What is the timeline?"}]
    focus = [{"time": "10:00:05", "text": "What is the timeline?", "kind": "original"}]
    plain = build_messages("answer", transcript)[1]["content"]
    with_note = build_messages("answer", transcript, "Kickoff", focus, "3か月くらい")[1]["content"]
    assert "Focus" not in plain and "User's note" not in plain
    assert "Suggest good ways" in plain
    assert "Meeting brief (written by the user):\nKickoff" in with_note
    assert "Focus (paragraphs the user pointed at):\n[10:00:05] What is the timeline?" in with_note
    assert "User's note (Japanese):\n3か月くらい" in with_note
    assert "Turn the user's note into an answer" in with_note


def test_ask_with_note_turns_it_into_a_question():
    content = build_messages("ask", [], draft="移行期間の根拠を聞きたい")[1]["content"]
    assert "Turn the user's note into a question" in content
    assert "Suggest questions" in build_messages("ask", [])[1]["content"]


class _FakeStream:
    def __init__(self, lines):
        self.lines = lines
        self.closed = False

    def iter_lines(self):
        return iter(self.lines)

    def close(self):
        self.closed = True


def test_stream_skips_reasoning_parts_and_keeps_text():
    import json

    from server.assist import _iter_sse_content

    def data(content):
        return b"data: " + json.dumps({"choices": [{"delta": {"content": content}}]}).encode()

    response = _FakeStream(
        [
            data([{"type": "reasoning", "summary": [{"type": "summary_text", "text": "thinking"}]}]),
            data("Sure, "),
            data([{"type": "text", "text": "next week."}]),
            b"",
            b"data: [DONE]",
            data("ignored after DONE"),
        ]
    )
    assert "".join(_iter_sse_content(response)) == "Sure, next week."
    assert response.closed
