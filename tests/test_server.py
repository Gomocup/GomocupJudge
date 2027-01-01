import os
import sys

SERVER_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "server")
)
if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)

import server  # noqa: E402


class _FakeClient:
    def __init__(self, blacklist=None):
        self.blacklist = blacklist or []
        self.match = None

    def assign(self, match):
        self.match = match


class _FakeMatch:
    def __init__(self, mid, p1, p2, r):
        self.matchid = mid
        self.player1 = (p1, f"E{p1}.zip", f"md5_{p1}")
        self.player2 = (p2, f"E{p2}.zip", f"md5_{p2}")
        self.round = r
        self.started = False
        self.result = None
        self.client = None

    def assign(self, client):
        self.client = client
        self.started = True
        client.assign(self)

    def reinit(self):
        self.started = False
        self.result = None
        self.client = None


def test_format_score_cell_and_print_table(tmp_path, monkeypatch):
    res_dir = tmp_path / "result" / "unit_tur"
    res_dir.mkdir(parents=True)
    monkeypatch.setattr(server, "slash", os.sep, raising=False)
    monkeypatch.setattr(server, "tur_name", "unit_tur", raising=False)
    monkeypatch.setattr(server, "ssh_upload", lambda *a, **k: None)

    t = object.__new__(server.Tournament)
    t.curpath = str(tmp_path)
    t.ratings = [
        (0, 2100, "RAPFI", 10),
        (1, 2090, "A&B<1>", 10),
    ]
    t.short_engines = {"RAPFI": "RAP", "A&B<1>": "A&B"}
    t.lresult = [[7, 7, 10], [7, 7, 10]]
    t.mresult = [[[0, 0, 0], [7, 7, 10]], [[7, 7, 10], [0, 0, 0]]]
    t.compute_elo = lambda: None
    t.print_table()

    html_out = (res_dir / "_table.html").read_text(encoding="utf-8")
    assert "</NAME>" in html_out
    assert "A&amp;B&lt;1&gt;" in html_out
    assert "=10" in html_out
    assert 'class="draw"' in html_out
    assert "W:L = Wins:Losses" in html_out

    # Row with draws reserves blank placeholder line on 0-draw cell
    spacer = t._format_score_cell(24, 0, 0, "t", "win", reserve_draw_line=True)
    assert "&nbsp;" in spacer
    no_spacer = t._format_score_cell(24, 0, 0, "t", "win", reserve_draw_line=False)
    assert "&nbsp;" not in no_spacer


def test_assign_match_diverse_and_return_game():
    t = object.__new__(server.Tournament)
    t.nengines = 6
    t.round = 2
    t.ratings = [(i, None, f"E{i}", None) for i in range(6)]
    t.matches = []
    mid = 0
    for r in range(2):
        for j in range(6):
            for k in range(j + 1, 6):
                t.matches.append(_FakeMatch(mid, j, k, r))
                mid += 1
                t.matches.append(_FakeMatch(mid, k, j, r))
                mid += 1
    t.nmatches = len(t.matches)

    c0, c1, c2 = _FakeClient(), _FakeClient(), _FakeClient()
    assert t.assign_match(c0) == 2
    assert t.assign_match(c1) == 2
    assert t.assign_match(c2) == 2
    active = {
        c0.match.player1[0],
        c0.match.player2[0],
        c1.match.player1[0],
        c1.match.player2[0],
        c2.match.player1[0],
        c2.match.player2[0],
    }
    assert len(active) == 6

    first = c0.match
    first.result = 1
    assert t.assign_match(c0) == 2
    assert c0.match.player1[0] == first.player2[0]
    assert c0.match.player2[0] == first.player1[0]
    assert c0.match.round == first.round


def test_assign_match_blacklist_and_reinit():
    t = object.__new__(server.Tournament)
    t.nengines = 2
    t.round = 1
    t.ratings = [(0, 1600, "E0", 10), (1, 1500, "E1", 10)]
    t.matches = [_FakeMatch(0, 0, 1, 0), _FakeMatch(1, 1, 0, 0)]
    t.nmatches = 2

    cb = _FakeClient(blacklist=["E0"])
    assert t.assign_match(cb) == 1

    ca = _FakeClient()
    assert t.assign_match(ca) == 2
    m = ca.match
    m.reinit()
    assert t.assign_match(ca) == 2
    assert ca.match is m
    m.result = 0
    assert t.assign_match(ca) == 2
    ca.match.result = 2
    assert t.assign_match(ca) == 0
