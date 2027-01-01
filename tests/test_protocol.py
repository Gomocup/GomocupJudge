from gomocup.protocol import (
    check_forbid,
    pos_to_str,
    psq_to_psq,
    str_to_pos,
)


def _board_from_seq(seq_str, size=15):
    board = [[0 for _ in range(size)] for _ in range(size)]
    for i, (x, y) in enumerate(str_to_pos(seq_str)):
        board[x][y] = 1 if i % 2 == 0 else 2
    return board


def test_coordinate_roundtrip():
    seq = "h8h9i8i9j8k12o15"
    coords = str_to_pos(seq)
    assert coords[0] == (7, 7)
    assert coords[-1] == (14, 14)
    assert pos_to_str(coords) == seq


def test_psq_to_psq_deltas():
    out = psq_to_psq([(7, 7, 100), (8, 8, 250), (7, 8, 300)], 15)
    assert out == "8,8,100\n9,9,250\n8,9,200\n"


def test_check_forbid_double_three():
    # From validator Renju position: h8h9i7i9h10i6i11i12 -> g9 (6, 8) is 3-3 foul
    board = _board_from_seq("h8h9i7i9h10i6i11i12", size=15)
    assert check_forbid(board, 6, 8) is True
    assert check_forbid(board, 5, 8) is False


def test_check_forbid_overline():
    board = [[0 for _ in range(15)] for _ in range(15)]
    for x in (4, 5, 6, 8, 9):
        board[x][7] = 1
    assert check_forbid(board, 7, 7) is True


def test_check_forbid_exact_five_not_forbidden():
    board = [[0 for _ in range(15)] for _ in range(15)]
    for x in (4, 5, 6, 7):
        board[x][7] = 1
    assert check_forbid(board, 8, 7) is False
