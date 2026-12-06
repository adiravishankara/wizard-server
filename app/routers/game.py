from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from typing import Optional
from pydantic import BaseModel
import uuid

from app.models.game import BiddingMode, CardType
from app.services import game_flow, game_log, practice_bots
from app.services.connection_manager import manager
from app.services.game_store import games
from app.services.league_links import carry_link, remap_link_seats
from app.services.lobby import get_meta, is_host, peek_meta, phase_of, shuffle_seats
from app.services.player_view import player_state_dict
from app.services.room_codes import allocate_room_code, normalize_room_code
from app.services.tracked_game import TrackedWizardGame

router = APIRouter()


async def _broadcast(game_id: str, game) -> None:
    await manager.broadcast_state(game_id, game)


game_flow.bind_broadcast(_broadcast)
practice_bots.bind_broadcast(_broadcast)


def _norm_id(game_id: str) -> str:
    return normalize_room_code(game_id)


class JoinRequest(BaseModel):
    name: str
    game_id: Optional[str] = None
    bidding_mode: BiddingMode = BiddingMode.SEQUENTIAL
    hook_rule: bool = False

class RejoinRequest(BaseModel):
    game_id: str
    token: str

class TokenRequest(BaseModel):
    token: str


class RematchRequest(BaseModel):
    token: str
    shuffle: bool = True


class LobbySettingsRequest(BaseModel):
    token: str
    shuffle_on_start: Optional[bool] = None
    bidding_mode: Optional[BiddingMode] = None
    hook_rule: Optional[bool] = None


class ActionRequest(BaseModel):
    player_id: int
    action: str # "bid", "play", "choose_trump"
    value: int # bid amount or card index
    suit: Optional[str] = None # for choosing trump


class PracticeRequest(BaseModel):
    name: str = "You"
    bidding_mode: BiddingMode = BiddingMode.SEQUENTIAL
    hook_rule: bool = False
    cards: int = 5


@router.post("/practice")
async def start_practice(request: PracticeRequest):
    """Solo 5-card (default) practice hand vs two simple bots."""
    cards = int(request.cards or 5)
    if cards < 1 or cards > 10:
        raise HTTPException(status_code=400, detail="Practice hand size must be 1–10")
    game_id = allocate_room_code(games.keys())
    mode = getattr(request.bidding_mode, "value", request.bidding_mode)
    game = TrackedWizardGame(game_id, request.bidding_mode)
    game.state.hook_rule = bool(request.hook_rule) or mode == "canadian"
    human_name = (request.name or "You").strip() or "You"
    human_idx = game.add_player(human_name)
    bot_seats = []
    for bot in ("East Bot", "West Bot"):
        bot_seats.append(game.add_player(bot))
    games[game_id] = game
    human_token = str(uuid.uuid4())
    game.state.player_tokens[human_token] = human_idx
    meta = get_meta(game_id)
    meta.host_token = human_token
    meta.practice = True
    meta.practice_bots = bot_seats
    game_flow.on_game_created(game_id, human_name, mode)
    if not game.start_game(start_round=cards):
        games.pop(game_id, None)
        raise HTTPException(status_code=400, detail="Could not start practice hand")
    game_flow.on_round_start(game_id, game)
    await manager.broadcast_state(game_id, game)
    await practice_bots.kick(game_id, game)
    return {
        "game_id": game_id,
        "player_id": human_idx,
        "token": human_token,
        "name": human_name,
        "practice": True,
        "cards": cards,
    }


@router.post("/join")
async def join_game(request: JoinRequest):
    if request.game_id:
        game_id = _norm_id(request.game_id)
        if not game_id or game_id not in games:
            raise HTTPException(status_code=404, detail="Game not found")
        game = games[game_id]
        player_idx = game.add_player(request.name)
        if player_idx == -1:
            raise HTTPException(status_code=400, detail="Game full or already started")

        token = str(uuid.uuid4())
        game.state.player_tokens[token] = player_idx
        game_flow.on_player_joined(game_id, request.name, player_idx)
        await manager.broadcast_state(game_id, game)
        return {"game_id": game_id, "player_id": player_idx, "token": token}

    game_id = allocate_room_code(games.keys())
    mode = getattr(request.bidding_mode, "value", request.bidding_mode)
    game = TrackedWizardGame(game_id, request.bidding_mode)
    # Canadian always has the hook; other modes honor the create-time toggle.
    game.state.hook_rule = bool(request.hook_rule) or mode == "canadian"
    player_idx = game.add_player(request.name)
    games[game_id] = game

    token = str(uuid.uuid4())
    game.state.player_tokens[token] = player_idx
    get_meta(game_id).host_token = token
    game_flow.on_game_created(game_id, request.name, mode)
    game_flow.on_player_joined(game_id, request.name, player_idx, created=True)
    return {"game_id": game_id, "player_id": player_idx, "token": token}

@router.post("/rejoin")
async def rejoin_game(request: RejoinRequest):
    game_id = _norm_id(request.game_id)
    if not game_id or game_id not in games:
        raise HTTPException(status_code=404, detail="Game not found")

    game = games[game_id]

    if request.token not in game.state.player_tokens:
        raise HTTPException(status_code=403, detail="Invalid session token")

    player_idx = game.state.player_tokens[request.token]

    # We don't necessarily need to broadcast on rejoin, but we could to notify others they are back?
    # For now, just return the info needed to reconnect
    return {
        "game_id": game_id,
        "player_id": player_idx,
        "token": request.token,
        "name": game.state.players[player_idx]
    }


@router.get("/{game_id}/join-info")
async def join_info(game_id: str):
    """Public peek used by shareable join links before a friend enters their name."""
    game_id = _norm_id(game_id)
    if not game_id or game_id not in games:
        raise HTTPException(status_code=404, detail="Game not found")
    game = games[game_id]
    phase = phase_of(game)
    n = len(game.state.players)
    open_ = phase == "lobby" and n < 6
    if open_:
        detail = None
    elif phase != "lobby":
        detail = "This game has already started"
    else:
        detail = "This game is full"
    return {
        "game_id": game_id,
        "phase": phase,
        "players": n,
        "open": open_,
        "detail": detail,
    }


@router.post("/{game_id}/start")
async def start_game(game_id: str):
    game_id = _norm_id(game_id)
    if not game_id or game_id not in games:
        raise HTTPException(status_code=404, detail="Game not found")
    game = games[game_id]
    meta = peek_meta(game_id)
    if meta and meta.shuffle_on_start and phase_of(game) == "lobby" and len(game.state.players) >= 3:
        _apply_shuffle(game)
    if game.start_game():
        game_flow.on_round_start(game_id, game)
        await manager.broadcast_state(game_id, game)
        return {"status": "started"}
    else:
        raise HTTPException(status_code=400, detail="Need at least 3 players to start")

def _game_or_404(game_id: str):
    """Return ``(normalized_id, game)`` or raise 404."""
    gid = _norm_id(game_id)
    game = games.get(gid) if gid else None
    if game is None:
        raise HTTPException(status_code=404, detail="Game not found")
    return gid, game


def _apply_shuffle(game):
    gid = game.state.game_id
    old_to_new = shuffle_seats(game)
    manager.remap(gid, old_to_new)
    remap_link_seats(gid, old_to_new)
    return old_to_new


@router.post("/{game_id}/shuffle")
async def shuffle_lobby(game_id: str, request: TokenRequest):
    game_id, game = _game_or_404(game_id)
    if not is_host(game, request.token):
        raise HTTPException(status_code=403, detail="Only the host can shuffle seats")
    if phase_of(game) != "lobby":
        raise HTTPException(status_code=400, detail="Seats can only be shuffled before the game starts")
    _apply_shuffle(game)
    await manager.broadcast_state(game_id, game)
    return {"players": game.state.players, "player_id": game.state.player_tokens[request.token]}


@router.post("/{game_id}/lobby-settings")
async def lobby_settings(game_id: str, request: LobbySettingsRequest):
    game_id, game = _game_or_404(game_id)
    if not is_host(game, request.token):
        raise HTTPException(status_code=403, detail="Only the host can change lobby settings")
    if phase_of(game) != "lobby":
        raise HTTPException(status_code=400, detail="Lobby settings can only change before the game starts")
    meta = get_meta(game_id)
    if request.shuffle_on_start is not None:
        meta.shuffle_on_start = request.shuffle_on_start
    if request.bidding_mode is not None:
        game.state.bidding_mode = request.bidding_mode
    if request.hook_rule is not None:
        mode = getattr(game.state.bidding_mode, "value", game.state.bidding_mode)
        game.state.hook_rule = bool(request.hook_rule) or mode == "canadian"
    await manager.broadcast_state(game_id, game)
    return {
        "shuffle_on_start": meta.shuffle_on_start,
        "bidding_mode": getattr(game.state.bidding_mode, "value", game.state.bidding_mode),
        "hook_rule": bool(getattr(game.state, "hook_rule", False)) or (
            getattr(game.state.bidding_mode, "value", game.state.bidding_mode) == "canadian"
        ),
    }


async def _join_rematch(old, new, token: str):
    old_meta = get_meta(old.state.game_id)
    new_id = new.state.game_id
    existing = old_meta.rematch_tokens.get(token)
    if existing and existing in new.state.player_tokens:
        seat = new.state.player_tokens[existing]
        return {"game_id": new_id, "player_id": seat, "token": existing, "name": new.state.players[seat]}
    name = old.state.players[old.state.player_tokens[token]]
    seat = new.add_player(name)
    if seat == -1:
        raise HTTPException(status_code=400, detail="The rematch has already started or is full")
    new_token = str(uuid.uuid4())
    new.state.player_tokens[new_token] = seat
    old_meta.rematch_tokens[token] = new_token
    new_meta = get_meta(new_id)
    if new_meta.host_token is None:
        new_meta.host_token = new_token
    carry_link(old, new)
    await manager.broadcast_state(new_id, new)
    await manager.broadcast_state(old.state.game_id, old)
    return {"game_id": new_id, "player_id": seat, "token": new_token, "name": name}


@router.post("/{game_id}/rematch")
async def create_rematch(game_id: str, request: RematchRequest):
    game_id, old = _game_or_404(game_id)
    if request.token not in old.state.player_tokens:
        raise HTTPException(status_code=403, detail="Invalid session token")
    if phase_of(old) != "game_over":
        raise HTTPException(status_code=400, detail="A rematch can start once the game is over")
    meta = get_meta(game_id)
    new = games.get(meta.rematch_id) if meta.rematch_id else None
    if new is None:
        new_id = allocate_room_code(games.keys())
        new = TrackedWizardGame(new_id, old.state.bidding_mode)
        new.state.hook_rule = bool(getattr(old.state, "hook_rule", False))
        games[new_id] = new
        new_meta = get_meta(new_id)
        new_meta.rematch_of = game_id
        new_meta.expected = list(old.state.players)
        new_meta.shuffle_on_start = request.shuffle
        meta.rematch_id = new_id
    return await _join_rematch(old, new, request.token)


@router.post("/{game_id}/rematch/join")
async def join_rematch(game_id: str, request: TokenRequest):
    game_id, old = _game_or_404(game_id)
    if request.token not in old.state.player_tokens:
        raise HTTPException(status_code=403, detail="Invalid session token")
    meta = get_meta(game_id)
    new = games.get(meta.rematch_id) if meta.rematch_id else None
    if new is None:
        raise HTTPException(status_code=404, detail="No rematch has been started for this game")
    return await _join_rematch(old, new, request.token)


@router.post("/{game_id}/ready")
async def player_ready(game_id: str, request: ActionRequest):
    game_id = _norm_id(game_id)
    if not game_id or game_id not in games:
        raise HTTPException(status_code=404, detail="Game not found")
    game = games[game_id]
    name = game_log.player_name(game, request.player_id)
    try:
        # Ready is allowed while the server still shows round_complete pause;
        # the engine phase is already round_over.
        if game_flow.get_flow(game_id).stage == "round_complete":
            # Cancel the pause timer so a concurrent finish cannot clobber the
            # next deal after everyone readies early.
            st = game_flow.get_flow(game_id)
            game_flow._cancel_task(st)
            game_flow.clear_hold(game_id)
            st.stage = "round_over"
            st.ends_at = None
            st.pending_phase = None
        if game.player_ready(request.player_id):
            phase = phase_of(game)
            if phase != "round_over":
                game_flow.on_round_start(game_id, game)
            await manager.broadcast_state(game_id, game)
            await practice_bots.kick(game_id, game)
            return {"status": "success"}
        raise HTTPException(status_code=400, detail="Not in round over phase or invalid player")
    except HTTPException:
        raise
    except Exception as exc:
        game_log.error("ready failed", game_id=game_id, player=name, exc=exc)
        raise HTTPException(status_code=500, detail="Ready failed") from exc


@router.post("/{game_id}/action")
async def game_action(game_id: str, request: ActionRequest):
    game_id = _norm_id(game_id)
    if not game_id or game_id not in games:
        raise HTTPException(status_code=404, detail="Game not found")
    game = games[game_id]
    name = game_log.player_name(game, request.player_id)

    success = False
    error_detail = "Invalid action"
    completed = None
    card_lbl = None
    phase_before = phase_of(game)

    try:
        if request.action == "bid":
            success, error_detail = game.submit_bid(request.player_id, request.value)
            if success:
                game_flow.on_bid(game_id, game, request.player_id, request.value)
        elif request.action == "play":
            # Block plays during server round pause (table is display-only).
            if game_flow.get_flow(game_id).stage == "round_complete":
                raise HTTPException(status_code=400, detail="Round pause — wait for scores.")
            # Never trust the client: validate turn + legality before mutating.
            phase = phase_of(game)
            hand = game.state.hands.get(request.player_id, [])
            if phase != "playing":
                error_detail = "Not in the playing phase."
            elif request.player_id != game.state.current_player:
                waiting = game.state.players[game.state.current_player]
                error_detail = f"Not your turn to play. Waiting for {waiting}."
            elif not (0 <= request.value < len(hand)):
                error_detail = "Invalid card index."
            else:
                card = hand[request.value]
                card_lbl = game_flow.card_label(card)
                legal_cards = game.get_legal_plays(request.player_id)
                if card not in legal_cards:
                    lead = game.state.lead_suit
                    ctype = getattr(card.type, "value", card.type)
                    if lead and ctype == "regular" and card.suit != lead:
                        error_detail = f"Must follow suit ({lead})."
                    else:
                        error_detail = "This card cannot be played now."
                else:
                    would_complete = (
                        len(game.state.current_trick) + 1 == len(game.state.players)
                    )
                    completed = (
                        list(game.state.current_trick) + [(request.player_id, card)]
                        if would_complete
                        else None
                    )
                    success = game.play_card(request.player_id, request.value)
                    if success:
                        await game_flow.after_play(
                            game_id,
                            game,
                            request.player_id,
                            card_lbl,
                            completed_trick=completed,
                            phase_before=phase_before,
                        )
                    else:
                        error_detail = "Play rejected."
        elif request.action == "choose_trump":
            success = game.choose_trump(request.player_id, request.suit)
            if success:
                game_flow.on_trump_chosen(game_id, game, request.player_id, request.suit)
            else:
                players = game.state.players
                chooser = (
                    players[game.state.dealer_idx]
                    if players else "the dealer"
                )
                error_detail = f"Only {chooser} (dealer) can choose trump, and it must be a valid suit."
        else:
            error_detail = f"Unknown action: {request.action}"
    except HTTPException:
        raise
    except Exception as exc:
        game_log.error(
            "action failed",
            game_id=game_id,
            player=name,
            action=request.action,
            exc=exc,
        )
        raise HTTPException(status_code=500, detail="Action failed") from exc

    if success:
        await manager.broadcast_state(game_id, game)
        await practice_bots.kick(game_id, game)
        return {"status": "success"}
    game_log.warning(
        "action rejected",
        game_id=game_id,
        player=name,
        action=request.action,
        detail=error_detail,
    )
    raise HTTPException(status_code=400, detail=error_detail)


@router.websocket("/ws/{game_id}/{player_id}")
async def websocket_endpoint(websocket: WebSocket, game_id: str, player_id: int):
    game_id = _norm_id(game_id)
    game = games.get(game_id) if game_id else None
    if game is None or player_id < 0 or player_id >= len(game.state.players):
        await websocket.accept()
        await websocket.close(code=1008)
        return

    name = game_log.player_name(game, player_id)
    await manager.connect(game_id, player_id, websocket)
    game_flow.on_player_reconnected(game_id, name or f"#{player_id}", player_id)

    try:
        await websocket.send_json(player_state_dict(game, player_id))
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        game_flow.on_player_disconnected(game_id, name or f"#{player_id}", player_id)
    except Exception as exc:
        game_log.error("websocket error", game_id=game_id, player=name, exc=exc)
        game_flow.on_player_disconnected(game_id, name or f"#{player_id}", player_id)
    finally:
        manager.disconnect(game_id, player_id, websocket)
