"""What the screens call a bot's conversation (RB D.1.5, SPEC 4.7).

"Home Chat" is not a title anyone writes to the session: it is what the conversation the bot points to
(`bots.chat_session_id`) is called. The title the database holds for it is the first message, which is
the kickoff the Maestro sent. The Home Chat a new one replaced is an ordinary chat as in the Orca: it
loses the name, and is titled by its content (`chats.new_home_chat` gives it the first words of the
person after the kickoff), or has none. A light module (no sessions, no database), so the summary of a
session can use it.
"""

from claudio_maestro.bots import texts

HOME_CHAT_TITLE = "Home Chat"


def session_title(raw_title: str | None, *, home: bool) -> str:
    """The title the screens show for a conversation of a bot: "Home Chat" for the current Home Chat;
    for any other, the stored title without the spaces around it, and nothing ("") when it is only the
    kickoff (an earlier Home Chat that was not titled by its content) or empty. The one rule for the
    name of a chat: `chats.display_title` maps its "" to None."""
    if home:
        return HOME_CHAT_TITLE
    title = (raw_title or "").strip()
    return "" if title == texts.KICKOFF else title
