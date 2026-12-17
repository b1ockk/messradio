"""Render a detected message as two stdout lines."""

from messradio.models import OnChainMessage


def format_message(message: OnChainMessage) -> str:
    """Return the metadata line plus the message text.

    The text is on its own line so a memo can contain spaces.
    """
    recipient = message.to if message.to else "none"
    return (
        f"[{message.chain}] block={message.block_number} kind={message.kind} "
        f"from={message.sender} to={recipient} tx={message.tx_hash}\n"
        f"{message.text}\n"
    )
