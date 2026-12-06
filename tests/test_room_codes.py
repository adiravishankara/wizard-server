"""Word-based room codes: generation, normalization, uniqueness, join UX."""
import re

from app.services import room_codes
from app.services.room_codes import (
    allocate_room_code,
    generate_room_code,
    is_valid_room_code,
    normalize_room_code,
)


def test_normalize_room_code_is_forgiving():
    assert normalize_room_code("  Brave Otter Lamp ") == "brave-otter-lamp"
    assert normalize_room_code("BRAVE_OTTER_LAMP") == "brave-otter-lamp"
    assert normalize_room_code("brave--otter---lamp") == "brave-otter-lamp"
    assert normalize_room_code(None) == ""
    assert normalize_room_code("  ") == ""


def test_generate_room_code_shape():
    code = generate_room_code()
    assert is_valid_room_code(code)
    parts = code.split("-")
    assert len(parts) == 3
    assert all(3 <= len(p) <= 6 and p.isalpha() and p.islower() for p in parts)


def test_allocate_retries_on_collision(monkeypatch):
    seq = iter(["taken-word-one", "taken-word-one", "fresh-word-two"])
    monkeypatch.setattr(room_codes, "generate_room_code", lambda: next(seq))
    code = allocate_room_code(["taken-word-one"])
    assert code == "fresh-word-two"


def test_join_creates_word_code_and_accepts_messy_input(client):
    created = client.post("/api/game/join", json={"name": "Ada"}).json()
    gid = created["game_id"]
    assert is_valid_room_code(gid)
    assert re.fullmatch(r"[a-z]+(?:-[a-z]+){2}", gid)

    messy = gid.upper().replace("-", " ")
    joined = client.post("/api/game/join", json={"name": "Bea", "game_id": messy})
    assert joined.status_code == 200, joined.text
    assert joined.json()["game_id"] == gid

    info = client.get(f"/api/game/{messy}/join-info")
    assert info.status_code == 200
    assert info.json()["game_id"] == gid


def test_rejoin_token_still_works_with_word_codes(client):
    created = client.post("/api/game/join", json={"name": "Ada"}).json()
    gid, token = created["game_id"], created["token"]
    res = client.post("/api/game/rejoin", json={"game_id": gid.upper(), "token": token})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["game_id"] == gid
    assert body["token"] == token
    assert body["name"] == "Ada"
    # Wrong token still rejected
    bad = client.post("/api/game/rejoin", json={"game_id": gid, "token": "not-a-real-token"})
    assert bad.status_code == 403


def test_join_spa_serves_word_path(client):
    assert client.get("/join/brave-otter-lamp").status_code == 200
    html = client.get("/").text
    assert 'placeholder="brave-otter-lamp"' in html
    assert 'id="join-code"' in html
    assert "maxlength=\"40\"" in html
    js = open("app/static/app.js").read()
    assert "function normalizeRoomCode" in js
    assert "8-char code" not in open("app/static/index.html").read()


def test_rematch_uses_word_code(client):
    from app.models.game import GamePhase

    created = client.post("/api/game/join", json={"name": "Ada"}).json()
    gid = created["game_id"]
    for name in ("Bea", "Cal"):
        client.post("/api/game/join", json={"name": name, "game_id": gid})
    assert client.post(f"/api/game/{gid}/start").status_code == 200
    from app.services.game_store import games

    games[gid].state.phase = GamePhase.GAME_OVER
    rematch = client.post(
        f"/api/game/{gid}/rematch",
        json={"token": created["token"], "shuffle": False},
    )
    assert rematch.status_code == 200, rematch.text
    new_id = rematch.json()["game_id"]
    assert new_id != gid
    assert is_valid_room_code(new_id)
