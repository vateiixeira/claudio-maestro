"""How a stored row leaves the backend: Orca's field names, nothing the agent should not see."""

from claudio_maestro.orchestration import formatting, texts


def run(row: dict | None) -> dict | None:
    return dict(row) if row else None


def message(row: dict) -> dict:
    """A message with the `from_handle`/`to_handle` names Orca uses for the two addresses."""
    view = {key: value for key, value in row.items() if key not in ("from_address", "to_address")}
    view["from_handle"] = row["from_address"]
    view["to_handle"] = row["to_address"]
    return view


def formatted_mail(
    messages: list[dict],
    bot_requests: set[str] = frozenset(),  # type: ignore[assignment]
    sender_names: dict[str, str] | None = None,
    hints: dict[str, str] | None = None,
) -> str:
    """The messages of a batch as chat banners, as `check --full` prints them. `bot_requests` are
    the ids of those that are recorded requests between bots; `sender_names` the names the Maestro
    knows for their senders' addresses (`messages.sender_names`); `hints` the line each report of a
    worker started for an item carries under its body, by message id (`delivery.report_hint`)."""
    names = sender_names or {}
    hints = hints or {}
    banners = []
    for item in messages:
        action = None
        if item["type"] == "question":
            action = formatting.reply_line(item["id"])
        banners.append(
            formatting.banner(
                item, action_line=action, agent_mail=False, bot_request=item["id"] in bot_requests,
                sender_name=names.get(item["from_address"]), hint=hints.get(item["id"]),
            )
        )
    return formatting.batch(banners)


def reset_next(scope: str, removed: dict[str, int], still_running: int) -> str:
    text = texts.RESET_DONE.format(scope=scope)
    if removed["tasks"] or removed["dispatches"] or removed["workers"]:
        text += texts.RESET_REMOVED.format(
            tasks=removed["tasks"],
            dispatches=removed["dispatches"],
            workers=removed["workers"],
            runs=removed["runs"],
        )
    text += texts.RESET_NO_STOP
    if still_running:
        text += texts.RESET_STILL_RUNNING.format(workers=still_running)
    return text
