import itertools
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple
import numpy as np
import pcbnew
import shapely
from pcbnew import VECTOR2I
from shapely.geometry import Point, box
from ..common import KiLength, fromDegrees, fromMm, toMm
from ..defs import Layer
from ..pcbnew_utils import DIM_UNITS_MODE_MM, DIM_UNITS_MODE_INCH, getTextBox
from ..panelize import Panel
from .baseFeature import PanelFeature
from .dimensionLayout import (
    BOTTOM, LEFT, RIGHT, TOP, DimensionLayout, LayoutSettings, Measurement,
    Placement, mergeMeasurements)

# Differences below this value are caused by rounding
TOLERANCE = fromMm(0.01)

# Number of places where we measure the width of each rail
RAIL_SAMPLES = 1000

# Drawings further from the panel than this multiple of the text size do not
# affect the dimensions
MAX_DRAWING_DISTANCE = 10

# Smaller text is not readable
MIN_TEXT_SIZE = fromMm(0.1)

# Units -> KiCAD units mode, KiCAD precision, number of decimal places, size in mm
UNITS = {
    "mm": (DIM_UNITS_MODE_MM, pcbnew.DIM_PRECISION_X_XX, 2, 1),
    "inch": (DIM_UNITS_MODE_INCH, pcbnew.DIM_PRECISION_X_XXX, 3, 25.4),
    "mils": (pcbnew.DIM_UNITS_MODE_MILS, pcbnew.DIM_PRECISION_X_X, 1, 0.0254)
}

REFERENCES = ["nearest", "tl", "tr", "bl", "br"]

# minx, miny, maxx, maxy
Bounds = Tuple[int, int, int, int]

@dataclass
class PanelDimensions(PanelFeature):
    """
    Draw dimensions of the panel and its features. The dimensions are placed
    around the panel, only their extension lines can reach inside it.

    All features are read from the finished panel, therefore, apply this feature
    once you finish all other modifications of the panel. Only tooling holes and
    fiducials that follow the KiKit's naming (KiKit_TO_* and KiKit_FID_T_*) are
    recognized. Those placed over the boards are ignored if there are others.

    Sizes (panel, frame, boards, gaps) are measured directly. Positions of
    tooling holes and fiducials are measured from the reference: either the
    nearest edges of the panel or the given corner. V-cuts are dimensioned as a
    chain when the reference is "nearest", otherwise by their distance from the
    given corner.
    """
    panel: bool = True
    frame: bool = True
    boards: bool = True
    gaps: bool = True
    tooling: bool = True
    fiducials: bool = True
    vcuts: bool = True
    reference: str = "nearest"
    layer: Layer = Layer.Dwgs_User
    units: str = "mm"
    textSize: KiLength = fromMm(1.5)

    # Items added to the board
    items: List[Any] = field(default_factory=list, init=False, repr=False)

    def apply(self, panel: Panel) -> None:
        if self.reference not in REFERENCES:
            raise RuntimeError(f"Unknown reference '{self.reference}' for dimensions. " +
                               f"Use one of {', '.join(REFERENCES)}.")
        if self.units not in UNITS:
            raise RuntimeError(f"Unknown units '{self.units}' for dimensions. " +
                               f"Use one of {', '.join(UNITS)}.")
        if self.layer not in Layer.allUser():
            raise RuntimeError(f"Dimensions cannot be drawn on layer {Layer(self.layer).name}")
        if self.textSize < MIN_TEXT_SIZE:
            raise RuntimeError(f"Text size of dimensions has to be at least {toMm(MIN_TEXT_SIZE)} mm")

        self.items = _DimensionDrawer(self, panel).draw()

class _DimensionDrawer:
    """
    A single application of PanelDimensions
    """
    def __init__(self, options: PanelDimensions, panel: Panel) -> None:
        self._options = options
        self._panel = panel
        self._items: List[Any] = []
        self._bbox = self._round(panel.panelBBox())
        self._boards: List[Bounds] = [self._round(s.bounds()) for s in panel.substrates]
        self._widths: Dict[Measurement, int] = {}

    @staticmethod
    def _round(bounds: Iterable[float]) -> Bounds:
        minx, miny, maxx, maxy = (int(round(x)) for x in bounds)
        return minx, miny, maxx, maxy

    def draw(self) -> List[Any]:
        """
        Draw the dimensions and return the items added to the board
        """
        options = self._options
        notes: List[str] = []
        measurements: List[Measurement] = []
        # When an interval is measured by multiple features, the first one wins
        if options.panel:
            measurements += self._measurePanel()
        if options.frame:
            measurements += self._measureFrame()
        if options.boards:
            measurements += self._measureBoards()
        if options.gaps:
            measurements += self._measureGaps()
        if options.tooling:
            measurements += self._measureTooling(notes)
        if options.fiducials:
            measurements += self._measureFiducials(notes)
        if options.vcuts:
            measurements += self._measureVCuts()
        measurements = mergeMeasurements(measurements, TOLERANCE)
        if not measurements:
            return []

        self._panel._ensureLayerEnabled(self._options.layer)
        margins, obstacles = self._occupiedSpace()
        layout = DimensionLayout(LayoutSettings(
            panel=self._bbox,
            textWidth=self._textWidth,
            textSize=self._options.textSize,
            arrowLength=self._arrowLength,
            tierSpacing=self._tierSpacing,
            margins=margins,
            obstacles=obstacles))
        placements = layout.arrange(measurements)
        for p in placements:
            self._drawDimension(p, margins[p.side])
        bottomTiers = max((p.tier for p in placements if p.side == BOTTOM), default=-1) + 1
        self._drawNotes([f"Dimensions in {self._options.units}"] + notes,
                        margins[BOTTOM] + bottomTiers * self._tierSpacing)
        return self._items

    # Collecting measurements

    def _axisOf(self, bounds: Bounds, axis: int) -> Tuple[int, int]:
        return bounds[axis], bounds[axis + 2]

    def _measurePanel(self) -> Iterable[Measurement]:
        for axis in (0, 1):
            yield Measurement("panel", axis, *self._axisOf(self._bbox, axis), [(None, None)])

    def _measureFrame(self) -> Iterable[Measurement]:
        """
        Measure width of the rails and the space between them and the boards.
        The rails are detected from the panel geometry, so we support all types
        of framing.
        """
        if not self._boards:
            return
        boards = self._round(self._panel.boardsBBox())
        material = self._panel.boardSubstrate.substrates
        for axis in (0, 1):
            low, high = self._axisOf(self._bbox, axis)
            boardLow, boardHigh = self._axisOf(boards, axis)
            across = self._axisOf(boards, 1 - axis)
            # Anchors of the edges of boards
            anchor = [(None, x) for x in across]
            width = self._railWidth(material, axis, low, boardLow, across)
            if width is not None:
                yield Measurement("rail", axis, low, low + width, [(None, None)])
                yield Measurement("space", axis, low + width, boardLow, anchor)
            width = self._railWidth(material, axis, high, boardHigh, across)
            if width is not None:
                yield Measurement("space", axis, boardHigh, high - width,
                                  [(b, a) for a, b in anchor])
                yield Measurement("rail", axis, high - width, high, [(None, None)])

    def _railWidth(self, material: Any, axis: int, edge: int, boardEdge: int,
                   across: Tuple[int, int]) -> Optional[int]:
        """
        Get width of the rail between the panel edge and the edge of the boards
        or None if there is no rail.

        We cast rays from the edge of the panel to the boards and look for the
        gap that separates the boards from the rail. If the width varies, the
        narrowest place is used.
        """
        space = abs(boardEdge - edge)
        if space <= TOLERANCE:
            return None
        inwards = 1 if boardEdge > edge else -1
        rays = []
        for position in np.linspace(*across, RAIL_SAMPLES + 2)[1:-1]:
            ray = [(edge, position), (boardEdge, position)]
            rays.append(ray if axis == 0 else [p[::-1] for p in ray])
        # Clip the material first, so the intersections are fast
        strip = box(*shapely.total_bounds(shapely.linestrings(rays)))
        hits = shapely.intersection(shapely.linestrings(rays), material.intersection(strip))

        startsWithRail, widths = 0, [space]
        for hit in hits:
            # Short pieces are only a touch of the board edge
            solid = [sorted(inwards * (x - edge) for x in (g.bounds[axis], g.bounds[axis + 2]))
                     for g in shapely.get_parts(hit) if g.length > TOLERANCE]
            if not solid:
                continue
            # It does not start with the rail in the rounded corners of the panel
            startsWithRail += min(start for start, _ in solid) <= TOLERANCE
            width = max(end for _, end in solid)
            # Otherwise, it is a tab
            if space - width > TOLERANCE:
                widths.append(int(round(width)))
        if startsWithRail < RAIL_SAMPLES / 10:
            return None # E.g., on the open side of rails that are wider than boards
        return min(widths)

    def _measureBoards(self) -> Iterable[Measurement]:
        for board in self._boards:
            for axis in (0, 1):
                anchors = [(x, x) for x in self._axisOf(board, 1 - axis)]
                yield Measurement("board", axis, *self._axisOf(board, axis), anchors)

    def _measureGaps(self) -> Iterable[Measurement]:
        """
        Measure space between the boards that face each other
        """
        def overlaps(a: Bounds, b: Bounds) -> bool:
            return all(min(a[i + 2], b[i + 2]) - max(a[i], b[i]) > TOLERANCE for i in (0, 1))

        for axis in (0, 1):
            for board, neighbor in itertools.permutations(self._boards, 2):
                start, end = board[axis + 2], neighbor[axis]
                edge, neighborEdge = self._axisOf(board, 1 - axis), self._axisOf(neighbor, 1 - axis)
                low, high = max(edge[0], neighborEdge[0]), min(edge[1], neighborEdge[1])
                if end - start <= TOLERANCE or high - low <= TOLERANCE:
                    continue
                # Is there another board in between?
                space = (start, low, end, high) if axis == 0 else (low, start, high, end)
                if any(overlaps(space, b) for b in self._boards if b not in (board, neighbor)):
                    continue
                yield Measurement("gap", axis, start, end, list(zip(edge, neighborEdge)))

    def _measurePosition(self, kind: str, axis: int, position: int,
                         anchor: Optional[int]) -> Measurement:
        """
        Measure the distance of the position from the reference
        """
        low, high = self._axisOf(self._bbox, axis)
        if self._options.reference == "nearest":
            fromLow = position - low <= high - position
        else:
            fromLow = self._options.reference[1 - axis] == ("l", "t")[axis]
        if fromLow:
            return Measurement(kind, axis, low, position, [(None, anchor)], isSize=False)
        return Measurement(kind, axis, position, high, [(anchor, None)], isSize=False)

    def _footprints(self, prefix: str) -> List[pcbnew.FOOTPRINT]:
        def isOnBoard(position: VECTOR2I) -> bool:
            return any(s.substrates.contains(Point(position[0], position[1]))
                       for s in self._panel.substrates)
        footprints = sorted((f for f in self._panel.board.GetFootprints()
                             if f.GetReference().startswith(prefix)),
                            key=lambda f: f.GetReference())
        # When we panelize a panel, the boards contain features of the original
        # panel. Prefer the new ones on the frame.
        return [f for f in footprints if not isOnBoard(f.GetPosition())] or footprints

    def _measureFootprints(self, kind: str, footprints: List[pcbnew.FOOTPRINT]) \
            -> Iterable[Measurement]:
        for f in footprints:
            position = f.GetPosition()
            yield self._measurePosition(kind, 0, position[0], position[1])
            yield self._measurePosition(kind, 1, position[1], position[0])

    def _measureTooling(self, notes: List[str]) -> Iterable[Measurement]:
        holes = self._footprints("KiKit_TO_")
        notes += self._summarize("Tooling holes", [
            f"Ø{self._format(pad.GetDrillSize()[0])}" +
            (" NPTH" if pad.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH else "")
            for f in holes for pad in f.Pads()])
        return self._measureFootprints("tooling", holes)

    def _measureFiducials(self, notes: List[str]) -> Iterable[Measurement]:
        fiducials = self._footprints("KiKit_FID_T_")
        descriptions = []
        for f in fiducials:
            for pad in f.Pads():
                copper = pad.GetSize()[0]
                opening = copper + 2 * (pad.GetLocalSolderMaskMargin() or 0)
                descriptions.append(f"Ø{self._format(copper)}, mask opening Ø{self._format(opening)}")
        notes += self._summarize("Fiducials", descriptions)
        return self._measureFootprints("fiducial", fiducials)

    def _measureVCuts(self) -> Iterable[Measurement]:
        for axis, cuts in enumerate([self._panel.vVCuts, self._panel.hVCuts]):
            low, high = self._axisOf(self._bbox, axis)
            positions = sorted(int(round(c)) for c in cuts
                               if low + TOLERANCE < c < high - TOLERANCE)
            if not positions:
                continue
            if self._options.reference == "nearest":
                points = [low] + positions + [high]
                for start, end in zip(points, points[1:]):
                    yield Measurement("vcut", axis, start, end, [(None, None)])
            else:
                for p in positions:
                    yield self._measurePosition("vcut", axis, p, None)

    def _format(self, value: KiLength) -> str:
        _, _, decimals, size = UNITS[self._options.units]
        text = f"{toMm(value) / size:.{decimals}f}"
        return text.rstrip("0").rstrip(".")

    def _summarize(self, name: str, descriptions: List[str]) -> List[str]:
        return [f"{name}: {descriptions.count(d)}× {d}" for d in dict.fromkeys(descriptions)]

    # Drawing

    @property
    def _arrowLength(self) -> int:
        return int(0.7 * self._options.textSize)

    @property
    def _tierSpacing(self) -> int:
        return int(2.4 * self._options.textSize)

    def _occupiedSpace(self) -> Tuple[Dict[str, int], Dict[str, List[Tuple[int, int]]]]:
        """
        V-cuts, their labels and user texts can extend beyond the panel. Find out
        how much space they take and where are the texts.
        """
        minx, miny, maxx, maxy = self._bbox
        margins = {TOP: 0, BOTTOM: 0, LEFT: 0, RIGHT: 0}
        obstacles: Dict[str, List[Tuple[int, int]]] = {side: [] for side in margins}
        # V-cuts are added to the board when the panel is saved
        vcuts = [item for item, _ in self._panel._renderVCutV() + self._panel._renderVCutH()]
        drawings = [d.Cast() for d in self._panel.board.GetDrawings()]
        for item in vcuts + [d for d in drawings if self._isNearPanel(d)]:
            b = item.GetBoundingBox()
            overhang = {
                TOP: miny - b.GetTop(), BOTTOM: b.GetBottom() - maxy,
                LEFT: minx - b.GetLeft(), RIGHT: b.GetRight() - maxx
            }
            for side, size in overhang.items():
                margins[side] = max(margins[side], size)
                if size > 0 and isinstance(item, pcbnew.PCB_TEXT):
                    obstacles[side].append((b.GetLeft(), b.GetRight()) if side in (TOP, BOTTOM)
                                           else (b.GetTop(), b.GetBottom()))
        return margins, obstacles

    def _isNearPanel(self, drawing: pcbnew.BOARD_ITEM) -> bool:
        minx, miny, maxx, maxy = self._bbox
        b = drawing.GetBoundingBox()
        # Distance from the individual edges
        distance = [miny - b.GetBottom(), b.GetTop() - maxy, minx - b.GetRight(), b.GetLeft() - maxx]
        return max(distance) <= MAX_DRAWING_DISTANCE * self._options.textSize

    def _createDimension(self, m: Measurement, anchor: Tuple[int, int]) -> pcbnew.PCB_DIM_ORTHOGONAL:
        dim = pcbnew.PCB_DIM_ORTHOGONAL(self._panel.board)
        if m.axis == 0:
            dim.SetOrientation(pcbnew.PCB_DIM_ORTHOGONAL.DIR_HORIZONTAL)
            dim.SetStart(VECTOR2I(m.start, anchor[0]))
            dim.SetEnd(VECTOR2I(m.end, anchor[1]))
        else:
            dim.SetOrientation(pcbnew.PCB_DIM_ORTHOGONAL.DIR_VERTICAL)
            dim.SetStart(VECTOR2I(anchor[0], m.start))
            dim.SetEnd(VECTOR2I(anchor[1], m.end))
        dim.SetLayer(self._options.layer)
        unitsMode, precision, _, _ = UNITS[self._options.units]
        dim.SetUnitsMode(unitsMode)
        dim.SetUnitsFormat(pcbnew.DIM_UNITS_FORMAT_NO_SUFFIX)
        dim.SetPrecision(precision)
        dim.SetSuppressZeroes(True)
        if m.count > 1:
            dim.SetPrefix(f"{m.count}× ")
        dim.SetTextSize(VECTOR2I(self._options.textSize, self._options.textSize))
        dim.SetTextThickness(max(1, self._options.textSize // 8))
        dim.SetLineThickness(max(1, self._options.textSize // 12))
        dim.SetArrowLength(self._arrowLength)
        dim.SetExtensionOffset(self._options.textSize // 3)
        dim.SetExtensionHeight(self._options.textSize // 3)
        return dim

    def _textWidth(self, m: Measurement) -> int:
        if m not in self._widths:
            dim = self._createDimension(m, (0, 0))
            dim.SetKeepTextAligned(False)
            dim.SetTextAngle(fromDegrees(0))
            dim.Update()
            self._widths[m] = getTextBox(dim).GetWidth()
        return self._widths[m]

    def _drawDimension(self, p: Placement, margin: int) -> None:
        minx, miny, maxx, maxy = self._bbox
        distance = margin + (p.tier + 1) * self._tierSpacing
        line = int({
            TOP: miny - distance, BOTTOM: maxy + distance,
            LEFT: minx - distance, RIGHT: maxx + distance
        }[p.side])
        dim = self._createDimension(p.measurement, p.anchor)
        dim.SetHeight(line - p.anchor[0])
        dim.SetArrowDirection(pcbnew.DIM_ARROW_DIRECTION_OUTWARD if p.textInside
                              else pcbnew.DIM_ARROW_DIRECTION_INWARD)
        dim.Update()

        # KiCAD centers the text, we need it next to the short dimensions
        angle = dim.GetTextAngle()
        textLine = line - int(0.95 * self._options.textSize)
        textCenter = int(p.textCenter)
        dim.SetTextPositionMode(pcbnew.DIM_TEXT_POSITION_MANUAL)
        dim.SetTextPos(VECTOR2I(textCenter, textLine) if p.measurement.axis == 0
                       else VECTOR2I(textLine, textCenter))
        dim.SetTextAngle(angle)
        dim.Update()
        self._add(dim)

    def _drawNotes(self, notes: List[str], distance: KiLength) -> None:
        text = pcbnew.PCB_TEXT(self._panel.board)
        text.SetText("\n".join(notes))
        text.SetLayer(self._options.layer)
        text.SetTextSize(VECTOR2I(self._options.textSize, self._options.textSize))
        text.SetTextThickness(max(1, self._options.textSize // 8))
        text.SetHorizJustify(pcbnew.GR_TEXT_H_ALIGN_LEFT)
        text.SetVertJustify(pcbnew.GR_TEXT_V_ALIGN_TOP)
        text.SetTextPos(VECTOR2I(self._bbox[0], int(self._bbox[3] + distance + self._options.textSize)))
        self._add(text)

    def _add(self, item: Any) -> None:
        self._panel.board.Add(item)
        self._items.append(item)
