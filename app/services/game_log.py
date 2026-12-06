"""Structured game lifecycle logging for Render (stdout). Never log tokens."""
from __future__ import annotations

import logging
import sys
import traceback
from typing import Any, Optional

_LOG = logging.getLogger("wizard.game")
if not _LOG.handlers:
    _handler = logging.StreamHandler(sys.stdout)
    _handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    _LOG.addHandler(_handler)
    _LOG.setLevel(logging.INFO)
    _LOG.propagate = False


def _fmt(game_id: Optional[str], player: Optional[str], msg: str, **extra: Any) -> str:
    parts = []
    if game_id:
        parts.append(f"game={game_id}")
    if player:
        parts.append(f"player={player}")
    for k, v in extra.items():
        if v is None:
            continue
        parts.append(f"{k}={v}")
    prefix = " ".join(parts)
    return f"{prefix} | {msg}" if prefix else msg


def info(msg: str, *, game_id: Optional[str] = None, player: Optional[str] = None, **extra: Any) -> None:
    _LOG.info(_fmt(game_id, player, msg, **extra))


def warning(msg: str, *, game_id: Optional[str] = None, player: Optional[str] = None, **extra: Any) -> None:
    _LOG.warning(_fmt(game_id, player, msg, **extra))


def error(
    msg: str,
    *,
    game_id: Optional[str] = None,
    player: Optional[str] = None,
    exc: Optional[BaseException] = None,
    **extra: Any,
) -> None:
    text = _fmt(game_id, player, msg, **extra)
    if exc is not None:
        text = f"{text}\n{''.join(traceback.format_exception(type(exc), exc, exc.__traceback__)).rstrip()}"
    _LOG.error(text)


def player_name(game, player_id: Optional[int]) -> Optional[str]:
    if player_id is None or game is None:
        return None
    try:
        return game.state.players[player_id]
    except Exception:
        return f"#{player_id}"
