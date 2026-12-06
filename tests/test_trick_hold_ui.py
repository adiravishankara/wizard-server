"""Regression: completed-trick hold must not block the winner from leading.

The engine clears current_trick immediately; player_view overlays the finished
trick via trick_hold until the next lead. The web UI used to require
`!trick_complete` for myTurn, so after every mid-round trick the winner could
not lead and the table froze (seen live on round 2+ with 1 card left each).
"""
import httpx

from app.models.game import GamePhase
from app.services.game_store import games
from app.services.player_view import player_state_dict
from app.services.trick_hold import get_hold
from test_multiplayer import bid_all, by_id, drain, maybe_choose_trump, play_rounds, seat


def _play_one(http, players, card_idx=None):
    current = players[0].state["current_player"]
    actor = by_id(players, current)
    legal = actor.state.get("legal_moves") or [0]
    idx = legal[0] if card_idx is None else card_idx
    res = http.post(
        f"/api/game/{players[0].game_id}/action",
        json={"player_id": current, "action": "play", "value": idx},
    )
    assert res.status_code == 200, res.text
    drain(players)
    return current


def test_winner_keeps_legal_moves_while_trick_is_held(live_server):
    """After a mid-round trick, hold is set but the winner must still be able to lead."""
    with httpx.Client(base_url=live_server["http"], timeout=10) as http:
        players = seat(http, live_server["ws"], ["Ada", "Bea", "Cal"], "sequential")
        # Finish round 1 (1 card) so we are in a multi-card round where a lead is needed after a trick.
        play_rounds(http, players, "sequential", rounds=1)
        maybe_choose_trump(http, players)
        bid_all(http, players, "sequential")
        assert players[0].state["phase"] == "playing"
        assert players[0].state["current_round"] == 2

        n = len(players)
        for _ in range(n):
            _play_one(http, players)

        st = players[0].state
        assert st["phase"] == "playing"
        assert st.get("trick_complete") is True
        assert len(st["current_trick"]) == n

        winner = st["current_player"]
        winner_view = by_id(players, winner).state
        assert winner_view.get("trick_complete") is True
        assert winner_view["current_player"] == winner
        # Server still advertises legal leads — UI must honor these (not gate on trick_complete).
        assert winner_view.get("legal_moves"), "winner needs legal_moves to lead next"
        assert get_hold(players[0].game_id)

        # Next lead clears the hold (proves the freeze was UI-only).
        _play_one(http, players)
        assert players[0].state.get("trick_complete") is False
        assert len(players[0].state["current_trick"]) == 1
        assert get_hold(players[0].game_id) is None


def test_ui_does_not_gate_my_turn_on_trick_complete():
    js = open("app/static/app.js").read()
    assert "current_player === me && !st.trick_complete" not in js
    assert "You won — lead next" in js
    # Polling helpers: no unconditional refresh on every renderGame path
    assert "function maybeRefreshTeamScores" in js
    assert "function stopTeamScorePoll" in js
    assert "wantsTeamScores()" in js


def test_mobile_ui_contracts_menu_hand_trump():
    """Hamburger, always-visible hand, suit-only trump (no flipped card)."""
    html = open("app/static/index.html").read()
    js = open("app/static/app.js").read()
    css = open("app/static/styles.css").read()
    assert 'id="btn-menu"' in html
    assert 'id="app-menu"' in html
    assert 'id="menu-room-code"' in html
    assert 'id="menu-copy-code"' in html
    assert 'id="g-room"' not in html  # room code lives in the hamburger only
    assert 'id="round-pause"' in html
    assert 'id="btn-round-continue"' in html
    assert 'id="hand-panel" class="hand-dock"' in html
    assert "function setMenuOpen" in js
    assert "syncMenuRoom" in js
    assert "function safeRender" in js
    assert "Table trump/deck chip removed" in js
    assert "Keep the player's hand visible through bidding" in js
    assert "Hand + bid first so a table/seat failure cannot blank" in js
    assert "hand-dock" in css
    assert ".menu-btn" in css
    assert ".round-pause" in css
    assert "Request Desktop" in css
    assert "display: flex" in css.split(".opp-rail")[1].split("}")[0]
    assert "st.round_pause) ? (st.current_trick" in js
    assert 'id="trump-spot"' not in html
    assert 'id="menu-theme-light"' in html
    assert 'class="theme-toggle"' not in html.split('id="app-menu"')[0]  # theme only in menu


def test_team_scores_poll_skipped_without_league(client):
    """Unlinked games must not keep hammering team-scores (client contract + empty API)."""
    created = client.post("/api/game/join", json={"name": "Ada"}).json()
    gid = created["game_id"]
    for name in ("Bea", "Cal"):
        client.post("/api/game/join", json={"name": name, "game_id": gid})
    res = client.get(f"/api/league/games/{gid}/team-scores")
    assert res.status_code == 200
    assert res.json() == []
    js = open("app/static/app.js").read()
    # renderGame should go through maybeRefreshTeamScores, not bare refreshTeamScores()
    render_idx = js.index("function renderGame")
    next_fn = js.index("\nfunction ", render_idx + 1)
    render_body = js[render_idx:next_fn]
    assert "maybeRefreshTeamScores(st)" in render_body
    assert "refreshTeamScores();" not in render_body


def test_hold_overlay_sets_trick_complete_flag():
    from app.core.game import WizardGame
    from app.models.game import BiddingMode, Card, CardType
    from app.services.trick_hold import clear_hold, set_hold

    game = WizardGame("hold-flag", BiddingMode.SEQUENTIAL)
    for name in ("Ada", "Bea", "Cal"):
        game.add_player(name)
    game.state.phase = GamePhase.PLAYING
    game.state.current_player = 1
    game.state.hands = {
        0: [Card(suit="S", rank=4, type=CardType.REGULAR)],
        1: [Card(suit="H", rank=2, type=CardType.REGULAR)],
        2: [Card(suit="C", rank=3, type=CardType.REGULAR)],
    }
    game.state.current_trick = []
    games["hold-flag"] = game
    try:
        trick = [
            (0, Card(suit="D", rank=13, type=CardType.REGULAR)),
            (1, Card(suit="H", rank=14, type=CardType.REGULAR)),
            (2, Card(suit="D", rank=9, type=CardType.REGULAR)),
        ]
        set_hold("hold-flag", trick)
        view = player_state_dict(game, 1)
        assert view["trick_complete"] is True
        assert len(view["current_trick"]) == 3
        assert view["legal_moves"] == [0]
    finally:
        clear_hold("hold-flag")
        games.pop("hold-flag", None)
