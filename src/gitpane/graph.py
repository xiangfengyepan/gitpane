"""Lay out commit lanes for the Graph panel, one row at a time."""

from __future__ import annotations

from dataclasses import dataclass

CROSS = {"│": "┼", " ": "─", "╮": "┬", "╭": "┬", "╯": "┴", "╰": "┴"}


@dataclass(frozen=True)
class GraphLine:
    text: str
    lanes: list[int]  # lane index that colours each character, -1 = none


class LaneLayout:
    """Incremental lane assignment; call `next` for commits in topological order."""

    def __init__(self) -> None:
        self.lanes: list[str | None] = []

    def _free(self, taken: set[int]) -> int:
        for i, lane in enumerate(self.lanes):
            if lane is None and i not in taken:
                return i
        i = len(self.lanes)
        while i in taken:
            i += 1
        while len(self.lanes) <= i:
            self.lanes.append(None)
        return i

    def _trim(self) -> None:
        while self.lanes and self.lanes[-1] is None:
            self.lanes.pop()

    def next(self, hash: str, parents: list[str]) -> GraphLine:
        waiting = [i for i, lane in enumerate(self.lanes) if lane == hash]
        if waiting:
            k = waiting[0]
        else:
            k = self._free(set())
            self.lanes[k] = hash
        before = list(self.lanes)
        ends = waiting[1:]
        for m in ends:
            self.lanes[m] = None
        self.lanes[k] = parents[0] if parents else None
        opened: list[int] = []
        for p in parents[1:]:
            s = self._free({k, *ends, *opened})
            self.lanes[s] = p
            opened.append(s)
        width = max(len(before), len(self.lanes))
        self._trim()

        glyph = [" "] * width
        colour = [-1] * width
        for i in range(width):
            if i < len(before) and before[i] is not None:
                glyph[i], colour[i] = "│", i
        glyph[k], colour[k] = "●", k
        for m in ends:
            glyph[m], colour[m] = ("╯" if m > k else "╰"), m
        for s in opened:
            glyph[s], colour[s] = ("╮" if s > k else "╭"), s

        chars = []
        cols = []
        for i in range(width):
            chars += [glyph[i], " "]
            cols += [colour[i], -1]
        for t in ends + opened:
            lo, hi = sorted((k, t))
            for pos in range(2 * lo + 1, 2 * hi):
                if pos % 2 == 1:
                    chars[pos] = "─"
                else:
                    chars[pos] = CROSS.get(chars[pos], chars[pos])
                cols[pos] = t
        text = "".join(chars).rstrip()
        return GraphLine(text, cols[: len(text)])

    def passing(self) -> GraphLine:
        chars = []
        cols = []
        for i, lane in enumerate(self.lanes):
            chars += ["│" if lane is not None else " ", " "]
            cols += [i if lane is not None else -1, -1]
        text = "".join(chars).rstrip()
        return GraphLine(text, cols[: len(text)])
