"""A shop's own bill as the paper for new bills, and its old bills as photos or PDFs."""
import io

import cv2
import numpy as np
import pytest
from PIL import Image, ImageDraw
from starlette.testclient import TestClient

from app.security import auth
from app.shop import bill_paper
from app.core import db
import main

W, H = 1000, 1414
COLUMNS = (60, 140, 560, 680, 800, 940)  # the upright lines of the printed table
TABLE = (400, 1150)


def empty_bill(frame=True) -> np.ndarray:
    """A printed bill: a blue heading band, a table with five columns and a total row."""
    page = np.full((H, W, 3), 255, np.uint8)
    if frame:
        cv2.rectangle(page, (60, 60), (940, 1354), (0, 0, 0), 3)
    cv2.rectangle(page, (90, 90), (910, 190), (20, 60, 200), -1)
    cv2.putText(page, "SHARMA SWEETS", (200, 160), cv2.FONT_HERSHEY_SIMPLEX, 2, (255, 255, 255), 5)
    cv2.putText(page, "Bill No.", (90, 260), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 0), 2)
    for x in COLUMNS:
        cv2.line(page, (x, TABLE[0]), (x, TABLE[1]), (0, 0, 0), 3)
    for y in (TABLE[0], 460, 1090, TABLE[1]):
        cv2.line(page, (COLUMNS[0], y), (COLUMNS[-1], y), (0, 0, 0), 3)
    return page


def photograph(page, tilt=(14, -8, 6), far=1.55, table=(110, 80, 60), size=(1500, 2000), light=None) -> np.ndarray:
    """The sheet on a table as a phone's camera sees it: tilted by degrees, darker towards one side."""
    h, w = page.shape[:2]
    turn, _ = cv2.Rodrigues(np.float64([np.radians(tilt[0]), 0, 0]))
    for axis, angle in ((1, tilt[1]), (2, tilt[2])):
        turn = cv2.Rodrigues(np.radians(angle) * np.eye(3)[axis])[0] @ turn
    sheet = np.float64([(-w, -h, 0), (w, -h, 0), (w, h, 0), (-w, h, 0)]) / 2 / h
    lens = 0.75 * max(size)
    seen = [(lens * x / (z + far * 0.75) + size[0] / 2, lens * y / (z + far * 0.75) + size[1] / 2) for x, y, z in sheet @ turn.T]
    onto = cv2.getPerspectiveTransform(np.float32([(0, 0), (w, 0), (w, h), (0, h)]), np.float32(seen))
    photo = np.full((size[1], size[0], 3), table, np.uint8)
    here = cv2.warpPerspective(np.full((h, w), 255, np.uint8), onto, size) > 127
    photo[here] = cv2.warpPerspective(page, onto, size)[here]
    if light is None:
        light = np.linspace(0.95, 0.6, size[0])[None, :]
    noise = np.random.default_rng(1).normal(0, 3, (size[1], size[0], 1))
    return np.clip(cv2.GaussianBlur(photo * light[..., None], (0, 0), 1) + noise, 0, 255).astype(np.uint8)


def hand_shadow(size=(1500, 2000)) -> np.ndarray:
    """The shadow of a hand or phone: half the picture dark, with a soft slanting edge."""
    y, x = np.mgrid[0:size[1], 0:size[0]]
    return 0.95 - 0.35 / (1 + np.exp(-(0.8 * x / size[0] + 0.5 * y / size[1] - 0.65) * 50))


def jpeg(picture: np.ndarray, **more) -> bytes:
    out = io.BytesIO()
    Image.fromarray(picture).save(out, "JPEG", quality=92, **more)
    return out.getvalue()


def pixels(data: bytes) -> np.ndarray:
    return np.asarray(Image.open(io.BytesIO(data)).convert("RGB")).astype(int)


def pdf(pages=1) -> bytes:
    out = io.BytesIO()
    sheets = [Image.fromarray(empty_bill()) for _ in range(pages)]
    sheets[0].save(out, "PDF", save_all=True, append_images=sheets[1:])
    return out.getvalue()


# --- the photo -----------------------------------------------------------

@pytest.mark.parametrize("tilt", [(0, 0, 0), (14, -8, 6), (-22, 10, -12)])
@pytest.mark.parametrize("light", [None, hand_shadow()])
def test_a_bill_photographed_at_an_angle_comes_out_straight(tilt, light):
    page = bill_paper.straighten(photograph(empty_bill(), tilt, light=light))
    h, w = page.shape[:2]
    assert abs(h / w / (H / W) - 1) < 0.03, "not stretched"
    # The blue band is where it is on the real bill, and nothing of the table is left around it.
    for x, y in ((100, 100), (900, 100), (100, 180), (900, 180)):
        red, _, blue = page[int(h * y / H), int(w * x / W)].astype(int)
        assert blue > red + 40, (x, y)
    clean = bill_paper.whiten(page)
    assert np.percentile(clean[int(h * 0.004):int(h * 0.03), int(w * 0.05):int(w * 0.95)], 5) > 235


@pytest.mark.parametrize("light", [None, hand_shadow()])
def test_the_edge_of_a_shadow_is_not_the_edge_of_the_paper(light):
    """No edge of the sheet to be seen: the photo stays whole, a wrong cut would spoil the bill."""
    close = photograph(empty_bill(), (3, 2, 1), far=0.9, light=light)
    assert bill_paper.straighten(close) is close


def test_a_white_table_never_gives_a_crooked_bill():
    photo = photograph(empty_bill(), (3, 2, 1), table=(228, 228, 228), light=hand_shadow())
    page = bill_paper.straighten(photo)
    h, w = page.shape[:2]
    assert page is photo or abs(h / w / (H / W) - 1) < 0.03


def test_a_printed_frame_is_not_taken_for_the_edge_of_the_paper():
    """Photo so close that no edge shows: cutting at the frame would lose what is printed outside it."""
    page = empty_bill()
    assert bill_paper.straighten(page).shape == page.shape


def test_shadow_becomes_white_and_print_keeps_its_colour():
    light = np.linspace(1, 0.55, W)[None, :, None]
    clean = bill_paper.whiten((empty_bill() * light).astype(np.uint8)).astype(int)
    assert clean[320, 100:900].mean() > 245      # empty paper, in the light and in the shadow
    red, _, blue = clean[180, 880]
    assert blue > red + 80                       # the band is still blue
    assert clean[700, COLUMNS[2]].mean() < 90    # lines stay dark


def test_the_shadow_of_a_hand_goes_too():
    light = hand_shadow((W, H))[..., None] * (1.0, 0.95, 0.85)  # and the lamp is yellow
    clean = bill_paper.whiten((empty_bill() * light).astype(np.uint8)).astype(int)
    assert clean[480:1080, 580:660].min() > 235 and clean[480:1080, 150:550].min() > 235


def test_the_table_of_the_bill_is_found():
    layout = bill_paper.guess_layout(empty_bill())
    boxes = layout["boxes"]
    for name, left, right in (("sno", 60, 140), ("name", 140, 560), ("quantity", 560, 680), ("rate", 680, 800), ("amount", 800, 940)):
        box = boxes[name]
        assert abs(box["x"] - left / W) < 0.02 and abs(box["x"] + box["w"] - right / W) < 0.02, name
        assert abs(box["y"] - 460 / H) < 0.02 and abs(box["y"] + box["h"] - 1090 / H) < 0.02, name
    total = boxes["total"]
    assert 1090 / H - 0.01 < total["y"] and total["y"] + total["h"] < TABLE[1] / H + 0.01
    assert boxes["billNumber"]["y"] < TABLE[0] / H


def test_a_column_that_runs_on_to_the_total_is_still_a_column():
    page = empty_bill()
    page[1093:1148, 63:797] = 255  # one wide cell "TOTAL" beside the amount
    boxes = bill_paper.guess_layout(page)["boxes"]
    assert abs(boxes["amount"]["x"] - 800 / W) < 0.02 and abs(boxes["quantity"]["x"] - 560 / W) < 0.02
    assert abs(boxes["name"]["y"] + boxes["name"]["h"] - 1090 / H) < 0.02
    assert boxes["total"]["x"] > 0.78 and boxes["total"]["y"] >= 1090 / H - 0.01


def test_the_dotted_lines_above_the_table_are_used():
    page = empty_bill()
    for y, parts in ((250, ((180, 520), (640, 900))), (310, ((160, 900),)), (370, ((170, 900),))):
        for start, end in parts:
            page[y - 1:y + 2, start:end][:, np.arange(end - start) % 6 < 3] = 0
    boxes = bill_paper.guess_layout(page)["boxes"]
    for name, y, start, end in (("billNumber", 250, 180, 520), ("date", 250, 640, 900), ("customerName", 310, 160, 900), ("customerPhone", 370, 170, 900)):
        box = boxes[name]
        assert abs(box["x"] - start / W) < 0.02 and abs(box["x"] + box["w"] - end / W) < 0.02, name
        assert abs(box["y"] + box["h"] - y / H) < 0.008 and box["h"] < 0.03, name


def test_a_paper_without_a_table_still_gets_every_place():
    layout = bill_paper.guess_layout(np.full((800, 600, 3), 255, np.uint8))
    assert {"billNumber", "date", "customerName", "name", "quantity", "rate", "amount", "total"} <= set(layout["boxes"])
    bill_paper.Layout.model_validate(layout)


# --- the API --------------------------------------------------------------

@pytest.fixture
def shop(monkeypatch, tmp_path):
    for name, value in (("DB_PATH", "main.db"), ("PLATFORM_DB_PATH", "platform.db"), ("_TENANTS_DIR", "tenants")):
        monkeypatch.setattr(db, name, str(tmp_path / value))
    monkeypatch.setattr(auth, "API_TOKEN", "a-token-only-for-this-test")
    db.init()
    db.init_platform()

    def client(tenant="default"):
        if tenant != "default":
            db.ensure_tenant_db(tenant)
        visitor = TestClient(main.app)
        session, csrf, _ = auth.issue_session(tenant)
        visitor.cookies.set(auth.SESSION_COOKIE_NAME, session)
        visitor.headers["X-CSRF-Token"] = csrf
        return visitor
    return client


def send(client, kind, data, name="bill.jpg", **form):
    return client.post("/api/bill-files", data={"kind": kind, **form}, files={"file": (name, data)})


def test_the_empty_bill_is_kept_with_its_layout(shop):
    owner = shop()
    saved = send(owner, "blank", jpeg(empty_bill()))
    assert saved.status_code == 200, saved.text
    row = saved.json()
    assert row["kind"] == "blank" and row["layout"]["boxes"]["name"]["w"] > 0.3 and row["height"] > row["width"]
    picture = owner.get(f"/api/bill-files/{row['id']}/file")
    assert picture.headers["content-type"] == "image/jpeg" and picture.content[:2] == b"\xff\xd8"
    layout = {"row": 0.04, "boxes": {"total": {"x": 0.5, "y": 0.9, "w": 0.2, "h": 0.03}}}
    assert owner.put(f"/api/bill-files/{row['id']}/layout", json=layout).status_code == 200
    assert [f["layout"] for f in owner.get("/api/bill-files").json()] == [layout]


def test_a_new_empty_bill_takes_the_place_of_the_last_one(shop):
    owner = shop()
    first = send(owner, "blank", jpeg(empty_bill())).json()
    send(owner, "old", jpeg(empty_bill()))
    second = send(owner, "blank", jpeg(empty_bill(frame=False))).json()
    assert {(f["id"], f["kind"]) for f in owner.get("/api/bill-files").json() if f["kind"] == "blank"} == {(second["id"], "blank")}
    assert owner.get(f"/api/bill-files/{first['id']}/file").status_code == 404


def test_an_empty_bill_may_be_a_pdf_and_an_old_one_stays_the_same_pdf(shop):
    owner = shop()
    blank = send(owner, "blank", pdf(), "format.pdf").json()
    assert owner.get(f"/api/bill-files/{blank['id']}/file").content[:2] == b"\xff\xd8"
    assert abs(blank["height"] / blank["width"] - H / W) < 0.02
    original = pdf(2)
    old = send(owner, "old", original, "purana bill.pdf").json()
    assert (old["name"], old["type"], old["layout"]) == ("purana bill.pdf", "application/pdf", None)
    got = owner.get(f"/api/bill-files/{old['id']}/file")
    assert got.content == original and got.headers["content-type"] == "application/pdf"
    assert got.headers["cache-control"] == "no-store"  # another shop on this computer has a file 1 too


def test_the_whole_photo_is_kept_when_the_owner_asks(shop):
    photo = photograph(empty_bill())
    owner = shop()
    cut, whole = (send(owner, "old", jpeg(photo), crop=crop).json() for crop in ("true", "false"))
    assert cut["cropped"] and not whole["cropped"]
    assert abs(whole["height"] / whole["width"] - photo.shape[0] / photo.shape[1]) < 0.01


def test_a_photo_taken_sideways_is_turned_and_loses_its_place_and_phone_details(shop):
    exif = Image.Exif()
    exif[0x0112], exif[0x010F] = 6, "PhoneMaker"  # "turn me right", and the maker
    owner = shop()
    row = send(owner, "old", jpeg(np.rot90(empty_bill()).copy(), exif=exif)).json()
    assert row["height"] > row["width"]
    assert b"PhoneMaker" not in owner.get(f"/api/bill-files/{row['id']}/file").content


def test_a_see_through_picture_gets_white_paper_not_black(shop):
    picture = Image.new("RGBA", (600, 800), (0, 0, 0, 0))
    ImageDraw.Draw(picture).text((50, 50), "BILL", fill=(0, 0, 0, 255))
    out = io.BytesIO()
    picture.save(out, "PNG")
    owner = shop()
    row = send(owner, "blank", out.getvalue(), "bill.png").json()
    assert pixels(owner.get(f"/api/bill-files/{row['id']}/file").content).mean() > 240


@pytest.mark.parametrize("data", [b"", b"hello", b"MZ\x90\x00 a program", b"%PDF-1.4 broken", b"\xff\xd8\xff broken", b"<svg onload='x'/>"])
@pytest.mark.parametrize("kind", ["blank", "old"])
def test_only_real_photos_and_pdfs_are_taken(shop, kind, data):
    owner = shop()
    answer = send(owner, kind, data)
    assert answer.status_code == 400 and "photo ya PDF" in answer.json()["detail"]
    assert owner.get("/api/bill-files").json() == []


def test_a_small_file_with_a_giant_picture_is_refused(shop):
    out = io.BytesIO()
    Image.new("1", (12000, 12000)).save(out, "PNG")
    assert out.tell() < 100_000
    assert send(shop(), "old", out.getvalue(), "bill.png").status_code == 400
    assert send(shop(), "old", jpeg(np.full((7000, 6000, 3), 255, np.uint8))).status_code == 200  # a phone's 42 MP photo


def test_limits_on_size_and_room(shop, monkeypatch):
    owner, photo = shop(), jpeg(empty_bill())
    assert send(owner, "wrong", photo).status_code == 422
    monkeypatch.setattr(bill_paper, "MAX_FILE", 1000)
    assert send(owner, "old", photo).status_code == 413
    monkeypatch.setattr(bill_paper, "MAX_FILE", 10 ** 7)
    monkeypatch.setattr(bill_paper, "MAX_SHOP", 1000)
    assert send(owner, "old", photo).status_code == 507
    monkeypatch.setattr(bill_paper, "MAX_SHOP", 10 ** 7)
    monkeypatch.setattr(bill_paper, "MIN_FREE", 10 ** 18)  # the disk is nearly full
    assert send(owner, "old", photo).status_code == 507
    assert owner.get("/api/bill-files").json() == []


def test_a_layout_outside_the_page_is_refused(shop):
    owner = shop()
    blank = send(owner, "blank", jpeg(empty_bill())).json()
    old = send(owner, "old", jpeg(empty_bill())).json()
    good = {"row": 0.04, "boxes": {"total": {"x": 0.5, "y": 0.9, "w": 0.2, "h": 0.03}}}
    for bad in ({**good, "row": 0}, {"row": 0.04, "boxes": {"total": {"x": 5, "y": 0, "w": 1, "h": 1}}},
                {"row": 0.04, "boxes": {"<script>": {"x": 0, "y": 0, "w": 1, "h": 1}}}):
        assert owner.put(f"/api/bill-files/{blank['id']}/layout", json=bad).status_code == 422
    assert owner.put(f"/api/bill-files/{old['id']}/layout", json=good).status_code == 404


def test_another_shop_and_a_stranger_see_nothing(shop):
    mine, theirs = shop(), shop("t_other")
    row = send(mine, "old", jpeg(empty_bill())).json()
    assert theirs.get("/api/bill-files").json() == []
    assert theirs.get(f"/api/bill-files/{row['id']}/file").status_code == 404
    theirs.delete(f"/api/bill-files/{row['id']}")
    assert len(mine.get("/api/bill-files").json()) == 1
    stranger = TestClient(main.app)
    assert stranger.get("/api/bill-files").status_code == 401
    assert stranger.get(f"/api/bill-files/{row['id']}/file").status_code == 401
    assert mine.delete(f"/api/bill-files/{row['id']}").status_code == 200
    assert mine.get("/api/bill-files").json() == []


def test_the_page_may_use_the_camera(shop):
    assert "camera=(self)" in shop().get("/api/bill-files").headers["permissions-policy"]
