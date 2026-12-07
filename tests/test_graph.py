from gitpane.graph import LaneLayout


def run(commits):
    lay = LaneLayout()
    return [lay.next(h, p).text for h, p in commits]


def test_linear():
    assert run([("c", ["b"]), ("b", ["a"]), ("a", [])]) == ["●", "●", "●"]


def test_branch_and_merge():
    rows = run([("M", ["A1", "B1"]), ("A1", ["X"]), ("B1", ["X"]), ("X", [])])
    assert rows == ["●─╮", "● │", "│ ●", "●─╯"]


def test_passing_after_merge():
    lay = LaneLayout()
    lay.next("M", ["A1", "B1"])
    assert lay.passing().text == "│ │"


def test_lane_reuse():
    lay = LaneLayout()
    lay.next("A", ["B", "C", "D"])
    assert lay.next("C", []).text == "│ ● │"
    assert lay.next("B", ["X", "Y"]).text == "●─╮ │"


def test_octopus_crosses():
    assert run([("A", ["B", "C", "D"])]) == ["●─┬─╮"]


def test_colours_follow_lanes():
    lay = LaneLayout()
    line = lay.next("M", ["A1", "B1"])
    assert line.lanes == [0, 1, 1]
