"""Hook rule: dealer bids last and cannot make bid total equal tricks."""
import httpx

from test_multiplayer import Player, by_id, drain, maybe_choose_trump, seat, start_game


def test_hook_on_simultaneous_dealer_bids_last(live_server):
    with httpx.Client(base_url=live_server["http"], timeout=10) as http:
        host = Player.join(http, "Ada", bidding_mode="simultaneous")
        players = [host]
        for name in ("Bea", "Cal"):
            players.append(Player.join(http, name, game_id=host.game_id))
        for p in players:
            p.connect(live_server["ws"])
        assert http.post(
            f"/api/game/{host.game_id}/lobby-settings",
            json={"token": host.token, "hook_rule": True},
        ).status_code == 200
        drain(players)
        start_game(http, players)
        maybe_choose_trump(http, players)
        assert players[0].state["hook_rule"] is True
        dealer = players[0].state["dealer_idx"]
        gid = players[0].game_id
        first = players[0].state["current_player"]
        assert first == (dealer + 1) % 3
        if dealer != first:
            bad = http.post(
                f"/api/game/{gid}/action",
                json={"player_id": dealer, "action": "bid", "value": 0},
            )
            assert bad.status_code == 400

        while len(players[0].state["bids"]) < 2:
            cur = players[0].state["current_player"]
            assert cur != dealer
            assert http.post(
                f"/api/game/{gid}/action",
                json={"player_id": cur, "action": "bid", "value": 0},
            ).status_code == 200
            drain(players)

        assert players[0].state["current_player"] == dealer
        dealer_p = by_id(players, dealer)
        assert dealer_p.state.get("forbidden_bid") == 1
        illegal = http.post(
            f"/api/game/{gid}/action",
            json={"player_id": dealer, "action": "bid", "value": 1},
        )
        assert illegal.status_code == 400
        assert "hook" in illegal.json()["detail"].lower()
        assert http.post(
            f"/api/game/{gid}/action",
            json={"player_id": dealer, "action": "bid", "value": 0},
        ).status_code == 200
        drain(players)
        assert players[0].state["phase"] == "playing"


def test_hook_on_create_join_payload(live_server):
    with httpx.Client(base_url=live_server["http"], timeout=10) as http:
        res = http.post(
            "/api/game/join",
            json={"name": "Ada", "bidding_mode": "secret", "hook_rule": True},
        )
        assert res.status_code == 200
        data = res.json()
        host = Player(data["game_id"], data["player_id"], data["token"], "Ada")
        players = [host]
        for name in ("Bea", "Cal"):
            players.append(Player.join(http, name, game_id=host.game_id))
        for p in players:
            p.connect(live_server["ws"])
        start_game(http, players)
        maybe_choose_trump(http, players)
        assert players[0].state["hook_rule"] is True
        dealer = players[0].state["dealer_idx"]
        first = players[0].state["current_player"]
        if dealer != first:
            bad = http.post(
                f"/api/game/{host.game_id}/action",
                json={"player_id": dealer, "action": "bid", "value": 0},
            )
            assert bad.status_code == 400


def test_canadian_still_forbids_dealer_even_total(live_server):
    with httpx.Client(base_url=live_server["http"], timeout=10) as http:
        players = seat(http, live_server["ws"], ["Ada", "Bea", "Cal"], "canadian")
        start_game(http, players)
        maybe_choose_trump(http, players)
        dealer = players[0].state["dealer_idx"]
        gid = players[0].game_id
        while len(players[0].state["bids"]) < 2:
            cur = players[0].state["current_player"]
            assert http.post(
                f"/api/game/{gid}/action",
                json={"player_id": cur, "action": "bid", "value": 0},
            ).status_code == 200
            drain(players)
        assert players[0].state["current_player"] == dealer
        bad = http.post(
            f"/api/game/{gid}/action",
            json={"player_id": dealer, "action": "bid", "value": 1},
        )
        assert bad.status_code == 400
        assert "Canadian Rule" in bad.json()["detail"]
