"""Whether the transcript shows the last turn over, before a session is called interrupted."""

import json

from claudio_maestro.transcript_end import transcript_prompts, transcript_turn_ended


def user(text="oi", **extra):
    return {"type": "user", "message": {"role": "user", "content": text}, **extra}


def tool_result(**extra):
    return {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]}, **extra}


def assistant(*blocks, stop_reason="end_turn", **extra):
    content = [{"type": "text", "text": "pronto"}] if not blocks else list(blocks)
    return {"type": "assistant", "message": {"role": "assistant", "model": "claude-x",
                                             "stop_reason": stop_reason, "content": content},
            **extra}


TOOL_USE = {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}


def write(tmp_path, *entries, raw=""):
    path = tmp_path / "s.jsonl"
    path.write_text(raw + "".join(json.dumps(e) + "\n" for e in entries))
    return path


def test_final_text_reply_ends_the_turn(tmp_path):
    assert transcript_turn_ended(write(tmp_path, user(), assistant())) is True


def test_stop_sequence_reply_ends_the_turn(tmp_path):
    assert transcript_turn_ended(write(tmp_path, user(), assistant(stop_reason="stop_sequence"))) is True


def test_turn_duration_after_the_prompt_ends_the_turn(tmp_path):
    path = write(tmp_path, user(), assistant(TOOL_USE, stop_reason="tool_use"), tool_result(),
                 {"type": "system", "subtype": "turn_duration", "durationMs": 1200})
    assert transcript_turn_ended(path) is True


def test_tool_use_last_is_not_ended(tmp_path):
    path = write(tmp_path, user(), assistant(TOOL_USE, stop_reason="tool_use"))
    assert transcript_turn_ended(path) is False


def test_text_with_tool_use_is_not_ended(tmp_path):
    path = write(tmp_path, user(), assistant({"type": "text", "text": "vou rodar"}, TOOL_USE))
    assert transcript_turn_ended(path) is False


def test_user_last_is_not_ended(tmp_path):
    assert transcript_turn_ended(write(tmp_path, user(), assistant(), user("de novo"))) is False
    path = write(tmp_path, user(), assistant(TOOL_USE, stop_reason="tool_use"), tool_result())
    assert transcript_turn_ended(path) is False


def test_api_error_reply_is_not_ended(tmp_path):
    assert transcript_turn_ended(write(tmp_path, user(), assistant(isApiErrorMessage=True))) is False
    synthetic = assistant()
    synthetic["message"]["model"] = "<synthetic>"
    assert transcript_turn_ended(write(tmp_path, user(), synthetic)) is False


def test_skipped_entries_do_not_decide(tmp_path):
    path = write(
        tmp_path, user(), assistant(),
        assistant(TOOL_USE, stop_reason="tool_use", isSidechain=True),
        {"type": "system", "subtype": "stop_hook_summary"},
        {"type": "attachment", "attachment": {}},
        {"type": "summary", "summary": "x"},
        {"type": "file-history-snapshot"},
        user("<local-command-stdout>ok</local-command-stdout>"),
        user("caveat", isMeta=True),
    )
    assert transcript_turn_ended(path) is True


def test_unknown_when_nothing_decides(tmp_path):
    assert transcript_turn_ended(tmp_path / "missing.jsonl") is None
    assert transcript_turn_ended(write(tmp_path)) is None
    assert transcript_turn_ended(write(tmp_path, raw="{nao é json\n\n")) is None
    assert transcript_turn_ended(write(tmp_path, {"type": "attachment"})) is None


def test_reads_only_the_tail(tmp_path):
    # A big file whose start is an open turn and whose tail ends it: only the tail is read,
    # and the line cut in the middle by the tail start is ignored.
    filler = assistant(TOOL_USE, stop_reason="tool_use")
    filler["message"]["content"].append({"type": "text", "text": "z" * 4000})
    path = write(tmp_path, *([user(), filler] * 300), user(), assistant())
    assert path.stat().st_size > 1024 * 1024
    assert transcript_turn_ended(path, tail_bytes=64 * 1024) is True
    assert transcript_turn_ended(path, tail_bytes=10) is None


def queue(operation, **extra):
    return {"type": "queue-operation", "operation": operation, "sessionId": "s", **extra}


def test_message_queued_after_the_reply_is_not_ended(tmp_path):
    # The CLI writes `enqueue` as soon as it gets the message, before the user entry:
    # a process that died there left that message unanswered.
    assert transcript_turn_ended(write(tmp_path, user(), assistant(), queue("enqueue"))) is False
    path = write(tmp_path, user(), assistant(), queue("enqueue"), queue("dequeue"))
    assert transcript_turn_ended(path) is False


def test_answered_or_removed_queue_entries_do_not_decide(tmp_path):
    path = write(tmp_path, queue("enqueue"), queue("dequeue"), user(), assistant())
    assert transcript_turn_ended(path) is True
    path = write(tmp_path, user(), assistant(), queue("enqueue"),
                 queue("remove", reason="absorbed_mid_turn"))
    assert transcript_turn_ended(path) is True


def test_prompts_are_the_words_someone_sent(tmp_path):
    path = write(
        tmp_path,
        user("primeiro", uuid="u1"),
        assistant(TOOL_USE),
        tool_result(),
        user("<command-name>/clear</command-name>"),
        user("meta", isMeta=True),
        user("lateral", isSidechain=True),
        {"type": "user", "uuid": "u2", "message": {"role": "user", "content": [{"type": "text", "text": "segundo"}]}},
        assistant(),
    )
    assert transcript_prompts(path) == [("u1", "primeiro"), ("u2", "segundo")]


def test_prompts_without_a_file_or_with_a_cut_first_line(tmp_path):
    assert transcript_prompts(tmp_path / "nada.jsonl") is None
    path = write(tmp_path, user("antigo"), user("recente", uuid="u9"))
    assert transcript_prompts(path, tail_bytes=100) == [("u9", "recente")]
