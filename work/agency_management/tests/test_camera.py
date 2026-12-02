"""Character-aware camera: the move must start and end with the character in frame, with headroom."""
import pytest

np = pytest.importorskip('numpy')          # image libraries live in the video venv
Image = pytest.importorskip('PIL.Image')
pytest.importorskip('cv2')

from studio import camera  # noqa: E402

W, H = 1080, 1920
ART = (int(1920 * 1.12 * 1920 / 1080), int(1920 * 1.12))      # a wide film still cover-filled into a Short


def inside(box, x, y):
    return box[0] <= x <= box[2] and box[1] <= y <= box[3]


@pytest.mark.parametrize('fx', [.12, .3, .5, .7, .9])
def test_subject_in_frame_from_first_to_last_frame(fx):
    aw, ah = ART
    aim = {'x': fx, 'y': .35, 'top': .25}
    bx = camera.boxes(aw, ah, W, H, 30, aim)
    for b in bx:
        assert inside(b, fx * aw, .35 * ah), 'the character must never leave the frame'
    last = bx[-1]
    assert abs((last[0] + last[2]) / 2 - fx * aw) < (last[2] - last[0]) * .2 or fx in (.12, .9)   # centred unless at the edge
    assert last[1] <= .25 * ah, 'headroom: the top of the figure is inside the last frame'


def test_the_move_is_visible():
    aw, ah = ART
    bx = camera.boxes(aw, ah, W, H, 30, {'x': .5, 'y': .4, 'top': .3})
    moved = abs((bx[0][0] + bx[0][2]) / 2 - (bx[-1][0] + bx[-1][2]) / 2)
    assert moved > .15 * W and (bx[0][2] - bx[0][0]) / (bx[-1][2] - bx[-1][0]) > 1.15     # slide + push-in


def test_never_shows_black_film_borders():
    """Star Wars still with black bars: the headroom rule pushed the frame into the top bar."""
    aw, ah = ART
    aim = {'x': .4, 'y': .2, 'top': .12, 'rows': (.1, .9)}
    for b in camera.boxes(aw, ah, W, H, 30, aim):
        assert b[1] >= .1 * ah - 1 and b[3] <= .9 * ah + 1


def test_content_rows_finds_bars():
    img = np.full((300, 600, 3), 120, np.uint8)
    img[:40] = 0; img[-40:] = 0
    lo, hi = camera.content_rows(Image.fromarray(img))
    assert abs(lo - 40 / 300) < .03 and abs(hi - 260 / 300) < .03


def test_glow_is_not_the_head(monkeypatch):
    """Iron Man repulsor still: a bright raised hand pulled the aim away from the head."""
    img = np.zeros((400, 600, 3), np.uint8)
    img[150:400, 260:340] = (120, 30, 30)        # body
    img[100:150, 280:320] = (140, 40, 40)        # head
    img[60:120, 120:180] = (255, 255, 250)       # white-hot glow, higher than the head
    mask = (img.sum(axis=2) > 0).astype(np.float32)
    monkeypatch.setattr(camera, '_mask', lambda im: mask)
    aim = camera.subject(Image.fromarray(img))
    assert aim['how'] == 'subject' and abs(aim['x'] * 600 - 300) < 25 and aim['y'] * 400 < 160


def test_black_space_around_the_subject_is_not_a_film_border(monkeypatch):
    """Pilot 26 Nov: the Apollo 13 module on black space. The dark rows above and below were taken for film borders
    and zoomed away, leaving grainy hull texture. Rows the subject reaches into belong to the picture."""
    img = Image.new('RGB', (2560, 1214))
    img.paste((200, 200, 200), (220, 400, 780, 760))             # bright middle band: "lit" rows 0.33-0.63 only
    img.paste((90, 90, 90), (220, 100, 780, 1120))                 # the darker module reaches far above and below
    monkeypatch.setattr(camera, '_subject', lambda _img: {'x': .2, 'y': .3, 'top': .08, 'box': (.09, .08, .3, .92),
                                                          'how': 'subject'})
    monkeypatch.setattr('studio.pro.faces.faces', lambda _img: ([], None), raising=False)
    aim = camera.subject(img)
    assert aim['rows'][0] <= .08 and aim['rows'][1] >= .92
    aw, ah = ART
    first = camera.boxes(aw, ah, W, H, 30, aim)[0]
    assert (first[3] - first[1]) >= .8 * ah, 'start wide enough to show the whole module'
