"""End-to-end smoke test of the window, run offscreen. Saves screenshots to testdata/shots/.

Run: QT_QPA_PLATFORM=offscreen .venv/bin/python tests/gui_smoke.py
"""

import os
import math
import shutil
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["BLENDSKETCH_SETTINGS"] = os.path.join(tempfile.mkdtemp(), "prefs.ini")

from PySide6.QtCore import QPointF, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from blendsketch.app import App, STYLE, checkbox_style  # noqa: E402
from blendsketch.playlist import Playlist  # noqa: E402
from blendsketch.panels import RAW_ROLE  # noqa: E402
from blendsketch.prefs import Prefs  # noqa: E402
from blendsketch.window import MainWindow  # noqa: E402

FOOT = os.path.join(ROOT, "testdata", "footage")
SHOTS = os.path.join(ROOT, "testdata", "shots")
os.makedirs(SHOTS, exist_ok=True)


def pump(sec=0.3):
    end = time.time() + sec
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def wait_for(cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        QApplication.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


def drag(win, pts, pressure=1.0):
    c = win.canvas
    c._down(c.to_widget(*pts[0][:2]), pressure, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    for p in pts[1:]:
        c._move(c.to_widget(*p[:2]), pressure, Qt.KeyboardModifier.NoModifier)
    c._up()


def main():
    app = App(sys.argv[:1])
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE + checkbox_style())
    prefs = Prefs()
    prefs.author = "dana"
    win = MainWindow(prefs)
    app.window = win
    win.resize(1500, 920)
    win.show()
    pump()
    win.grab().save(os.path.join(SHOTS, "0_welcome.png"))

    pdir = tempfile.mkdtemp()
    path = os.path.join(pdir, "Shot review.bsplaylist")
    win._load_playlist(Playlist.create(path, "Shot review", prefs.author))
    win.add_media([os.path.join(FOOT, f) for f in ("shot010_v003.mov", "shot020_v001_4k4444.mov", "edit_ref.mp4")])
    assert [it["label"] for it in win.pl.items()] == ["edit_ref", "shot010_v003", "shot020_v001_4k4444"], "listed A-Z"
    clips = {it["label"]: it for it in win.pl.items()}
    win.open_item(clips["shot010_v003"]["id"])
    assert wait_for(lambda: win.canvas.frame_img is not None), "first frame decoded"
    win.goto(12)
    assert wait_for(lambda: win.player.image(12) is not None), "seek decoded"
    pump(0.3)

    # dana: a multiply soft-brush layer, a screen glow layer and an arrow layer
    assert win.settings["opacity"] == 1.0, "brushes start at 100%"
    win.set_tool("brush"); win.set_blend("multiply"); win.color.set_hex("#6f7fb8", emit=True)
    c = win.canvas
    c._down(c.to_widget(300, 700), 1, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    assert len(win.all_by_frame.get(12, [])) == 1, "starting to draw with no layers makes one right away"
    assert win.layers_panel.tree.topLevelItemCount() == 1
    c._up()
    drag(win, [(300 + i * 25, 700 + (i % 2) * 30, 1) for i in range(40)])
    drag(win, [(300 + i * 25, 760 + (i % 2) * 30, 1) for i in range(40)])  # same layer
    assert len(win.all_by_frame[12]) == 1
    win.set_blend("screen"); win.color.set_hex("#ff9a4d", emit=True)  # a new mode: a new layer
    assert len(win.all_by_frame[12]) == 2 and win._active_layer()["blend"] == "screen"
    win.set_blend("overlay"); win.set_blend("screen")  # an empty layer just switches modes
    assert len(win.all_by_frame[12]) == 2 and win._active_layer()["blend"] == "screen"
    drag(win, [(1500 + 120 * math.cos(a / 10), 400 + 120 * math.sin(a / 10), 1) for a in range(70)])
    win.new_layer(); win.set_tool("arrow"); win.set_blend("normal"); win.color.set_hex("#ef6464", emit=True)
    drag(win, [(900, 200, 1), (1200, 500, 1)])
    win.add_comment("Shadow should pool tighter under the ball here.")
    # another reviewer adds notes in the same file: lead has no layer here, so drawing makes one
    prefs.author = "lead"
    win.canvas.author = "lead"
    win._refresh_notes()
    win.set_tool("ellipse"); win.color.set_hex("#7fe0a0", emit=True)
    drag(win, [(1300, 650, 1), (1650, 900, 1)])
    win.add_comment("Agree. Also check the rim light on frame 30.")
    pump(0.2)
    item = win._item()
    layers = sorted(Playlist.live(item["layers"]), key=lambda r: r["created"])
    assert [(r["author"], r["blend"]) for r in layers] == [("dana", "multiply"), ("dana", "screen"), ("dana", "normal"),
                                                            ("lead", "normal")], layers
    assert len(Playlist.live(item["comments"])) == 2
    assert not item.get("strokes"), "strokes aren't stored"
    win.grab().save(os.path.join(SHOTS, "1_review.png"))

    # manual saving: nothing is written until you save
    def disk_layers():
        item = Playlist.open(path).item(win.cur)
        return Playlist.live(item.get("layers", {})) if item else []

    assert win.dirty and win.isWindowModified(), "unsaved changes are flagged"
    pump(1.2)
    assert not disk_layers(), "no autosave: the file still has none of the session's layers"
    assert win.save() and not win.dirty and not win.isWindowModified()
    saved = disk_layers()
    assert len(saved) == 4 and all(r["png"] for r in saved), "saved on request, with pixels"
    from blendsketch.layers import decode
    w, h = win._size()
    arrow = next(r for r in saved if r["blend"] == "normal" and r["author"] == "dana")
    assert decode(arrow, w, h).pixelColor(1050, 350).alpha() > 200, "pixels round-trip through the file"

    # --- the layer list: visibility (view-only) and deleting (own only) ---
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtCore import QEvent
    from blendsketch.playlist import canonical
    prefs.author = "dana"
    win.canvas.author = "dana"
    win._refresh_notes()
    win.save()
    before = canonical(win.pl.data)
    tree = win.layers_panel.tree

    def rows(t):
        return [t.topLevelItem(i) for i in range(t.topLevelItemCount())]

    def row(lid):
        return next(r for r in rows(tree) if r.data(0, Qt.ItemDataRole.UserRole + 1) == lid)

    def top(t, name):
        return next(r for r in rows(t) if r.data(0, Qt.ItemDataRole.UserRole) == name)

    ids = [r["id"] for r in layers]
    assert [r.data(0, Qt.ItemDataRole.UserRole + 1) for r in rows(tree)] == ids[::-1], "top layer first"
    assert win._active_layer()["id"] == ids[2], "dana draws on her top layer"
    assert win.blend.mode == "normal", "the blend panel shows the selected layer's mode"

    # a layer's checkbox hides it; comments are separate
    row(ids[3]).setCheckState(0, Qt.CheckState.Unchecked)
    pump(0.05)
    assert [r["id"] for r in win.canvas.layers] == ids[:3]
    assert any(c["author"] == "lead" for c in win._visible_comments())
    win.grab().save(os.path.join(SHOTS, "2_layer_hidden.png"))
    row(ids[3]).setCheckState(0, Qt.CheckState.Checked)
    pump(0.05)
    top(win.comment_tree, "lead").setCheckState(0, Qt.CheckState.Unchecked)
    pump(0.05)
    assert all(c["author"] != "lead" for c in win._visible_comments())
    top(win.comment_tree, "lead").setCheckState(0, Qt.CheckState.Checked)
    pump(0.05)
    assert canonical(win.pl.data) == before, "toggling never changes the playlist"
    assert win.prefs.view_state(win.pl.data["id"]) is not None

    # a layer's blend mode button changes that layer; the blend panel starts a new layer
    win.pick_layer(ids[0])
    pump(0.05)
    assert win._active_layer()["id"] == ids[0] and win.blend.mode == "multiply"
    chip = win.layers_panel.tree.itemWidget(row(ids[0]), 1)
    assert chip.text() == "Multiply" and chip.isEnabled()
    assert not win.layers_panel.tree.itemWidget(row(ids[3]), 1).isEnabled(), "lead's mode is shown, not changeable"
    next(a for a in chip.menu().actions() if a.text() == "Color burn").trigger()
    pump(0.05)
    assert win._item()["layers"][ids[0]]["blend"] == "color-burn"
    assert win.layers_panel.tree.itemWidget(row(ids[0]), 1).text() == "Color burn"
    win.undo()
    assert win._item()["layers"][ids[0]]["blend"] == "multiply"
    win.set_blend("difference")
    assert len(win.all_by_frame[12]) == 5 and win._item()["layers"][ids[0]]["blend"] == "multiply"
    win.undo()
    assert len(win.all_by_frame[12]) == 4
    win.pick_layer(ids[0])
    # layer opacity
    win._opacity_value(50)
    assert win._item()["layers"][ids[0]]["opacity"] == 0.5
    win.undo()

    # multi-select dana's first two layers + lead's, press Delete: only dana's go
    tree = win.layers_panel.tree
    tree.clearSelection()
    for lid in (ids[0], ids[1], ids[3]):
        row(lid).setSelected(True)
    tree.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Backspace, Qt.KeyboardModifier.NoModifier))
    pump(0.05)
    live = Playlist.live(win._item()["layers"])
    assert {r["id"] for r in live} == {ids[2], ids[3]}, "dana's layers deleted, lead's kept"
    win.grab().save(os.path.join(SHOTS, "2b_after_delete.png"))
    win.undo()
    assert len(Playlist.live(win._item()["layers"])) == 4, "undo restores both"

    # clicking the checkbox of one of several selected rows toggles all of them
    from PySide6.QtTest import QTest
    tree.clearSelection()
    sel = [row(ids[0]), row(ids[1])]
    for r in sel:
        r.setSelected(True)
    from PySide6.QtWidgets import QStyle, QStyleOptionViewItem
    opt = QStyleOptionViewItem()
    tree.initViewItemOption(opt)
    opt.rect = tree.visualItemRect(sel[1])
    opt.features |= QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator
    box = tree.style().subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator, opt, tree)
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, box.center())
    pump(0.1)
    assert len(win.canvas.layers) == 2, f"both selected layers hidden, {len(win.canvas.layers)} visible"
    assert [row(i).checkState(0) for i in ids[:2]] == [Qt.CheckState.Unchecked] * 2
    assert len(tree.selectedItems()) == 2, "selection kept"
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, box.center())
    pump(0.1)
    assert len(win.canvas.layers) == 4, "and shown again"

    # reordering: your own layers move, anywhere among others'; others' stay put
    order = lambda: [r["id"] for r in win.canvas.layers]  # bottom to top
    assert order() == ids
    win.move_layers([ids[0]], 0)  # dana's bottom layer to the top of the list
    assert order() == [ids[1], ids[2], ids[3], ids[0]], order()
    assert [r.data(0, Qt.ItemDataRole.UserRole + 1) for r in rows(tree)][0] == ids[0], "list follows"
    win.step_layers([ids[0]], 1)  # one row down: under lead's layer
    assert order() == [ids[1], ids[2], ids[0], ids[3]], order()
    win.move_layers([ids[3]], 4)  # lead's layer: not ours to move
    assert order() == [ids[1], ids[2], ids[0], ids[3]]
    tree.clearSelection()
    row(ids[1]).setSelected(True)
    m = tree.build_menu()
    assert [a.text() for a in m.actions()][:2] == ["Move up", "Move down"]
    m.deleteLater()
    tree.clearSelection()
    win.undo(); win.undo()
    assert order() == ids, "undo puts them back"
    win.redo()
    assert order() == [ids[1], ids[2], ids[3], ids[0]]
    win.save()
    reopened = sorted(Playlist.live(Playlist.open(path).item(win.cur)["layers"]),
                      key=lambda r: r.get("order", r["created"]))
    assert [r["id"] for r in reopened] == order(), "order is saved"
    win.undo()
    assert order() == ids
    # a real drop: drag dana's bottom layer (last row) onto the top half of the first row
    from PySide6.QtCore import QMimeData, QPointF as QPF
    from PySide6.QtGui import QDropEvent
    tree.clearSelection()
    row(ids[0]).setSelected(True)
    first = tree.visualItemRect(rows(tree)[0])
    at = QPF(first.center().x(), first.top() + 2)
    drop = QDropEvent(at, Qt.DropAction.MoveAction, QMimeData(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    tree.dropEvent(drop)
    pump(0.05)
    assert order() == [ids[1], ids[2], ids[3], ids[0]], ("dropped on top", order())
    assert tree.topLevelItemCount() == 4, "no rows nested or lost"
    win.undo()
    assert order() == ids

    # right-click menu has a solid background (it used to inherit the inspector's transparency)
    from PySide6.QtGui import QColor
    m = tree.build_menu()
    m.adjustSize()
    m.show()
    pump(0.05)
    shot = m.grab().toImage()
    bg = QColor(shot.pixel(shot.width() - 6, shot.height() // 2))
    m.close()
    assert bg.alpha() == 255 and bg.name() == "#1a1d24", f"menu background {bg.name()} alpha {bg.alpha()}"

    # deleting your own comment through the comments tree
    ct = win.comment_tree
    mine = top(ct, "dana").child(0)
    ct.clearSelection()
    mine.setSelected(True)
    ct.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Delete, Qt.KeyboardModifier.NoModifier))
    pump(0.05)
    assert len(Playlist.live(win._item()["comments"])) == 1
    win.undo()
    assert len(Playlist.live(win._item()["comments"])) == 2

    # the eraser erases pixels from your selected layer only
    store = win.store
    lead_rec, arrow_rec = win._item()["layers"][ids[3]], win._item()["layers"][ids[2]]
    alpha = lambda rec, x, y: store.get(rec, w, h).pixelColor(x, y).alpha()
    win.pick_layer(ids[2])
    win.set_tool("eraser")
    assert alpha(lead_rec, 1650, 775) > 0
    drag(win, [(1640, 775, 1), (1660, 775, 1)])  # over lead's ellipse edge
    assert alpha(lead_rec, 1650, 775) > 0, "lead's ellipse survives dana's eraser"
    assert alpha(arrow_rec, 1050, 350) > 200
    drag(win, [(1000, 300, 1), (1100, 400, 1)])  # across dana's arrow
    assert alpha(arrow_rec, 1050, 350) == 0, "dana's arrow erased where the eraser went"
    assert alpha(arrow_rec, 920, 220) > 200, "and kept elsewhere"
    assert len(Playlist.live(win._item()["layers"])) == 4, "erasing doesn't delete layers"
    win.undo()
    assert alpha(arrow_rec, 1050, 350) > 200, "undo restores the pixels"
    win.redo()
    assert alpha(arrow_rec, 1050, 350) == 0, "and redo erases them again"
    win.undo()

    # smudge moves the selected layer's paint only, never the footage
    c = win.canvas
    k = c._img_scale()
    px = lambda x, y: c.composite_image().pixelColor(int(x * k), int(y * k))
    win.set_tool("smudge")
    win.settings["opacity"] = 0.9
    before_bare = px(470, 100)
    drag(win, [(250 + i * 10, 100, 1) for i in range(30)])  # across the red/green bars, nothing painted there
    pump(0.1)
    assert px(470, 100).name() == before_bare.name(), "footage untouched by smudge"
    # a thick blue pen stroke on a new layer over the magenta bar, then smudge sideways out of it
    win.new_layer()
    win.set_tool("smudge")
    c._down(c.to_widget(1330, 200), 1, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    assert c.live is None and "smudge brush" in (c._toast or ""), "smudging an empty layer shows a reminder"
    win.grab().save(os.path.join(SHOTS, "2d_smudge_reminder.png"))
    c._up()
    win.set_tool("pen"); win.set_blend("normal"); win.color.set_hex("#0000ff", emit=True)
    win.settings["sizes"]["pen"] = 40
    win.settings["opacity"] = 1.0
    drag(win, [(1330, 140, 1), (1330, 260, 1)])
    pump(0.1)
    outside = px(1420, 200)
    win.set_tool("smudge")
    win.settings["opacity"] = 0.9
    live_px = None
    c._down(c.to_widget(1320, 200), 1, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    for i in range(1, 30):
        c._move(c.to_widget(1320 + i * 6, 200), 1, Qt.KeyboardModifier.NoModifier)
    live_px = px(1420, 200)
    c._up()
    pump(0.2)
    after = px(1420, 200)
    assert after.red() < outside.red() - 40, f"blue paint dragged across the magenta: {outside.name()} -> {after.name()}"
    assert abs(after.red() - live_px.red()) < 40, f"the baked smudge matches the live one: {live_px.name()} vs {after.name()}"
    assert len(Playlist.live(win._item()["layers"])) == 5, "a smudge makes no layer of its own"
    win.grab().save(os.path.join(SHOTS, "2c_smudge.png"))
    for _ in range(4):  # smudge, pen, new layer, the smudge over bare footage
        win.undo()
    assert len(Playlist.live(win._item()["layers"])) == 4
    win.settings["opacity"] = 0.8
    win.set_tool("brush")

    # many strokes on one layer: drawing cost doesn't grow with the stroke count
    win.goto(30)
    assert wait_for(lambda: win.canvas.frame_index == 30 and win.player.image(30) is not None)
    win.set_tool("ellipse")
    drag(win, [(500, 500, 1), (501, 501, 1)])  # a click, too small to be a shape
    assert 30 not in win.all_by_frame and not win.undo_stack[-1:] == [], "the layer it started is dropped too"
    assert all(r["frame"] != 30 for r in win._item()["layers"].values())
    win.set_tool("brush")
    times = []
    for n in range(80):
        t = time.perf_counter()
        drag(win, [(200 + (n * 37) % 1400 + 200 * math.cos(i / 8), 300 + (n * 53) % 500 + 100 * math.sin(i / 8), 1)
                   for i in range(30)])
        win.canvas.composite_image()
        times.append(time.perf_counter() - t)
    assert len(win.all_by_frame[30]) == 1, "80 strokes, one layer"
    early, late = sum(times[5:15]) / 10, sum(times[-10:]) / 10
    print(f"stroke incl. 30 moves: {early * 1000:.0f} ms early, {late * 1000:.0f} ms after 80 strokes")
    assert late < early * 2 + 0.02, "no slowdown as strokes pile up"
    t = time.perf_counter()
    win.undo(); win.canvas.composite_image()
    print(f"undo with 80 strokes: {(time.perf_counter() - t) * 1000:.0f} ms")
    win.goto(12)
    pump(0.2)

    # eyedropper readout
    win.set_tool("picker")
    c = win.canvas
    c._mouse = c.to_widget(500, 500)
    c._move(c._mouse, 1, Qt.KeyboardModifier.NoModifier)
    pump(0.1)
    win.grab().save(os.path.join(SHOTS, "3_eyedropper.png"))
    assert c._pick is not None
    win.set_tool("brush")

    # save, then a second machine adds a note and the window picks it up
    win.save()
    other = Playlist.open(path)
    oid = win.cur
    other.put_record(oid, "comments", {"id": "x1", "frame": 40, "author": "sam", "created": time.time(),
                                       "modified": time.time(), "deleted": False, "text": "From another machine."})
    time.sleep(0.02)
    other.save()
    win._poll()
    assert "x1" in win._item()["comments"], "poll merged sam's comment"

    # playback advances
    win.goto(0)
    pump(0.3)
    win.player.play()
    pump(1.2)
    win.player.pause()
    played = win.player.frame
    assert played > 10, f"playback advanced to {played}"

    # 4K ProRes 4444
    win.open_item(clips["shot020_v001_4k4444"]["id"])
    assert wait_for(lambda: win.player.image(0) is not None, 8), "4K frame decoded"
    t = time.time()
    win.player.play()
    pump(1.0)
    win.player.pause()
    print(f"4K 4444 playback reached frame {win.player.frame} in {time.time() - t:.1f}s")
    win.grab().save(os.path.join(SHOTS, "4_4k.png"))

    # missing footage + relink by moving a clip
    moved = os.path.join(pdir, "moved")
    os.makedirs(moved)
    shutil.copy(os.path.join(FOOT, "edit_ref.mp4"), moved)
    third = clips["edit_ref"]
    third["media"] = {"relative": "nope/edit_ref.mp4", "absolute": "/Volumes/gone/edit_ref.mp4", "filename": "edit_ref.mp4"}
    win._resolve_all()
    win.cur = None
    win.open_item(third["id"])
    win._refresh_playlist()
    pump(0.2)
    win.grab().save(os.path.join(SHOTS, "5_missing.png"))
    win.pl.relink(third["id"], os.path.join(moved, "edit_ref.mp4"))
    win._resolve_all()
    assert win.resolved[third["id"]], "relinked"
    win.save()
    reopened = Playlist.open(path)
    assert reopened.item(third["id"])["media"]["relative"] == "moved/edit_ref.mp4"
    print("size of playlist file:", os.path.getsize(path), "bytes")
    # quitting with unsaved changes asks first
    win.add_comment("Unsaved note")
    assert win.dirty
    win._ask_save = lambda: "cancel"
    win.close()
    pump(0.1)
    assert win.isVisible(), "Cancel keeps the window open"
    win._ask_save = lambda: "save"
    win.close()
    pump(0.1)
    assert not win.isVisible(), "Save closes"
    assert any(c["text"] == "Unsaved note" for c in Playlist.live(Playlist.open(path).item(win.cur)["comments"])), "and saves"

    # a version-1 playlist (one record per stroke) converts to layers when opened
    import json
    v1 = os.path.join(pdir, "Old review.bsplaylist")
    clip = os.path.join(FOOT, "shot010_v003.mov")
    t0 = time.time()

    def old_stroke(i, author, blend, kind="brush", frame=5):
        return {"id": f"s{i}", "frame": frame, "author": author, "created": t0 + i, "modified": t0 + i, "deleted": False,
                "kind": kind, "color": "#ff0000", "size": 60, "opacity": 0.8, "blend": blend, "pressure": False,
                "fill": False, "pts": [[300 + 20 * j, 300, 1] for j in range(20)]}

    olds = [old_stroke(0, "dana", "multiply"), old_stroke(1, "dana", "multiply"), old_stroke(2, "dana", "smudge", "smudge"),
            old_stroke(3, "lead", "screen"), old_stroke(4, "dana", "multiply"), old_stroke(5, "dana", "normal", frame=9)]
    info = clips["shot010_v003"]["info"]
    data = {"format": "blendsketch-playlist", "version": 1, "id": "old", "created": t0, "created_by": "dana",
            "name": {"value": "Old review", "modified": t0}, "order": {"value": ["i1"], "modified": t0},
            "items": {"i1": {"id": "i1", "label": "shot010", "added_by": "dana", "created": t0, "modified": t0,
                             "deleted": False, "media": {"relative": os.path.relpath(clip, pdir), "absolute": clip,
                                                         "filename": "shot010_v003.mov"},
                             "info": info, "strokes": {s["id"]: s for s in olds}, "comments": {}}}}
    with open(v1, "w") as f:
        json.dump(data, f)
    win._load_playlist(Playlist.open(v1))
    item = win._item()
    made = sorted(Playlist.live(item["layers"]), key=lambda r: (r["frame"], r["created"]))
    assert [(r["frame"], r["author"], r["blend"]) for r in made] == [
        (5, "dana", "multiply"), (5, "lead", "screen"), (5, "dana", "multiply"), (9, "dana", "normal")], made
    assert all(r["png"] for r in made) and not Playlist.live(item["strokes"]), "strokes baked and tombstoned"
    assert win.dirty, "converting asks to be saved"
    win.save()
    assert Playlist.open(v1).data["version"] == 2
    win.dirty = False

    # comments on a ShotGrid Version can be sent as notes to a department's artist (ShotGrid stubbed)
    from blendsketch import skd
    sent = []
    tasks = {"version": 77, "code": "A_140_v025_lighting", "entity": "A_140", "default": 2, "tasks": [
        {"id": 1, "name": "Final Animation", "step": "Animation", "assignees": ["Helen Seaman"], "status": "apr"},
        {"id": 2, "name": "Final Lighting", "step": "Lighting", "assignees": ["Shinnae Lee"], "status": "rfr"}],
        "asset_steps": ["Modeling", "Rigging", "Shading"]}
    skd.fetch_tasks = lambda vid: tasks
    shot = {"version": 77, "entity": "A_140", "statuses": [["opn", "Open"], ["clsd", "Closed"]], "notes": [
        {"id": 50, "subject": "Note from Editorial", "content": "Better contact on the toss", "author": "Hailey Wills",
         "created": "2026-11-20T15:06:06-07:00", "to": ["Helen Seaman"], "status": "opn", "priority": "2", "step": "",
         "task": "", "versions": []}]}
    skd.fetch_shot_notes = lambda vid: shot
    statuses = []
    skd.set_note_status = lambda vid, nid, st: statuses.append((vid, nid, st)) or {"id": nid, "status": st}
    sent_playlists = []
    skd.send_note = lambda *a, playlist=None: sent.append(a) or sent_playlists.append(playlist) or {"id": 900, "step": "Animation", "task": "Final Animation",
                                                  "to": ["Helen Seaman"], "priority": a[5], "kickback": a[1][0]["kickback"]}
    iid = win.cur
    win.pl.item(iid)["sg"] = {"version_id": 77, "code": "A_140_v025_lighting", "shot": "A_140", "artist": "Shinnae Lee"}
    win.cur = None
    win.open_item(iid)
    cb = win.compose
    assert wait_for(lambda: cb.dept.count() == 7), "departments load, then a separator and the asset departments"
    assert cb.dept.currentText() == "Lighting — Shinnae Lee", "the Version's own department is picked"
    sn = win.shot_notes_panel
    assert wait_for(lambda: 50 in sn.cards), "the shot's ShotGrid notes load"
    card = sn.cards[50]
    card.status.setCurrentIndex(1)
    card.statusChosen.emit(50, "clsd")
    assert wait_for(lambda: statuses == [(77, 50, "clsd")]) and shot["notes"][0]["status"] == "clsd"
    # editing a note: ShotGrid decides (stubbed); a refusal keeps the editor open with the text
    edits = []
    from PySide6.QtWidgets import QMessageBox as _MB
    warned = []
    _MB.warning = lambda *a: warned.append(a[2])

    def refuse(*a):
        raise skd.SKDError("ShotGrid: ShotGrid doesn't let Dana edit this note.")
    skd.edit_note = refuse
    card.start_edit()
    assert card.editor is not None and card.edit_text.toPlainText() == "Better contact on the toss"
    win.show()
    pump(0.3)
    card_h = card.layout().totalHeightForWidth(sn.width())
    assert card_h >= card.editor.sizeHint().height() + card.text.sizeHint().height() and sn.height() >= card_h, \
        "the panel grows to fit the editor, not squashing it"
    sn.grab().save(os.path.join(SHOTS, "9_edit_note.png"))
    card.edit_text.setPlainText("Better contact on the toss, frames 10-14")
    card._save()
    assert wait_for(lambda: warned) and "doesn't let" in warned[0]
    card = sn.cards[50]
    assert card.editor is not None and card.edit_save.isEnabled(), "still editing after a refusal"
    skd.edit_note = lambda vid, nid, text, prio, was: edits.append((vid, nid, text, prio, was)) or {
        "id": nid, "content": text, "priority": prio}
    card._save()
    assert wait_for(lambda: edits) and edits[0] == (77, 50, "Better contact on the toss, frames 10-14", "2",
                                                    "Better contact on the toss"), edits
    assert wait_for(lambda: sn.cards.get(50) is not card) and sn.cards[50].editor is None
    assert shot["notes"][0]["content"] == "Better contact on the toss, frames 10-14"
    # the priority is picked on the card and saved straight away, keeping the text
    card = sn.cards[50]
    assert card.priority.currentData() == "2"
    card.priority.setCurrentIndex(card.priority.findData("1"))
    card.priorityChosen.emit(50, "1")
    assert wait_for(lambda: len(edits) == 2) and edits[1] == (77, 50, "Better contact on the toss, frames 10-14", "1",
                                                              "Better contact on the toss, frames 10-14"), edits
    assert shot["notes"][0]["priority"] == "1"
    skd.edit_note = refuse
    warned.clear()
    card.priority.setCurrentIndex(card.priority.findData("cb"))
    card.priorityChosen.emit(50, "cb")
    assert wait_for(lambda: warned) and card.priority.currentData() == "1" and shot["notes"][0]["priority"] == "1", \
        "a refused priority change is put back"
    sn.cards[50].start_edit()
    sn.cards[50].stop_edit()
    assert sn.cards[50].editor is None and sn.cards[50].text.isVisibleTo(sn.cards[50])
    assert cb.add.text() == "Send note" and cb.kickback.isEnabled()
    cb.dept.setCurrentIndex(cb.dept.findData(1))
    cb.set_priority("1")
    cb.kickback.setChecked(True)
    cb.text.setPlainText("Arc on the hand is popping")
    cb._submit()
    assert wait_for(lambda: not cb.sending), "sends in the background"
    assert sent == [(77, [{"task": 1, "kickback": True}], "Arc on the hand is popping", win.player.frame + 1,
                     prefs.author, "1")], sent
    assert sent_playlists == [win.pl.name], "the playlist is named in the note"
    c = next(c for c in Playlist.live(win._item()["comments"]) if c["text"] == "Arc on the hand is popping")
    assert c["sg_note"] == {"id": 900, "step": "Animation", "task": "Final Animation", "to": ["Helen Seaman"],
                            "priority": "1", "kickback": True}
    assert "ShotGrid note to Helen Seaman (Animation) · Priority 1 · Kickback" in win._comment_label(c)
    assert cb.text.toPlainText() == "" and not cb.kickback.isChecked(), "kickback is never sticky"
    # the sent note joins the shot's list (with a jump to its frame), so the frame list doesn't repeat it
    shot["notes"].insert(0, {"id": 900, "subject": "dana's Note on A_140", "content": "Arc on the hand is popping\n\n(frame 1 of A_140_v025_lighting, from BlendSketch)",
                             "author": "dana", "created": None, "to": ["Helen Seaman"], "status": "opn", "priority": "1",
                             "step": "Animation", "task": "Final Animation", "versions": [77]})
    win._load_shot_notes(force=True)
    assert wait_for(lambda: 900 in sn.cards)
    labels = [win.comment_tree.topLevelItem(i).child(k).data(0, RAW_ROLE) for i in range(win.comment_tree.topLevelItemCount())
              for k in range(win.comment_tree.topLevelItem(i).childCount())]
    assert "Arc on the hand is popping" not in " ".join(labels or [""]), labels
    pump(0.3)
    win.show()  # closed by the save tests above; layouts only run while it shows
    pump(0.5)
    win.grab().save(os.path.join(SHOTS, "6_sg_note.png"))

    def fail(*a, **kw):
        raise skd.SKDError("ShotGrid: Fault: no permission")
    skd.send_note = fail
    from PySide6.QtWidgets import QMessageBox
    QMessageBox.exec = lambda box: QMessageBox.StandardButton.Cancel
    n = len(Playlist.live(win._item()["comments"]))
    cb.text.setPlainText("This one fails")
    cb._submit()
    assert wait_for(lambda: not cb.sending)
    assert len(Playlist.live(win._item()["comments"])) == n and cb.text.toPlainText() == "This one fails", "kept to retry"
    # an asset department asks which asset: its group (the shot's own assets first), then the asset
    assets_asked = []
    assets = {"steps": ["Modeling", "Rigging", "Shading"], "assets": [
        {"id": 13001, "name": "Mailbox", "group": "Exterior", "type": "Set Piece", "tasks": [
            {"id": 70001, "name": "Shading", "step": "Shading", "assignees": ["Hanna Song"], "status": "wtg"}]},
        {"id": 13002, "name": "Fire Hydrant", "group": "Exterior", "type": "Set Piece", "tasks": [
            {"id": 70005, "name": "Shading", "step": "Shading", "assignees": [], "status": "wtg"}]},
        {"id": 13094, "name": "Mr. Yoon", "group": "Character", "type": "Character", "tasks": [
            {"id": 70006, "name": "Shading", "step": "Shading", "assignees": ["Payson Dolbin"], "status": "ip"}]}]}
    skd.fetch_assets = lambda: assets_asked.append(1) or assets
    skd.send_note = lambda *a, **kw: sent.append(a) or {"id": 901, "step": "Shading", "task": "Shading", "to": ["Hanna Song"],
                                                  "priority": a[5], "kickback": a[1][0]["kickback"], "asset": "Mailbox"}
    cb.dept.setCurrentIndex(cb.dept.findData("Shading"))
    assert cb.asset_row.isVisible()
    assert wait_for(lambda: cb.assets is not None) and assets_asked == [1]
    assert [cb.group.itemText(i) for i in range(cb.group.count())] == ["Character", "Exterior"]
    assert cb.asset.currentText() == "Mr. Yoon — Payson Dolbin"
    cb.group.setCurrentIndex(1)
    cb.rows[0].group_chosen()
    assert [cb.asset.itemText(i) for i in range(cb.asset.count())] == ["Mailbox — Hanna Song", "Fire Hydrant — nobody assigned"]
    assert cb.task() == 70001 and cb.add.text() == "Send note" and cb.kickback.isEnabled()
    cb.kickback.setChecked(True)
    cb.text.setPlainText("Mailbox paint is too saturated")
    pump(0.3)
    win.grab().save(os.path.join(SHOTS, "7_asset_note.png"))
    cb.grab().save(os.path.join(SHOTS, "7_asset_compose.png"))
    cb._submit()
    assert wait_for(lambda: not cb.sending)
    assert sent[-1][1] == [{"task": 70001, "kickback": True}], sent[-1]
    c = next(c for c in Playlist.live(win._item()["comments"]) if c["text"] == "Mailbox paint is too saturated")
    assert c["sg_note"]["asset"] == "Mailbox"
    assert "ShotGrid note to Hanna Song (Shading · Mailbox)" in win._comment_label(c)
    cb.dept.setCurrentIndex(cb.dept.findData("Modeling"))
    assert cb.group.itemText(0) == "No assets have a Modeling task" and cb.task() is None and not cb.add.isEnabled()
    assert assets_asked == [1], "assets are fetched once"
    win.dirty = False

    # one note to several departments: a shot department and an asset department, kickback on one
    skd.send_note = lambda *a, **kw: sent.append(a) or {"id": 902, "priority": a[5], "departments": [
        {"task": "Final Lighting", "step": "Lighting", "to": ["Shinnae Lee"], "kickback": False},
        {"task": "Shading", "step": "Shading", "to": ["Hanna Song"], "kickback": True, "asset": "Mailbox"}]}
    cb.dept.setCurrentIndex(cb.dept.findData(2))
    assert cb.more.isEnabled() and len(cb.rows) == 1
    cb.more.click()
    pump(0.1)  # a widget added to a showing window shows on the next event loop pass
    row2 = cb.rows[1]
    assert row2.dept.currentText() == "Choose a department…" and not cb.add.isEnabled(), "an unchosen row can't send"
    row2.dept.setCurrentIndex(row2.dept.findData("Shading"))
    assert row2.asset_row.isVisible() and row2.group.currentText() == "Exterior", "the group last chosen"
    row2.group.setCurrentIndex(row2.group.findText("Exterior"))
    row2.group_chosen()
    assert row2.task() == 70001, "the last asset chosen for Shading"
    row2.kickback.setChecked(True)
    assert cb.add.text() == "Send note to 2" and cb.add.isEnabled()
    cb.text.setPlainText("Light and paint both fight the mailbox")
    pump(0.3)
    cb.grab().save(os.path.join(SHOTS, "8_two_departments.png"))
    cb._submit()
    assert wait_for(lambda: not cb.sending)
    assert sent[-1][1] == [{"task": 2, "kickback": False}, {"task": 70001, "kickback": True}], sent[-1]
    c = next(c for c in Playlist.live(win._item()["comments"]) if c["text"] == "Light and paint both fight the mailbox")
    assert "ShotGrid note to Shinnae Lee (Lighting), Hanna Song (Shading · Mailbox, Kickback)" in win._comment_label(c)
    assert len(cb.rows) == 1, "the extra department clears after sending"
    cb.more.click()
    cb.rows[1].remove.click()
    pump(0.1)
    assert len(cb.rows) == 1
    cb.more.click()
    cb.dept.setCurrentIndex(0)
    assert len(cb.rows) == 1, "Comment only drops the other departments"
    win.dirty = False

    cb.dept.setCurrentIndex(0)
    assert not cb.asset_row.isVisible()
    assert cb.add.text() == "Add comment" and not cb.kickback.isEnabled()
    cb.text.setPlainText("This one fails")
    cb._submit()
    assert len(Playlist.live(win._item()["comments"])) == n + 3, "comment only doesn't touch ShotGrid"
    win.dirty = False

    # --- Refresh Playlist: Versions added to the ShotGrid playlist since it was opened come in
    from blendsketch.media import probe
    skd.REVIEW_DIR = tempfile.mkdtemp()
    skd.fetch_shot_notes = lambda vid: {"version": vid, "entity": "A_140", "statuses": [["opn", "Open"]], "notes": []}
    skd.fetch_tasks = lambda vid: {"version": vid, "code": "x", "entity": "A_140", "default": None, "tasks": [],
                                   "asset_steps": []}
    a_mov, b_mov = os.path.join(FOOT, "shot010_v003.mov"), os.path.join(FOOT, "edit_ref.mp4")

    def sg_version(vid, code, path):
        return {"id": vid, "code": code, "shot": "A_140", "artist": "Shinnae Lee", "task": "Lighting",
                "step": "Lighting", "paths": [path], "movie": None, "created": "2026-11-20T10:00:00"}
    v3, v1 = sg_version(103, "A_140_v003", a_mov), sg_version(101, "A_140_v001", b_mov)
    win._skd_loaded({"playlist": {"id": 4812, "code": "Dailies 11-30"}, "versions": [v3],
                     "media": {103: (a_mov, probe(a_mov))}, "skipped": []})
    assert win.pl.name == "Dailies 11-30" and [i["id"] for i in win.pl.items()] == ["sg103"]
    assert win.playlist_panel.refresh_btn.isVisibleTo(win.playlist_panel) and win.a_refresh.isEnabled()
    win.player.seek(7)
    pump(0.2)
    v4 = sg_version(104, "A_140_v004", b_mov)
    skd.prepare = lambda pid, report, cancelled: {"playlist": {"id": pid, "code": "Dailies 11-30"}, "versions": [v3, v4],
                                                  "media": {103: (a_mov, probe(a_mov)), 104: (b_mov, probe(b_mov))},
                                                  "skipped": []}
    win.refresh_skd_playlist()
    assert wait_for(lambda: len(win.pl.items()) == 2), "the new Version becomes a clip"
    assert [i["id"] for i in win.pl.items()] == ["sg103", "sg104"] and win.cur == "sg103", "you stay on your clip"
    assert win.player.frame == 7 and not win.dirty, "same frame, and the new clip list is saved for everyone"
    assert "A_140_v004" in win.status.currentMessage()
    win.refresh_skd_playlist()
    assert wait_for(lambda: "up to date" in win.status.currentMessage())

    # --- Compare Versions: another Version of the shot, wiped across the frame or side by side
    asked = []
    skd.fetch_entity_versions = lambda vid: asked.append(vid) or {
        "version": vid, "entity": "A_140", "entity_type": "Shot", "versions": [v4, v3, v1]}
    skd.prepare_compare = lambda v, report, cancelled: {"version": v, "path": v["paths"][0], "info": probe(v["paths"][0])}
    assert win.compare_btn.isEnabled()

    def compare_window():
        dlg = win._make_compare_dialog()
        dlg.show()
        return dlg

    def choose(dlg):
        dlg.accept()
        choice = dlg.choice
        dlg.close()
        win.compare_dialog = None
        dlg.deleteLater()
        win._compare_chosen(choice)
        return choice

    dlg = compare_window()
    assert dlg.key() == "this" and "Loading" in dlg.mine.message.text()
    assert wait_for(lambda: dlg.mine.list.count() == 2) and asked == [103]
    assert dlg.tabs.tabText(0) == "Versions of A_140" and dlg.tabs.count() == 3, "this shot, another shot, the playlist's clips"
    assert [dlg.mine.list.item(i).text().split("\n")[0] for i in range(2)] == ["A_140_v004", "A_140_v001"], "not the clip itself"
    assert not dlg.ok.isEnabled() and dlg.stop_btn.isHidden()
    dlg.mine.list.setCurrentRow(1)
    assert dlg.ok.isEnabled()
    pump(0.3)
    dlg.grab().save(os.path.join(SHOTS, "13_compare_window.png"))
    assert choose(dlg)["version"]["id"] == 101
    cv = win.canvas
    assert wait_for(lambda: win.compare and cv.compare_img is not None), "the compared version decodes"
    assert cv.compare_mode == "wipe" and cv.compare_labels == ("A_140_v003", "A_140_v001") and win.compare_btn.isChecked()
    win.show()
    pump(0.4)
    cv.grab().save(os.path.join(SHOTS, "10_compare_wipe.png"))
    # dragging the wipe line moves it and draws nothing
    layers_before = len(Playlist.live(win._item().get("layers", {})))
    x, y = cv._wipe_x(), cv._frame_rect().center().y()
    cv._down(QPointF(x, y), 1.0, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    cv._move(QPointF(cv._frame_rect().left() + cv._frame_rect().width() * 0.25, y), 1.0, Qt.KeyboardModifier.NoModifier)
    cv._up()
    assert abs(cv.wipe - 0.25) < 0.02 and cv.live is None
    pump(0.2)
    assert len(Playlist.live(win._item().get("layers", {}))) == layers_before
    # it follows the playhead
    win.step(5)
    assert wait_for(lambda: win.comparer.cache.has((win.comparer.index(win.player.frame), win.comparer.size)))
    win.set_compare_mode("side")
    pump(0.4)
    assert cv._frame_rect().right() <= cv.width() / 2 and cv._compare_rect().left() >= cv.width() / 2
    cv.grab().save(os.path.join(SHOTS, "11_compare_side.png"))
    # drawing still goes on the current version, in the left half
    drag(win, [(200 + i * 40, 400) for i in range(10)])
    assert len(Playlist.live(win._item().get("layers", {}))) == layers_before + 1
    win.player.play()
    pump(0.5)
    win.player.pause()
    assert cv.compare_img is not None
    # another clip ends the comparison
    win.open_item("sg104")
    assert win.compare is None and cv.compare_mode is None and not win.comparer.decoder and not win.compare_btn.isChecked()
    win.dirty = False

    # --- comparing with another shot's Version, from the compare window's Another Shot tab
    skd.fetch_shots = lambda: [{"id": 7841, "code": "A_140", "sequence": "A", "status": "ip"},
                               {"id": 7900, "code": "B_010", "sequence": "B", "status": "ip"}]
    b2 = dict(sg_version(201, "B_010_v002", a_mov), shot="B_010")
    skd.fetch_shot_versions = lambda sid: {"shot": {"id": sid, "code": "B_010"}, "versions": [b2]}
    dlg = compare_window()
    dlg.tabs.setCurrentIndex(1)
    assert dlg.key() == "other" and wait_for(lambda: dlg.finder.tree.topLevelItemCount() == 2), "the shots load"
    dlg.finder.find.setText("b_0")
    dlg.finder.tree.setCurrentItem(dlg.finder.tree.topLevelItem(1).child(0))
    assert dlg.other_name.text() == "B_010" and wait_for(lambda: dlg.theirs.list.count() == 1)
    dlg.theirs.list.setCurrentRow(0)
    pump(0.3)
    dlg.grab().save(os.path.join(SHOTS, "14_compare_another_shot.png"))
    assert choose(dlg)["version"]["id"] == 201
    assert wait_for(lambda: win.compare and win.compare["vid"] == 201 and cv.compare_img is not None)
    assert cv.compare_labels == ("A_140_v004", "B_010_v002") and win.compare_btn.isChecked()
    # it opens where you left it, with what you're comparing selected, and can stop comparing
    dlg = compare_window()
    assert dlg.key() == "other" and dlg.shot["id"] == 7900 and dlg.theirs.selected()["id"] == 201
    side = next(b for b in dlg.modes.buttons() if b.text() == "Side by Side")
    side.setChecked(True)
    assert win.compare_mode == "side" and cv.compare_mode == "side", "the mode changes straight away"
    assert not dlg.stop_btn.isHidden()
    dlg.stop_btn.click()
    win.compare_dialog = None
    assert win.compare is None and cv.compare_mode is None
    win.set_compare_mode("wipe")

    # --- the Shots tab: any shot's Versions and notes, apart from the playlist
    playlist, playlist_clip = win.pl, win.cur
    win.player.seek(9)
    pump(0.2)
    skd.fetch_shots = lambda: [{"id": 7841, "code": "A_140", "sequence": "A", "status": "ip"},
                               {"id": 7900, "code": "B_010", "sequence": "B", "status": "ip"}]
    asked_versions = []
    skd.fetch_shot_versions = lambda sid: asked_versions.append(sid) or {"shot": {"id": sid, "code": "A_140"},
                                                                         "versions": [v4, v3, v1]}
    win.show_tab("shots")
    assert win.tab == "shots" and win.pl is None and win.cur is None and "Pick a shot" in win.canvas.message
    assert not win.a_add.isEnabled() and not win.a_refresh.isEnabled()
    sp = win.shots_panel
    assert wait_for(lambda: win.shots is not None) and sp.tree.topLevelItemCount() == 2
    sp.find.setText("b_0")
    assert sp.tree.topLevelItem(0).isHidden() and not sp.tree.topLevelItem(1).isHidden(), "finding a shot by name"
    sp.find.clear()
    sp.tree.setCurrentItem(sp.tree.topLevelItem(0).child(0))  # A_140
    shot_file = skd.shot_notes_path(7841)
    assert win.shot["id"] == 7841 and win.pl.name == "A_140" and prefs.skd_shot == 7841
    assert not os.path.exists(shot_file), "browsing a shot writes nothing"
    assert wait_for(lambda: sp.list.count() == 3) and asked_versions == [7841]
    assert sp.list.item(0).text().startswith("A_140_v004\nLighting · Shinnae Lee")
    sp.list.setCurrentRow(1)  # A_140_v003
    assert wait_for(lambda: win.cur == "sg103" and win.player.info), "picking a Version opens it"
    assert os.path.exists(shot_file) and Playlist.open(shot_file).item("sg103"), "its clip is saved for everyone"
    assert skd.sg_shot_id(win.pl) == 7841 and not win.dirty and win.windowTitle().startswith("A_140 (shot)")
    assert win._version_id() == 103 and wait_for(lambda: win.shot_notes_panel.title.text().startswith("ShotGrid notes"))
    win.goto(4)
    assert wait_for(lambda: win.player.image(4) is not None and win.canvas.frame_img is not None)
    win.set_tool("pen")
    drag(win, [(400 + i * 30, 300) for i in range(12)])
    assert len(Playlist.live(win._item()["layers"])) == 1 and win.dirty
    pump(0.3)
    win.grab().save(os.path.join(SHOTS, "12_shots_tab.png"))
    # a note sent from the Shots tab names no playlist
    shots_sent = []
    skd.send_note = lambda *a, playlist=None: shots_sent.append((a, playlist)) or {
        "id": 950, "step": "Lighting", "task": "Lighting", "to": ["Shinnae Lee"], "kickback": False, "priority": "2"}
    win.add_comment("Warmer key on her face.", {"departments": [{"task": 1, "kickback": False}], "priority": "2"})
    assert wait_for(lambda: len(Playlist.live(win._item()["comments"])) == 1)
    assert shots_sent[0][1] == "" and shots_sent[0][0][0] == 103
    assert "1 note" not in sp.list.item(1).text() and "2 notes" in sp.list.item(1).text()

    # back to the playlist: its own clip, frame and file; the shot's drawing stays with the shot
    win.show_tab("playlist")
    assert win.tab == "playlist" and win.pl is playlist and win.cur == playlist_clip and win.stack.currentWidget() is win.canvas
    assert wait_for(lambda: win.player.frame == 9), "you're back on your frame"
    assert not win.dirty and win._other["dirty"], "each tab knows its own unsaved changes"
    assert not any(c["text"].startswith("Warmer") for it in playlist.items() for c in it["comments"].values())
    assert win.windowTitle().startswith("Dailies 11-30") and win.a_refresh.isEnabled()
    win.undo()  # the playlist's undo history, not the shot's
    assert win._other["pl"].item("sg103")["comments"] and len(Playlist.live(win._other["pl"].item("sg103")["layers"])) == 1
    win.redo()
    win.dirty = False
    win.show_tab("shots")
    assert win.cur == "sg103" and wait_for(lambda: win.player.frame == 4) and sp.list.currentRow() == 1
    win.undo()
    assert len(Playlist.live(win._item()["comments"])) == 0, "the Shots tab's own undo"
    win.redo()
    # Down/Up step through the shot's Versions
    win.step_clip(1)
    assert wait_for(lambda: win.cur == "sg101"), "the next Version down the list"
    win.step_clip(-1)
    assert wait_for(lambda: win.cur == "sg103")
    # quitting asks about each tab's unsaved changes
    asked = []
    win._ask_save = lambda: asked.append(win.tab) or "discard"
    win.show_tab("playlist")
    win.dirty = True
    win.show_tab("shots")
    assert not win.dirty, "opening A_140_v001 (new to the shot's file) saved the file, drawing and all"
    win.dirty = True
    assert win.maybe_save_all() and sorted(asked) == ["playlist", "shots"]
    # opening a playlist from the Shots tab goes to the playlist tab
    win.show_tab("shots")
    win.open_playlist(playlist.path)
    assert win.tab == "playlist" and win.side_tabs.currentWidget() is win.playlist_panel and win._other["pl"] is not None
    win.dirty = False
    win._other["dirty"] = False
    print("ALL OK")


if __name__ == "__main__":
    main()
