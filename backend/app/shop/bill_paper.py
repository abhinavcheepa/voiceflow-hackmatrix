"""A shop's own paper: the photo (or PDF) of its empty bill, on which new bills are written, and its old bills.

OpenCV cuts the bill out of the photo, turns it straight, takes the shadow off and finds the printed table, so
that the places for item, quantity, rate and amount are right from the start. The owner can move them afterwards.
The bill itself is written in the browser (webapp: bill_paper.js), because only that joins Hindi letters correctly.
"""

import io
import json
import logging
import os
import shutil
from typing import Literal

import numpy as np
from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile
from PIL import Image, ImageOps
from pydantic import BaseModel, Field

from app.core import db
from app.core import load
from app.security import upload_security

log = logging.getLogger("voiceflow.bill_paper")
router = APIRouter()

MAX_FILE = 8 * 1024 * 1024
# shortcut: kept in the shop's own (encrypted) database, so each of the 7 backups holds a copy too. About 60 photos
# a shop; move them to files of their own on a bigger disk when a shop needs more.
MAX_SHOP = int(os.getenv("MAX_BILL_FILES_MB", 10)) * 1024 * 1024
MIN_FREE = 100 * 1024 * 1024  # a full disk would stop every booking and bill
MAX_PIXELS = 25_000_000  # a small file can hold a picture that fills this server's 512 MB
SIDE = {"blank": 1800, "old": 1500}  # the long side in pixels; the empty bill is printed again and again

NOT_A_BILL = "Ye file nahi khuli. Bill ki photo ya PDF daalein."
NO_ROOM = "Jagah bhar gayi. Kuch purane bill hata kar dobara daalein."

COLUMNS = ("sno", "name", "quantity", "rate", "gst", "amount")
Place = Literal["billNumber", "date", "customerName", "customerPhone", "subtotal", "gstTotal", "total",
                "sno", "name", "quantity", "rate", "gst", "amount"]


class Box(BaseModel):
    """A place on the paper; all four are parts of its width or height."""
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    w: float = Field(gt=0, le=1)
    h: float = Field(gt=0, le=1)


class Layout(BaseModel):
    row: float = Field(ge=0.008, le=0.2)  # from one item to the next
    boxes: dict[Place, Box]


# --- the photo ------------------------------------------------------------

def _photo(data: bytes, side: int) -> np.ndarray:
    with Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as img:
        img.draft("RGB", (side, side))  # a JPEG of any size is read small at once
        if img.width * img.height > MAX_PIXELS:
            raise ValueError("too many pixels")
        img = ImageOps.exif_transpose(img)
        img.thumbnail((side, side))
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
            img = Image.alpha_composite(Image.new("RGBA", img.size, "white"), img)
        return np.array(img.convert("RGB"))


def pdf_pages(data: bytes, side: int, most: int = 1) -> list[np.ndarray]:
    """The first pages of a PDF as pictures."""
    import pypdfium2

    pdf = pypdfium2.PdfDocument(data)
    try:
        pages = [pdf[i] for i in range(min(most, len(pdf)))]
        return [np.array(p.render(scale=side / max(p.get_size())).to_pil().convert("RGB")) for p in pages]
    finally:
        pdf.close()


def _jpeg(picture: np.ndarray) -> bytes:
    out = io.BytesIO()
    Image.fromarray(picture).save(out, "JPEG", quality=82, optimize=True)
    return out.getvalue()


def _is_edge(gray: np.ndarray, edges: np.ndarray, start: np.ndarray, end: np.ndarray, inward: np.ndarray) -> bool:
    """Does the paper really end along this side? A frame printed on it has paper on both sides of the line."""
    points = start + (end - start) * np.linspace(0.04, 0.96, 60)[:, None]

    def at(picture, step):
        x, y = np.rint(points + inward * step).astype(int).T
        seen = (x >= 0) & (y >= 0) & (x < gray.shape[1]) & (y < gray.shape[0])
        return np.where(seen, picture[y.clip(0, gray.shape[0] - 1), x.clip(0, gray.shape[1] - 1)], 0).astype(float)

    line = np.max([at(edges, step) for step in range(-4, 5)], axis=0) > 0
    paper, table = (np.mean([at(gray, side * step) for step in (8, 10, 12)], axis=0) for side in (1, -1))
    # Spot by spot, because a shadow may lie across the side.
    return line.mean() > 0.7 and np.median(np.abs(paper - table) / (np.maximum(paper, table) + 1)) > 0.05


def _corners(photo: np.ndarray) -> np.ndarray | None:
    """The corners of the sheet in the photo, clockwise from the top left; None when its edges are not all to be seen."""
    import cv2

    shrink = 800 / max(photo.shape[:2])
    small = cv2.GaussianBlur(cv2.resize(photo, None, fx=shrink, fy=shrink, interpolation=cv2.INTER_AREA), (5, 5), 0)
    gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY)
    edges = cv2.Canny(gray, 20, 60)
    masks = [cv2.threshold(gray, level, 255, cv2.THRESH_BINARY)[1] for level in range(60, 240, 15)]
    masks += [cv2.morphologyEx(cv2.Canny(gray, low, 3 * low), cv2.MORPH_CLOSE, np.ones((k, k), np.uint8)) for low in (15, 40) for k in (5, 11)]
    best, most = None, 0.2 * gray.size
    for mask in masks:
        for shape in cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0]:
            hull = cv2.convexHull(shape)
            if cv2.contourArea(hull) <= most:
                continue
            four = cv2.approxPolyDP(hull, 0.02 * cv2.arcLength(hull, True), True).reshape(-1, 2).astype(float)
            if len(four) != 4:
                continue
            four = four[np.argsort(np.arctan2(*(four - four.mean(0)).T[::-1]))]  # clockwise
            four = np.roll(four, -int(four.sum(1).argmin()), axis=0)
            sides = np.roll(four, -1, axis=0) - four
            inward = np.stack([-sides[:, 1], sides[:, 0]], 1) / np.linalg.norm(sides, axis=1)[:, None]
            if all(_is_edge(gray, edges, four[i], four[(i + 1) % 4], inward[i]) for i in range(4)):
                best, most = (four + 2 * (inward + np.roll(inward, 1, axis=0))) / shrink, cv2.contourArea(hull)  # past the edge's own shadow
    return best


def straighten(photo: np.ndarray) -> np.ndarray:
    """Only the bill, as if seen from right above; the photo itself when the bill's edges are not in it."""
    import cv2

    corners = _corners(photo)
    if corners is None:
        return photo
    # How tall the sheet is for its width, from the way its sides run together (Zhang, "Whiteboard scanning"), for
    # the lens that nearly every phone has: 0.75 of the picture's long side. Measuring the sides would squash it.
    height, width = photo.shape[:2]
    tl, tr, br, bl = np.c_[(corners - (width / 2, height / 2)) / (0.75 * max(width, height)), np.ones(4)]
    across = np.dot(np.cross(tl, br), bl) / np.dot(np.cross(tr, br), bl) * tr - tl
    down = np.dot(np.cross(tl, br), tr) / np.dot(np.cross(bl, br), tr) * bl - tl
    sides = np.linalg.norm(np.roll(corners, -1, axis=0) - corners, axis=1)
    w = max(sides[0], sides[2])
    h = w * np.linalg.norm(down) / np.linalg.norm(across)
    fit = min(1, max(photo.shape[:2]) / max(w, h))
    w, h = int(w * fit), int(h * fit)
    turn = cv2.getPerspectiveTransform(np.float32(corners), np.float32([(0, 0), (w, 0), (w, h), (0, h)]))
    return cv2.warpPerspective(photo, turn, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def whiten(page: np.ndarray) -> np.ndarray:
    """Shadow and yellow light off: the paper white, the print in its own colour."""
    import cv2

    h, w = page.shape[:2]
    small = cv2.resize(page, (max(1, w * 300 // max(h, w)), max(1, h * 300 // max(h, w))), interpolation=cv2.INTER_AREA)
    # Closing fills what is narrower than 45 of 300 (print, a heading's colour band) and leaves shadows, which are wider.
    # shortcut: a coloured area wider than that is taken for a shadow and becomes white; ask the shop for a PDF then.
    paper = cv2.morphologyEx(cv2.medianBlur(small, 3), cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (45, 45)))
    even = cv2.divide(page, cv2.resize(cv2.GaussianBlur(paper, (0, 0), 2), (w, h)), scale=255)
    curve = np.interp(np.arange(256), [0, 30, 205, 255], [0, 0, 255, 255]).astype(np.uint8)
    return cv2.LUT(even, curve)


# --- the printed bill -------------------------------------------------------

def _lines(gray: np.ndarray, upright: bool, least: float, dots: int = 0) -> list[tuple[int, int, int]]:
    """Printed lines as (place, start, end), at least this part of the page long; also dotted ones, `dots` pixels apart."""
    import cv2

    ink = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 31, 12)
    if not upright:
        ink = ink.T.copy()
    if dots:  # letters would grow into lines as well
        _, marks, stats, _ = cv2.connectedComponentsWithStats(ink)
        ink[(stats[:, cv2.CC_STAT_WIDTH] > 0.005 * ink.shape[1])[marks]] = 0
        ink = cv2.morphologyEx(ink, cv2.MORPH_CLOSE, np.ones((2 * dots + 1, 1), np.uint8))
    ink = cv2.dilate(ink, np.ones((1, 3), np.uint8))  # a line that leans a little stays one line
    ink = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((int(ink.shape[0] * least), 1), np.uint8))
    _, _, stats, _ = cv2.connectedComponentsWithStats(ink)
    # Wider than a line = a coloured area
    return sorted((int(x + w / 2), int(y), int(y + h)) for x, y, w, h, _ in stats[1:] if w < ink.shape[1] * 0.03)


def guess_layout(page: np.ndarray) -> dict:
    """Where each thing goes on this empty bill."""
    import cv2

    gray = cv2.cvtColor(page, cv2.COLOR_RGB2GRAY)
    h, w = gray.shape
    upright, across = _lines(gray, True, 0.12), _lines(gray, False, 0.12)

    # The columns are the lines that begin together and end nearly together; most of them = the table.
    def together(line):
        return [u for u in upright if abs(u[1] - line[1]) < 0.02 * h and abs(u[2] - line[2]) < 0.12 * h]

    group = max((together(u) for u in upright), key=len, default=[])
    if len(group) >= 2:
        top, bottom = int(np.median([u[1] for u in group])), int(np.median([u[2] for u in group]))
        # Its sides may be the frame of the whole bill, so the lines across tell how wide it is.
        here = [a for a in across if top - 0.02 * h < a[0] < bottom + 0.02 * h]
        edges: list[int] = []
        for x in sorted([u[0] for u in group] + [x for a in here for x in a[1:]]):
            if not edges or x - edges[-1] > 0.02 * w:
                edges.append(x)
        wide = [a[0] for a in across if a[2] - a[1] > 0.6 * (edges[-1] - edges[0])]
        inner = [y for y in wide if top + 0.012 * h < y < bottom - 0.012 * h]
        start = inner[0] if inner and inner[0] < (top + bottom) / 2 else int(top + 0.04 * h)
        end = inner[-1] if inner and start < inner[-1] > (top + bottom) / 2 else bottom
        gaps = np.diff([y for y in inner if start <= y <= end])
        row = float(np.median(gaps)) if len(gaps) >= 3 else 0.028 * h
        below = next((y for y in wide if end + 0.012 * h < y < end + 0.08 * h), end + 0.03 * h)
    else:
        edges = [int(w * part) for part in (0.06, 0.13, 0.55, 0.67, 0.80, 0.94)]
        top, start, end, below, row = (h * part for part in (0.30, 0.34, 0.80, 0.83, 0.028))

    # From the right: amount, rate, quantity. The widest column is the item, before it comes the serial number.
    spans = list(zip(edges, edges[1:]))
    widest = max(range(len(spans)), key=lambda i: spans[i][1] - spans[i][0])
    places = {"name": spans[widest]}
    right = spans[widest + 1:]
    if len(right) > 3 and right[-1][1] - right[-1][0] < 0.06 * w:  # rupees and paise as two columns
        right[-2:] = [(right[-2][0], right[-1][1])]
    places.update(zip(("amount", "rate", "quantity"), reversed(right)))
    places.setdefault("amount", (0.78 * w, 0.94 * w))
    if widest:
        places["sno"] = spans[0]

    def box(x1, x2, y1, y2):
        x1, y1 = max(0, x1), max(0, y1)
        return {"x": round(x1 / w, 4), "y": round(y1 / h, 4), "w": round((min(w, x2) - x1) / w, 4), "h": round((min(h, y2) - y1) / h, 4)}

    line = 0.02 * h
    boxes = {name: box(*places[name], start, end) for name in COLUMNS if name in places}
    middle = min((end + below) / 2, h - line)
    boxes["total"] = box(*places["amount"], middle - 0.6 * line, middle + 0.6 * line)

    # Above the table: the lines to write on. Two beside each other are the number and the date, then name and phone.
    rows: list[list] = []
    for y, x1, x2 in _lines(gray, False, 0.12, dots=w // 150 + 2):
        if top - 0.25 * h < y < top - 0.01 * h and x2 - x1 < 0.93 * (edges[-1] - edges[0]):
            if rows and y - rows[-1][-1][0] < 0.012 * h:
                rows[-1].append((y, x1, x2))
            else:
                rows.append([(y, x1, x2)])
    pair = next((i for i, r in enumerate(rows) if len(r) > 1), None)
    left, last = edges[0], edges[-1]
    if pair is not None:
        first, *_, second = sorted(rows[pair], key=lambda a: a[1])
        single = [r[0] for i, r in enumerate(rows) if i != pair]
        spots = {"billNumber": first, "date": second, **dict(zip(("customerName", "customerPhone"), single))}
    else:
        half = (left + last) / 2
        spots = {"billNumber": (top - 3.2 * line, left + 0.1 * w, half), "date": (top - 3.2 * line, half + 0.15 * w, last),
                 "customerName": (top - 1.7 * line, left + 0.1 * w, last), "customerPhone": (top - 0.4 * line, left + 0.1 * w, last)}
    boxes.update({name: box(x1, x2, y - 0.9 * line, y + 0.1 * line) for name, (y, x1, x2) in spots.items()})
    return {"row": round(row / h, 4), "boxes": boxes}


def _read(kind: str, data: bytes, crop: bool) -> dict:
    """The file as it is kept: kind of file, bytes, size, layout, and whether the table around the bill was cut off."""
    is_pdf = data.startswith(b"%PDF-")
    page = pdf_pages(data, SIDE[kind])[0] if is_pdf else _photo(data, SIDE[kind])
    cropped = False
    if not is_pdf:
        cut = straighten(page) if crop else page
        cropped = cut is not page
        page = whiten(cut)
    height, width = page.shape[:2]
    layout = guess_layout(page) if kind == "blank" else None
    if is_pdf and kind == "old":
        return {"mime": "application/pdf", "data": data, "width": width, "height": height, "layout": None, "cropped": False}
    return {"mime": "image/jpeg", "data": _jpeg(page), "width": width, "height": height, "layout": layout, "cropped": cropped}


# --- the API ----------------------------------------------------------------

@router.get("/api/bill-files")
def bill_files() -> list[dict]:
    """The empty bill (kind blank, at most one) and the old bills, newest first."""
    return db.bill_files()


@router.post("/api/bill-files")
async def add_bill_file(kind: Literal["blank", "old"] = Form(...), crop: bool = Form(True), file: UploadFile = File(...)) -> dict:
    data = await upload_security.read_bounded(file, MAX_FILE)
    if shutil.disk_usage(os.path.dirname(db.DB_PATH) or ".").free < MIN_FREE:
        raise HTTPException(507, NO_ROOM)
    try:
        kept = await load.slow(_read, kind, data, crop)
    except Exception as e:  # noqa: BLE001 - whatever is wrong with a stranger's file, the answer is the same
        log.info("bill file refused: %s", type(e).__name__)
        raise HTTPException(400, NOT_A_BILL) from e
    cropped = kept.pop("cropped")
    name = "".join(c for c in file.filename or "Bill" if c.isprintable())[-80:]
    row = db.add_bill_file(kind, name, MAX_SHOP, **kept)
    if row is None:
        raise HTTPException(507, NO_ROOM)
    return {**row, "cropped": cropped}


@router.get("/api/bill-files/{file_id}/file")
def bill_file(file_id: int) -> Response:
    found = db.bill_file(file_id)
    if not found:
        raise HTTPException(404, "No such file")
    # Never kept by the browser: the next shop to log in there may have a file with the same number.
    return Response(found["data"], media_type=found["mime"], headers={"Cache-Control": "no-store"})


@router.put("/api/bill-files/{file_id}/layout")
def save_layout(file_id: int, layout: Layout) -> dict:
    if not db.set_bill_layout(file_id, json.dumps(layout.model_dump())):
        raise HTTPException(404, "No such empty bill")
    return {"ok": True}


@router.delete("/api/bill-files/{file_id}")
def remove_bill_file(file_id: int) -> dict:
    db.delete_bill_file(file_id)
    return {"ok": True}
