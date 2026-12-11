"""Side panels: playlist, authors, this frame, comments, preferences."""

from __future__ import annotations

import datetime as dt

from PySide6.QtCore import QItemSelectionModel, QObject, QRunnable, QSize, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox,
    QHeaderView, QSplitter, QStyle, QStyleOptionViewItem, QToolButton, QTreeWidget, QTreeWidgetItem, QMenu, QVBoxLayout, QWidget,
)

from . import skd
from .colors import author_color
from .icons import icon
from .strokes import BLENDS

THUMB = QSize(80, 45)


def fmt_time(t: float) -> str:
    d = dt.datetime.fromtimestamp(t)
    today = dt.date.today()
    if d.date() == today:
        return d.strftime("%H:%M")
    return d.strftime("%b %d %H:%M").replace(" 0", " ")


# ---------------------------------------------------------------- thumbnails

class _ThumbSignals(QObject):
    done = Signal(str, QImage)


class _ThumbJob(QRunnable):
    def __init__(self, path, frames, signals):
        super().__init__()
        self.path, self.frames, self.signals = path, frames, signals

    def run(self):
        from .media import VideoReader, frame_to_qimage
        try:
            r = VideoReader(self.path)
            f = r.read(max(0, int(self.frames * 0.1)))
            img = frame_to_qimage(f, THUMB.width() * 2, THUMB.height() * 2) if f is not None else QImage()
            r.close()
        except Exception:
            img = QImage()
        self.signals.done.emit(self.path, img)


class Thumbs(QObject):
    """Thumbnails of footage, made off the UI thread once per path. `ready` fires as each arrives."""

    ready = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.images: dict[str, QImage] = {}
        self._pending: set[str] = set()
        self._signals = _ThumbSignals()
        self._signals.done.connect(self._done)

    def apply(self, it: QListWidgetItem, path: str | None, frames: int):
        """Give a list row its footage's thumbnail, or start making one."""
        if not path:
            return
        img = self.images.get(path)
        if img is not None:
            if not img.isNull():
                it.setIcon(QIcon(QPixmap.fromImage(img)))
        elif path not in self._pending:
            self._pending.add(path)
            QThreadPool.globalInstance().start(_ThumbJob(path, frames, self._signals))

    def _done(self, path, img):
        self._pending.discard(path)
        img.setDevicePixelRatio(2)
        self.images[path] = img
        self.ready.emit()


class PlaylistPanel(QWidget):
    itemSelected = Signal(str)
    addRequested = Signal()
    removeRequested = Signal(str)
    relinkRequested = Signal(str)
    renameRequested = Signal(str)
    filesDropped = Signal(list)
    thumbReady = Signal()
    refreshRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)
        head = QHBoxLayout()
        self.name = QLineEdit()
        self.name.setObjectName("PlaylistName")
        self.name.setPlaceholderText("Playlist name")
        self.name.editingFinished.connect(lambda: self.renameRequested.emit(self.name.text().strip()))
        head.addWidget(self.name, 1)
        self.refresh_btn = QToolButton()
        self.refresh_btn.setIcon(icon("refresh"))
        self.refresh_btn.setToolTip("Refresh from ShotGrid: bring in Versions added to the playlist since you opened it "
                                    "(⌘/Ctrl+Shift+R)")
        self.refresh_btn.clicked.connect(self.refreshRequested)
        self.refresh_btn.hide()
        head.addWidget(self.refresh_btn)
        lay.addLayout(head)
        self.path_label = QLabel()
        self.path_label.setObjectName("Muted")
        self.path_label.setWordWrap(True)
        lay.addWidget(self.path_label)
        self.list = QListWidget()
        self.list.setObjectName("PlaylistList")
        self.list.setIconSize(THUMB)
        self.list.setSpacing(2)
        self.list.setWordWrap(True)
        self.list.currentItemChanged.connect(self._current)
        self.list.itemDoubleClicked.connect(self._double)
        lay.addWidget(self.list, 1)
        btns = QHBoxLayout()
        self.add_btn = QPushButton(icon("plus"), "Add media")
        self.add_btn.clicked.connect(self.addRequested)
        self.relink_btn = QToolButton()
        self.relink_btn.setIcon(icon("link"))
        self.relink_btn.setToolTip("Relink footage")
        self.relink_btn.clicked.connect(lambda: self._with_current(self.relinkRequested))
        self.remove_btn = QToolButton()
        self.remove_btn.setIcon(icon("minus"))
        self.remove_btn.setToolTip("Remove from playlist")
        self.remove_btn.clicked.connect(lambda: self._with_current(self.removeRequested))
        btns.addWidget(self.add_btn, 1)
        btns.addWidget(self.relink_btn)
        btns.addWidget(self.remove_btn)
        lay.addLayout(btns)
        self.setAcceptDrops(True)
        self.thumbs = Thumbs(self)
        self.thumbs.ready.connect(self.thumbReady)
        self._building = False

    def _with_current(self, sig):
        it = self.list.currentItem()
        if it:
            sig.emit(it.data(Qt.ItemDataRole.UserRole))

    def _current(self, cur, prev):
        if cur and not self._building:
            self.itemSelected.emit(cur.data(Qt.ItemDataRole.UserRole))

    def _double(self, it):
        if it.data(Qt.ItemDataRole.UserRole + 1):  # missing
            self.relinkRequested.emit(it.data(Qt.ItemDataRole.UserRole))

    def set_items(self, rows: list[dict], current: str | None):
        """rows: id, label, detail, missing, path, frames, notes"""
        self._building = True
        self.list.clear()
        for r in rows:
            it = QListWidgetItem()
            note = f" · {r['notes']} note{'s' if r['notes'] != 1 else ''}" if r["notes"] else ""
            if r["missing"]:
                it.setText(f"{r['label']}\nMissing: double-click to relink")
                it.setForeground(QColor("#ef6464"))
            else:
                it.setText(f"{r['label']}\n{r['detail']}{note}")
            it.setData(Qt.ItemDataRole.UserRole, r["id"])
            it.setData(Qt.ItemDataRole.UserRole + 1, r["missing"])
            it.setSizeHint(QSize(0, THUMB.height() + 16))
            self.thumbs.apply(it, r["path"], r["frames"])
            self.list.addItem(it)
            if r["id"] == current:
                self.list.setCurrentItem(it)
        self._building = False

    def set_playlist(self, name: str, path: str, from_shotgrid: bool = False):
        self.refresh_btn.setVisible(from_shotgrid)
        self.name.setText(name)
        self.path_label.setText(path)
        self.path_label.setToolTip(path)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.filesDropped.emit(paths)


class ShotFinder(QWidget):
    """The project's shots by sequence, with a box to find one by name."""

    shotChosen = Signal(dict)       # {id, code, sequence}
    refreshRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        head = QHBoxLayout()
        self.find = QLineEdit()
        self.find.setPlaceholderText("Find a shot")
        self.find.setClearButtonEnabled(True)
        self.find.textChanged.connect(self._filter)
        head.addWidget(self.find, 1)
        self.refresh = QToolButton()
        self.refresh.setIcon(icon("refresh"))
        self.refresh.setToolTip("Load the shots from ShotGrid again")
        self.refresh.clicked.connect(self.refreshRequested)
        head.addWidget(self.refresh)
        lay.addLayout(head)
        self.message = QLabel("")
        self.message.setObjectName("Muted")
        self.message.setWordWrap(True)
        lay.addWidget(self.message)
        self.tree = QTreeWidget()
        self.tree.setObjectName("ShotTree")
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(14)
        self.tree.currentItemChanged.connect(self._current)
        lay.addWidget(self.tree, 1)
        self.shots: list[dict] = []
        self._building = False
        self.set_shots(None)

    def set_shots(self, rows: list[dict] | None, message: str = "", current: int | None = None):
        """rows: fetch_shots()'s answer, by sequence; None shows message instead."""
        self.shots = rows or []
        self._building = True
        self.tree.clear()
        groups: dict[str, QTreeWidgetItem] = {}
        for r in self.shots:
            seq = r["sequence"] or "No sequence"
            g = groups.get(seq)
            if g is None:
                g = groups[seq] = QTreeWidgetItem([seq])
                g.setFlags(Qt.ItemFlag.ItemIsEnabled)
                g.setForeground(0, QColor("#8c93a3"))
                self.tree.addTopLevelItem(g)
            it = QTreeWidgetItem([r["code"]])
            it.setData(0, Qt.ItemDataRole.UserRole, r)
            g.addChild(it)
            if r["id"] == current:
                g.setExpanded(True)
                self.tree.setCurrentItem(it)
        self._building = False
        if rows is not None and not rows:
            message = "There are no shots in ShotGrid."
        self.message.setText(message)
        self.message.setVisible(bool(message))
        self._filter(self.find.text())
        cur = self.tree.currentItem()
        if cur is not None:
            self.tree.scrollToItem(cur)

    def _filter(self, text: str):
        """Show the shots whose name or sequence has the text; a search opens every group."""
        text = text.strip().lower()
        for i in range(self.tree.topLevelItemCount()):
            g = self.tree.topLevelItem(i)
            seq_hit = text in g.text(0).lower()
            shown = 0
            for k in range(g.childCount()):
                it = g.child(k)
                hit = not text or seq_hit or text in it.text(0).lower()
                it.setHidden(not hit)
                shown += hit
            g.setHidden(shown == 0)
            if text:
                g.setExpanded(True)

    def _current(self, cur, prev):
        if self._building or cur is None:
            return
        r = cur.data(0, Qt.ItemDataRole.UserRole)
        if r:
            self.shotChosen.emit(r)

    def select_shot(self, shot_id: int | None):
        """Select a shot's row without saying it was chosen."""
        for i in range(self.tree.topLevelItemCount()):
            g = self.tree.topLevelItem(i)
            for k in range(g.childCount()):
                it = g.child(k)
                if (it.data(0, Qt.ItemDataRole.UserRole) or {}).get("id") == shot_id:
                    self._building = True
                    g.setExpanded(True)
                    self.tree.setCurrentItem(it)
                    self._building = False
                    self.tree.scrollToItem(it)
                    return


class VersionList(QWidget):
    """A shot's Versions, newest first, each with its department, artist and date, and a
    department filter when there are several."""

    chosen = Signal(dict)       # a Version was selected
    activated = Signal(dict)    # a Version was double-clicked (or Enter)
    ALL = "All departments"

    def __init__(self, empty: str = "No Versions of this shot in ShotGrid yet.", parent=None):
        super().__init__(parent)
        self.empty = empty
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.dept = QComboBox()
        self.dept.setToolTip("Show the Versions of one department")
        self.dept.currentIndexChanged.connect(lambda _: self._fill())
        lay.addWidget(self.dept)
        self.message = QLabel("")
        self.message.setObjectName("Muted")
        self.message.setWordWrap(True)
        lay.addWidget(self.message)
        self.list = QListWidget()
        self.list.setObjectName("PlaylistList")
        self.list.setIconSize(THUMB)
        self.list.setSpacing(2)
        self.list.setWordWrap(True)
        self.list.currentItemChanged.connect(self._current)
        self.list.itemActivated.connect(lambda it: self.activated.emit(it.data(Qt.ItemDataRole.UserRole)))
        lay.addWidget(self.list, 1)
        self.thumbs = Thumbs(self)
        self.versions: list[dict] = []
        self.extra: dict[int, dict] = {}   # version id -> {"path", "frames", "notes"} for Versions with notes here
        self.current: int | None = None
        self._building = False
        self.set_versions(None)

    def set_versions(self, versions: list[dict] | None, message: str = ""):
        """A shot's Versions, newest first (fetch_shot_versions()'s), or None with why there are none."""
        self.versions = versions or []
        keep = self.dept.currentText()
        steps = skd.version_steps(self.versions)
        self.dept.blockSignals(True)
        self.dept.clear()
        self.dept.addItems([self.ALL, *steps])
        if keep in steps:
            self.dept.setCurrentText(keep)
        self.dept.blockSignals(False)
        self.dept.setVisible(len(steps) > 1)
        if versions is not None and not versions:
            message = self.empty
        self.message.setText(message)
        self.message.setVisible(bool(message))
        self._fill()

    def set_extra(self, extra: dict[int, dict], current: int | None):
        """What a review file knows about the Versions: their footage and their notes."""
        self.extra, self.current = extra, current
        self._fill()

    def shown(self) -> list[dict]:
        dept = self.dept.currentText()
        return [v for v in self.versions if dept in ("", self.ALL) or (v.get("step") or v.get("task")) == dept]

    def _fill(self):
        self._building = True
        self.list.clear()
        for v in self.shown():
            x = self.extra.get(v["id"]) or {}
            n = x.get("notes", 0)
            note = f" · {n} note{'s' if n != 1 else ''}" if n else ""
            it = QListWidgetItem(f"{v['code']}\n{skd.version_label(v)}{note}")
            it.setToolTip(f"{v['code']}\n{v.get('description') or ''}".strip())
            it.setData(Qt.ItemDataRole.UserRole, v)
            it.setSizeHint(QSize(0, THUMB.height() + 16))
            self.thumbs.apply(it, x.get("path"), x.get("frames", 1))
            self.list.addItem(it)
            if v["id"] == self.current:
                self.list.setCurrentItem(it)
        self._building = False

    def _current(self, cur, prev):
        if cur is not None and not self._building:
            self.chosen.emit(cur.data(Qt.ItemDataRole.UserRole))

    def selected(self) -> dict | None:
        it = self.list.currentItem()
        return it.data(Qt.ItemDataRole.UserRole) if it is not None else None

    def select_version(self, vid: int | None):
        """Select a Version's row without saying it was chosen."""
        self.current = vid
        rows = [i for i in range(self.list.count()) if self.list.item(i).data(Qt.ItemDataRole.UserRole)["id"] == vid]
        self._building = True
        self.list.setCurrentRow(rows[0] if rows else -1)
        self._building = False

    def step(self, d: int):
        """Select the next (1) or previous (-1) Version in the list."""
        n = self.list.count()
        if not n:
            return
        row = self.list.currentRow()
        row = max(0, min(n - 1, (0 if d > 0 else n - 1) if row < 0 else row + d))
        if row != self.list.currentRow():
            self.list.setCurrentRow(row)


class ShotsPanel(QWidget):
    """The Shots tab: find a shot (by sequence, or by typing its name), then pick one of its
    Versions, newest first, to review. Independent of the playlist tab."""

    shotChosen = Signal(dict)       # {id, code, sequence}
    versionChosen = Signal(dict)    # one of the shot's Versions
    shotsRefreshRequested = Signal()
    versionsRefreshRequested = Signal()
    thumbReady = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)
        self.finder = ShotFinder()
        self.finder.shotChosen.connect(self.shotChosen)
        self.finder.refreshRequested.connect(self.shotsRefreshRequested)
        box = QWidget()
        bl = QVBoxLayout(box)
        bl.setContentsMargins(0, 6, 0, 0)
        bl.setSpacing(6)
        vhead = QHBoxLayout()
        self.shot_name = QLabel("")
        self.shot_name.setObjectName("ShotName")
        vhead.addWidget(self.shot_name, 1)
        self.versions_refresh = QToolButton()
        self.versions_refresh.setIcon(icon("refresh"))
        self.versions_refresh.setToolTip("Load this shot's Versions from ShotGrid again")
        self.versions_refresh.clicked.connect(self.versionsRefreshRequested)
        vhead.addWidget(self.versions_refresh)
        bl.addLayout(vhead)
        self.versions = VersionList()
        self.versions.chosen.connect(self.versionChosen)
        self.versions.thumbs.ready.connect(self.thumbReady)
        bl.addWidget(self.versions, 1)
        split = QSplitter(Qt.Orientation.Vertical)
        split.setChildrenCollapsible(False)
        split.addWidget(self.finder)
        split.addWidget(box)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 3)
        lay.addWidget(split, 1)
        # what the window and tests use directly
        self.find, self.tree, self.list = self.finder.find, self.finder.tree, self.versions.list
        self.set_shots, self.select_shot = self.finder.set_shots, self.finder.select_shot
        self.set_versions, self.set_extra = self.versions.set_versions, self.versions.set_extra
        self.select_version, self.step = self.versions.select_version, self.versions.step
        self.set_shot(None)

    def set_shot(self, shot: dict | None):
        self.shot_name.setText(shot["code"] if shot else "")
        self.versions_refresh.setVisible(shot is not None)


# ---------------------------------------------------------------- notes trees

AUTHOR_ROLE = Qt.ItemDataRole.UserRole       # author name, on author rows
ID_ROLE = Qt.ItemDataRole.UserRole + 1       # record id, on item rows
MINE_ROLE = Qt.ItemDataRole.UserRole + 2
RAW_ROLE = Qt.ItemDataRole.UserRole + 3      # unwrapped text, on comment rows


def wrap_text(text: str, fm, width: int) -> str:
    """Break text into lines that fit width pixels (Qt's own item wrapping is unreliable in trees)."""
    out = []
    for para in text.split("\n"):
        line = ""
        for word in para.split(" "):
            trial = f"{line} {word}" if line else word
            if fm.horizontalAdvance(trial) <= width or not line:
                line = trial
            else:
                out.append(line)
                line = word
        out.append(line)
    return "\n".join(out)     # True for the viewer's own items


class NotesTree(QTreeWidget):
    """The current frame's strokes or comments, grouped by author, each with a show/hide checkbox.

    Author checkboxes work like a layer group: unchecking hides everything that person
    has made (now and later) while keeping the item checkboxes underneath as they were.
    Visibility is per machine and never changes the playlist. Select items (Shift/Cmd for
    several) and press Delete/Backspace or right-click to delete; only your own can be.
    """

    authorToggled = Signal(str, bool)
    itemToggled = Signal(list, bool)    # record ids, visible
    deleteRequested = Signal(list)      # record ids (the window keeps only the viewer's own)

    def __init__(self, kind: str, parent=None):
        super().__init__(parent)
        self.kind = kind
        self.setObjectName("NotesTree")
        self.setHeaderHidden(True)
        self.setColumnCount(1)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setIndentation(22)
        self.setUniformRowHeights(False)
        self.wrap = kind == "comments"
        self.setTextElideMode(Qt.TextElideMode.ElideNone if self.wrap else Qt.TextElideMode.ElideRight)
        self.header().setStretchLastSection(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self.itemChanged.connect(self._changed)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.cap = 320 if kind == "comments" else 280
        self.collapsed: set[str] = set()
        self.itemCollapsed.connect(lambda it: (it.data(0, AUTHOR_ROLE) and self.collapsed.add(it.data(0, AUTHOR_ROLE)), self._fit_height()))
        self.itemExpanded.connect(lambda it: (self.collapsed.discard(it.data(0, AUTHOR_ROLE)), self._fit_height()))

    # -- building

    def set_groups(self, groups: list[tuple[str, list[dict]]], hidden_authors: set[str], hidden_items: set[str],
                   me: str, label):
        """groups: [(author, this frame's records)]; label(record) -> row text."""
        selected = {it.data(0, ID_ROLE) or ("@" + (it.data(0, AUTHOR_ROLE) or "")) for it in self.selectedItems()}
        bar = self.verticalScrollBar().value()
        self.blockSignals(True)
        self.clear()
        bold = QFont(self.font())
        bold.setBold(True)
        if not groups:
            empty = QTreeWidgetItem([f"No {self.kind} on this frame."])
            empty.setFlags(Qt.ItemFlag.NoItemFlags)
            self.addTopLevelItem(empty)
        for author, recs in groups:
            shown = author not in hidden_authors
            top = QTreeWidgetItem([f"{author}{'  (you)' if author == me else ''}   {len(recs)}"])
            top.setData(0, AUTHOR_ROLE, author)
            top.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
            top.setCheckState(0, Qt.CheckState.Checked if shown else Qt.CheckState.Unchecked)
            top.setForeground(0, QColor(author_color(author)))
            top.setFont(0, bold)
            top.setToolTip(0, f"Show or hide all of {author}'s {self.kind} (only on this machine)")
            self.addTopLevelItem(top)
            for r in recs:
                child = QTreeWidgetItem([label(r)])
                child.setData(0, RAW_ROLE, label(r))
                child.setData(0, ID_ROLE, r["id"])
                child.setData(0, MINE_ROLE, r["author"] == me)
                child.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
                child.setCheckState(0, Qt.CheckState.Unchecked if r["id"] in hidden_items else Qt.CheckState.Checked)
                if not shown or r["id"] in hidden_items:
                    child.setForeground(0, QColor("#5b6170"))
                if not shown:
                    child.setToolTip(0, f"Hidden with all of {author}'s {self.kind}")
                top.addChild(child)
                if r["id"] in selected:
                    child.setSelected(True)
            if "@" + author in selected:
                top.setSelected(True)
            top.setExpanded(author not in self.collapsed)
        self.blockSignals(False)
        self._fit_height()
        self.verticalScrollBar().setValue(bar)

    def _fit_height(self):
        """Wrap comment text to the panel width, then grow with the content up to a cap."""
        fm = self.fontMetrics()
        width = max(100, self.viewport().width() - self.indentation() - 40)
        h = 8
        self.blockSignals(True)
        for i in range(self.topLevelItemCount()):
            top = self.topLevelItem(i)
            h += fm.height() + 10
            for k in range(top.childCount()):
                child = top.child(k)
                if self.wrap and child.data(0, RAW_ROLE) is not None:
                    child.setText(0, wrap_text(child.data(0, RAW_ROLE), fm, width))
                if top.isExpanded():
                    h += (child.text(0).count("\n") + 1) * fm.height() + 10
        self.blockSignals(False)
        self.setFixedHeight(min(self.cap, max(44, h)))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if e.oldSize().width() != e.size().width():
            self._fit_height()

    # -- interaction

    def _changed(self, it, col):
        # Emit after Qt finishes handling the click: the handlers rebuild this tree, and
        # deleting the item Qt is still updating would crash.
        on = it.checkState(0) == Qt.CheckState.Checked
        if it.data(0, AUTHOR_ROLE):
            name = it.data(0, AUTHOR_ROLE)
            QTimer.singleShot(0, lambda: self.authorToggled.emit(name, on))
        elif it.data(0, ID_ROLE):
            # Toggling one of several selected rows toggles them all.
            ids = self._selected_ids() if it.isSelected() else [it.data(0, ID_ROLE)]
            QTimer.singleShot(0, lambda: self.itemToggled.emit(ids, on))

    def _selected_ids(self) -> list[str]:
        ids = []
        for it in self.selectedItems():
            if it.data(0, ID_ROLE):
                ids.append(it.data(0, ID_ROLE))
            elif it.data(0, AUTHOR_ROLE):
                ids += [it.child(k).data(0, ID_ROLE) for k in range(it.childCount())]
        return list(dict.fromkeys(ids))

    def _selected_mine(self) -> list[str]:
        mine = set()
        for i in range(self.topLevelItemCount()):
            top = self.topLevelItem(i)
            for it in [top] + [top.child(k) for k in range(top.childCount())]:
                if it.data(0, MINE_ROLE):
                    mine.add(it.data(0, ID_ROLE))
        return [i for i in self._selected_ids() if i in mine]

    def _on_checkbox(self, it, pos) -> bool:
        if not it.flags() & Qt.ItemFlag.ItemIsUserCheckable:
            return False
        opt = QStyleOptionViewItem()
        self.initViewItemOption(opt)
        opt.rect = self.visualItemRect(it)
        opt.features |= QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator
        box = self.style().subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator, opt, self)
        return box.adjusted(-3, -3, 3, 3).contains(pos)

    def mousePressEvent(self, e):
        """Clicking the checkbox of a selected row flips every selected row, without changing the selection."""
        pos = e.position().toPoint()
        it = self.itemAt(pos)
        if it is not None and e.button() == Qt.MouseButton.LeftButton and self._on_checkbox(it, pos):
            on = it.checkState(0) != Qt.CheckState.Checked
            if it.data(0, AUTHOR_ROLE):
                name = it.data(0, AUTHOR_ROLE)
                QTimer.singleShot(0, lambda: self.authorToggled.emit(name, on))
            elif it.data(0, ID_ROLE):
                ids = self._selected_ids() if it.isSelected() else [it.data(0, ID_ROLE)]
                QTimer.singleShot(0, lambda: self.itemToggled.emit(ids, on))
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        pos = e.position().toPoint()
        it = self.itemAt(pos)
        if it is not None and e.button() == Qt.MouseButton.LeftButton and self._on_checkbox(it, pos):
            e.accept()  # already handled on press; don't let Qt toggle it a second time
            return
        super().mouseReleaseEvent(e)

    def mouseDoubleClickEvent(self, e):
        pos = e.position().toPoint()
        it = self.itemAt(pos)
        if it is not None and self._on_checkbox(it, pos):
            self.mousePressEvent(e)  # treat a fast second click as another toggle
            return
        super().mouseDoubleClickEvent(e)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self.selectedItems():
            ids = self._selected_ids()
            QTimer.singleShot(0, lambda: self.deleteRequested.emit(ids))
            return
        super().keyPressEvent(e)

    def _menu(self, pos):
        it = self.itemAt(pos)
        if it is not None and not it.isSelected():
            self.clearSelection()
            it.setSelected(True)
        m = self.build_menu()
        if m is not None:
            m.exec(self.viewport().mapToGlobal(pos))
            m.deleteLater()

    def build_menu(self) -> QMenu | None:
        """The right-click menu for the current selection."""
        ids = self._selected_ids()
        if not ids:
            return None
        mine = self._selected_mine()
        # Parented to the window, not this tree, so the inspector's transparent styling can't reach it.
        m = QMenu(self.window())
        m.setObjectName("ContextMenu")
        m.setAutoFillBackground(True)
        noun = self.kind if len(ids) != 1 else self.kind[:-1]
        m.addAction(f"Show {len(ids)} {noun}", lambda: self.itemToggled.emit(ids, True))
        m.addAction(f"Hide {len(ids)} {noun}", lambda: self.itemToggled.emit(ids, False))
        m.addSeparator()
        if mine:
            label = f"Delete {len(mine)} {self.kind if len(mine) != 1 else self.kind[:-1]}"
            if len(mine) < len(ids):
                label += f" (yours only; {len(ids) - len(mine)} by others can only be hidden)"
            m.addAction(label, lambda: self.deleteRequested.emit(ids))
        else:
            a = m.addAction("Delete (only your own notes can be deleted)")
            a.setEnabled(False)
        return m


def _dot(color: str) -> QIcon:
    pm = QPixmap(20, 20)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawEllipse(5, 5, 10, 10)
    p.end()
    pm.setDevicePixelRatio(2)
    return QIcon(pm)


class LayerTree(NotesTree):
    """The current frame's layers, top layer first, each with a show/hide checkbox.

    Click a layer to draw on it (your own) or to select it. Drag your own layers (or
    right-click ▸ Move up / down) to reorder them. Checkboxes, multi-select,
    Delete/Backspace and the right-click menu work as in the other notes trees.
    """

    layerPicked = Signal(str)
    blendRequested = Signal(str, str)  # layer id, blend mode, from the mode button on its row
    moveRequested = Signal(list, int)  # layer ids, the row (top first) to insert them before
    stepRequested = Signal(list, int)  # layer ids, -1 up / +1 down

    def __init__(self, parent=None):
        super().__init__("layers", parent)
        self.setRootIsDecorated(False)
        self.setIndentation(0)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setColumnCount(2)  # name, blend mode button
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self._current_id = None
        self._menus: list[QMenu] = []  # the blend buttons' menus, parented to the window
        self.currentItemChanged.connect(self._current)

    def set_layers(self, layers: list[dict], current: str | None, hidden: set[str], me: str, label):
        """layers: bottom to top, like the canvas; shown top first, like Procreate."""
        for m in self._menus:
            m.deleteLater()
        self._menus = []
        selected = {it.data(0, ID_ROLE) for it in self.selectedItems()} if current == self._current_id else set()
        self._current_id = current
        bar = self.verticalScrollBar().value()
        self.blockSignals(True)
        self.clear()
        if not layers:
            empty = QTreeWidgetItem(["No layers on this frame. Drawing makes one."])
            empty.setFlags(Qt.ItemFlag.NoItemFlags)
            self.addTopLevelItem(empty)
        for r in reversed(layers):
            mine = r["author"] == me
            it = QTreeWidgetItem([label(r)])
            it.setData(0, ID_ROLE, r["id"])
            it.setData(0, MINE_ROLE, mine)
            flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable
            it.setFlags(flags | Qt.ItemFlag.ItemIsDragEnabled if mine else flags)  # never a drop target: no nesting
            it.setCheckState(0, Qt.CheckState.Unchecked if r["id"] in hidden else Qt.CheckState.Checked)
            it.setIcon(0, _dot(author_color(r["author"])))
            if r["id"] in hidden:
                it.setForeground(0, QColor("#5b6170"))
            if r["id"] == current:
                f = QFont(self.font())
                f.setBold(True)
                it.setFont(0, f)
            it.setToolTip(0, f"{r['name']} by {r['author']}" + ("" if mine else " (you can hide it; you draw on your own layers)"))
            self.addTopLevelItem(it)
            self.setItemWidget(it, 1, self._blend_button(r, mine))
            if r["id"] == current:
                self.setCurrentItem(it, 0, QItemSelectionModel.SelectionFlag.NoUpdate)
            # A multi-selection survives a rebuild until the current layer changes.
            it.setSelected(r["id"] in selected if len(selected) > 1 else r["id"] == current)
        self.blockSignals(False)
        self._fit_height()
        self.verticalScrollBar().setValue(bar)

    def _blend_button(self, r: dict, mine: bool) -> QToolButton:
        """The layer's blend mode, shown on its row; click to change it (your own layers)."""
        b = QToolButton()
        b.setObjectName("BlendChip")
        b.setText(BLENDS.get(r["blend"], ("?",))[0].split(" (")[0])
        b.setEnabled(mine)
        b.setToolTip(f"{r['name']} blends with {BLENDS.get(r['blend'], ('?',))[0]}" +
                     (". Click to change it." if mine else f" ({r['author']}'s layer)"))
        if mine:
            # Parented to the window, not this tree, so the inspector's transparent styling can't reach it.
            m = QMenu(self.window())
            m.setObjectName("ContextMenu")
            self._menus.append(m)
            for key, (label, _) in BLENDS.items():
                a = m.addAction(label)
                a.setCheckable(True)
                a.setChecked(key == r["blend"])
                a.triggered.connect(lambda _=False, lid=r["id"], k=key: QTimer.singleShot(
                    0, lambda: self.blendRequested.emit(lid, k)))
            b.setMenu(m)
            b.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        return b

    def _fit_height(self):
        rows = self.topLevelItemCount()
        row_h = 0
        if rows:
            chip = self.itemWidget(self.topLevelItem(0), 1)
            row_h = max(self.sizeHintForRow(0), chip.sizeHint().height() + 6 if chip else 0)
        h = row_h * rows + 2 * self.frameWidth() + 6
        self.setFixedHeight(min(self.cap, max(44, h)))

    def _current(self, cur, prev):
        if cur is not None and cur.data(0, ID_ROLE):
            lid = cur.data(0, ID_ROLE)
            QTimer.singleShot(0, lambda: self.layerPicked.emit(lid))

    def drop_row(self, pos) -> int:
        """The row (top first) a drop at pos inserts before."""
        it = self.itemAt(pos)
        if it is None:
            return self.topLevelItemCount()
        i = self.indexOfTopLevelItem(it)
        return i + 1 if pos.y() > self.visualItemRect(it).center().y() else i

    def dropEvent(self, e):
        # The window reorders the records and rebuilds the list; Qt mustn't move rows itself.
        ids = self._selected_mine()
        row = self.drop_row(e.position().toPoint())
        e.setDropAction(Qt.DropAction.IgnoreAction)
        e.accept()
        if ids:
            QTimer.singleShot(0, lambda: self.moveRequested.emit(ids, row))

    def build_menu(self) -> QMenu | None:
        m = super().build_menu()
        mine = self._selected_mine()
        if m is not None and mine:
            first = m.actions()[0]
            up = QAction("Move up", m)
            up.triggered.connect(lambda: self.stepRequested.emit(mine, -1))
            down = QAction("Move down", m)
            down.triggered.connect(lambda: self.stepRequested.emit(mine, 1))
            m.insertActions(first, [up, down])
            m.insertSeparator(first)
        return m


class LayersPanel(QWidget):
    """The layer list plus the selected layer's opacity and new / delete buttons."""

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.tree = LayerTree()
        lay.addWidget(self.tree)
        row = QHBoxLayout()
        row.setSpacing(6)
        lab = QLabel("Opacity")
        lab.setObjectName("Muted")
        self.opacity = QSlider(Qt.Orientation.Horizontal)
        self.opacity.setRange(0, 100)
        self.opacity.setToolTip("Opacity of the selected layer")
        self.opacity_value = QLabel("100%")
        self.opacity_value.setObjectName("Value")
        self.opacity.valueChanged.connect(lambda v: self.opacity_value.setText(f"{v}%"))
        self.add_btn = QToolButton()
        self.add_btn.setIcon(icon("plus"))
        self.add_btn.setToolTip("New layer on top")
        self.remove_btn = QToolButton()
        self.remove_btn.setIcon(icon("minus"))
        self.remove_btn.setToolTip("Delete the selected layers (your own)")
        self.remove_btn.clicked.connect(lambda: self.tree.deleteRequested.emit(self.tree._selected_ids()))
        row.addWidget(lab)
        row.addWidget(self.opacity, 1)
        row.addWidget(self.opacity_value)
        row.addWidget(self.add_btn)
        row.addWidget(self.remove_btn)
        lay.addLayout(row)

    def set_opacity(self, value: float | None):
        """The active layer's opacity, or None when you have no layer selected here."""
        self.opacity.blockSignals(True)
        self.opacity.setEnabled(value is not None)
        self.opacity.setValue(round((1.0 if value is None else value) * 100))
        self.opacity_value.setText(f"{self.opacity.value()}%")
        self.opacity.blockSignals(False)


class NoteCard(QFrame):
    """One ShotGrid Note: who wrote it, when, its text, who it's for, then its priority and status,
    each changed in ShotGrid as soon as it's picked."""

    statusChosen = Signal(int, str)   # note id, status code
    priorityChosen = Signal(int, str)  # note id, priority code
    jumpRequested = Signal(int)       # frame
    editRequested = Signal(int, str, str, str)  # note id, new text, priority code, the content it was
    resized = Signal()                # editing opened or closed

    def __init__(self, note: dict, statuses: list, frame: int | None, parent=None):
        super().__init__(parent)
        self.setObjectName("NoteCard")
        self.note_id = note["id"]
        self.note = note
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 8)
        lay.setSpacing(3)
        top = QHBoxLayout()
        top.setSpacing(6)
        who = QLabel(note["author"] or "ShotGrid")
        who.setStyleSheet(f"color: {author_color(note['author'] or '?')}; font-weight: 600;")
        top.addWidget(who)
        when = dt.datetime.fromisoformat(note["created"]).timestamp() if note.get("created") else None
        if when:
            m = QLabel(fmt_time(when))
            m.setObjectName("Muted")
            top.addWidget(m)
        top.addStretch(1)
        if frame is not None:
            jump = QToolButton()
            jump.setObjectName("BlendChip")
            jump.setText(f"Frame {frame + 1}")
            jump.setToolTip("Go to the frame this note was written on")
            jump.clicked.connect(lambda: self.jumpRequested.emit(frame))
            top.addWidget(jump)
        self.edit_btn = QToolButton()
        self.edit_btn.setObjectName("BlendChip")
        self.edit_btn.setText("Edit")
        self.edit_btn.setToolTip("Change this note's text in ShotGrid (if your ShotGrid permissions allow it)")
        self.edit_btn.clicked.connect(self.start_edit)
        top.addWidget(self.edit_btn)
        lay.addLayout(top)
        subject = note.get("subject") or ""
        if subject and not any(subject.endswith(f"'s Note on {e}") for e in [note.get("_entity", "")] + (note.get("assets") or [])):
            sub = QLabel(subject)
            sub.setWordWrap(True)
            sub.setStyleSheet("font-weight: 600;")
            lay.addWidget(sub)
        text = QLabel(skd.note_text(note) or "(no text)")
        text.setWordWrap(True)
        text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(text)
        self.text = text
        self.editor = None  # the edit form, while editing
        to = ", ".join(note.get("to") or [])
        dept = note.get("step") or note.get("task")
        about = ", ".join(note.get("assets") or [])
        if to or dept or about:
            t = QLabel("→ " + " · ".join(x for x in (to, dept, about) if x))
            t.setObjectName("Muted")
            t.setWordWrap(True)
            lay.addWidget(t)
        bottom = QHBoxLayout()
        bottom.setContentsMargins(0, 3, 0, 0)
        bottom.setSpacing(6)
        self.priority = QComboBox()
        self.priority.setToolTip("This note's priority in ShotGrid (if your ShotGrid permissions allow changing it)")
        for code, label in skd.PRIORITIES:
            self.priority.addItem(label, code)
        self.set_priority(note.get("priority"))
        self.priority.activated.connect(lambda i: self.priorityChosen.emit(self.note_id, self.priority.itemData(i)))
        bottom.addWidget(self.priority)
        bottom.addStretch(1)
        self.status = QComboBox()
        self.status.setToolTip("This note's status in ShotGrid")
        for code, name in statuses:
            self.status.addItem(name, code)
        self.set_status(note.get("status"))
        self.status.activated.connect(lambda i: self.statusChosen.emit(self.note_id, self.status.itemData(i)))
        bottom.addWidget(self.status)
        lay.addLayout(bottom)
        if note.get("status") in ("clsd", "obe", "nana", "oop"):
            text.setStyleSheet("color: #8a91a2;")

    def start_edit(self):
        """Swap the text for an editor with Save and Cancel."""
        if self.editor is not None:
            return
        self.editor = ed = QWidget()
        el = QVBoxLayout(ed)
        el.setContentsMargins(0, 2, 0, 0)
        el.setSpacing(4)
        self.edit_text = QPlainTextEdit(skd.note_text(self.note))
        self.edit_text.setObjectName("Compose")
        self.edit_text.setFixedHeight(96)
        el.addWidget(self.edit_text)
        row = QHBoxLayout()
        row.addStretch(1)
        self.edit_cancel = QPushButton("Cancel")
        self.edit_cancel.clicked.connect(self.stop_edit)
        row.addWidget(self.edit_cancel)
        self.edit_save = QPushButton("Save")
        self.edit_save.clicked.connect(self._save)
        row.addWidget(self.edit_save)
        el.addLayout(row)
        lay = self.layout()
        lay.insertWidget(lay.indexOf(self.text) + 1, ed)
        self.text.hide()
        # shown now, not when Qt gets to it, so the panel's height counts it (else it's squashed)
        ed.show()
        self.edit_btn.setEnabled(False)
        self.resized.emit()
        self.edit_text.setFocus()

    def stop_edit(self):
        if self.editor is None:
            return
        self.editor.hide()
        self.editor.deleteLater()
        self.editor = None
        self.text.show()
        self.edit_btn.setEnabled(True)
        self.resized.emit()

    def set_busy(self, on: bool):
        """Saving: the editor waits; if ShotGrid refuses, it's back as it was, to fix or cancel."""
        if self.editor is not None:
            for w in (self.edit_text, self.edit_cancel, self.edit_save):
                w.setEnabled(not on)
            self.edit_save.setText("Saving…" if on else "Save")

    def _save(self):
        text = self.edit_text.toPlainText().strip()
        if not text:
            return
        self.editRequested.emit(self.note_id, text, self.note.get("priority") or skd.DEFAULT_PRIORITY,
                                self.note.get("content") or "")

    def set_priority(self, code: str | None):
        self.priority.setCurrentIndex(max(self.priority.findData(code or skd.DEFAULT_PRIORITY), 0))

    def set_status(self, code: str | None):
        i = self.status.findData(code)
        if i < 0 and code:  # a status this list doesn't know: show it rather than pretend
            self.status.addItem(code, code)
            i = self.status.count() - 1
        self.status.setCurrentIndex(i)


class ShotNotesPanel(QWidget):
    """The ShotGrid Notes on the current clip's shot, newest first, each with its status.
    Shows the newest few; "Show all" lists the rest (the inspector scrolls)."""

    statusChosen = Signal(int, str)
    jumpRequested = Signal(int)
    editRequested = Signal(int, str, str, str)
    priorityChosen = Signal(int, str)
    refreshRequested = Signal()
    FIRST = 5

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        head = QHBoxLayout()
        self.title = QLabel("")
        self.title.setObjectName("Muted")
        self.title.setWordWrap(True)
        head.addWidget(self.title, 1)
        self.refresh = QToolButton()
        self.refresh.setText("Refresh")
        self.refresh.setToolTip("Load this shot's notes from ShotGrid again")
        self.refresh.clicked.connect(self.refreshRequested)
        head.addWidget(self.refresh)
        lay.addLayout(head)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(6)
        lay.addLayout(self.rows)
        self.more = QPushButton()
        self.more.clicked.connect(self._toggle_all)
        lay.addWidget(self.more)
        self.cards: dict[int, NoteCard] = {}
        self.show_all = False
        self.set_notes(None)

    def set_notes(self, data: dict | None, message: str = "", frames: dict[int, int] | None = None):
        """data is fetch_shot_notes()'s answer; None shows message instead (or hides the panel)."""
        while self.rows.count():
            w = self.rows.takeAt(0).widget()
            if w:
                w.deleteLater()
        self.cards = {}
        self.setVisible(bool(data) or bool(message))
        self.refresh.setVisible(data is not None or message.startswith("Couldn't"))
        self.more.hide()
        if not data:
            self.title.setText(message)
            self._fit()
            return
        notes = data["notes"]
        self.title.setText(f"ShotGrid notes on {data['entity']}   {len(notes)}")
        for n in notes:
            card = NoteCard(dict(n, _entity=data["entity"]), data["statuses"], (frames or {}).get(n["id"]))
            card.statusChosen.connect(self.statusChosen)
            card.jumpRequested.connect(self.jumpRequested)
            card.editRequested.connect(self.editRequested)
            card.priorityChosen.connect(self.priorityChosen)
            card.resized.connect(self._fit)
            self.rows.addWidget(card)
            self.cards[n["id"]] = card
        if not notes:
            empty = QLabel("No review notes on this shot yet.")
            empty.setObjectName("Muted")
            self.rows.addWidget(empty)
        self._apply_limit()

    def _apply_limit(self):
        for i, card in enumerate(self.cards.values()):
            card.setVisible(self.show_all or i < self.FIRST)
        extra = len(self.cards) - self.FIRST
        self.more.setVisible(extra > 0)
        self.more.setText("Show fewer" if self.show_all else f"Show all {len(self.cards)} notes")
        self._fit()

    def _fit(self):
        """Fix this panel's height to what its notes need at its width. The inspector's scroll
        area sizes content by minimum heights, which ignore wrapped text (NotesTree does the same)."""
        if not self.isVisible():
            return  # its width isn't known while hidden; showEvent fits it
        w = max(200, self.width())
        lay = self.layout()
        h = self.title.heightForWidth(w - 80) if self.title.text() else 0
        h = max(h, self.refresh.sizeHint().height()) + lay.spacing()
        shown = [c for i, c in enumerate(self.cards.values()) if self.show_all or i < self.FIRST]
        h += sum(c.layout().totalHeightForWidth(w) for c in shown) + self.rows.spacing() * max(0, len(shown) - 1)
        if not self.cards and self.rows.count():
            h += self.rows.itemAt(0).sizeHint().height()
        if self.more.isVisibleTo(self):
            h += lay.spacing() + self.more.sizeHint().height()
        self.setFixedHeight(h + 2)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if e.oldSize().width() != e.size().width():
            self._fit()

    def showEvent(self, e):
        super().showEvent(e)
        self._fit()

    def _toggle_all(self):
        self.show_all = not self.show_all
        self._apply_limit()

    def set_status(self, note_id: int, code: str):
        if note_id in self.cards:
            self.cards[note_id].set_status(code)

    def set_priority(self, note_id: int, code: str):
        if note_id in self.cards:
            self.cards[note_id].set_priority(code)


class DeptRow(QWidget):
    """One department a note goes to: the department picker, its Kickback box, a remove button
    (not on the first row), and, for an asset department, the group and asset pickers."""

    changed = Signal()
    removeRequested = Signal(object)

    def __init__(self, box: "ComposeBox", first: bool):
        super().__init__()
        self.box, self.first = box, first
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(6)
        self.dept = QComboBox()
        self.dept.setToolTip("The ShotGrid note goes to the artist assigned this department's task")
        self.dept.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.dept.setMinimumContentsLength(12)
        self.dept.currentIndexChanged.connect(lambda _: self.dept_changed(ask=True))
        top.addWidget(self.dept, 1)
        self.kickback = QCheckBox("Kickback")
        self.kickback.setToolTip("Also set this department's task (on the shot, or on the asset) to Kickback in ShotGrid")
        self.kickback.toggled.connect(lambda _: self.changed.emit())
        top.addWidget(self.kickback)
        self.remove = QToolButton()
        self.remove.setText("\u2715")
        self.remove.setToolTip("Don't send the note to this department")
        self.remove.setAutoRaise(True)
        self.remove.clicked.connect(lambda: self.removeRequested.emit(self))
        self.remove.setVisible(not first)
        top.addWidget(self.remove)
        lay.addLayout(top)

        # Which asset an asset department's note is about: its group, then the asset
        self.asset_row = QWidget()
        ar = QHBoxLayout(self.asset_row)
        ar.setContentsMargins(0, 0, 0, 0)
        self.group = QComboBox()
        self.group.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.group.setMinimumContentsLength(6)
        self.group.activated.connect(self.group_chosen)
        ar.addWidget(self.group, 2)
        self.asset = QComboBox()
        self.asset.setToolTip("The asset this note is about; it goes to the artist assigned that department on it")
        self.asset.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.asset.setMinimumContentsLength(10)
        self.asset.activated.connect(self.asset_chosen)
        ar.addWidget(self.asset, 3)
        self.asset_row.hide()
        lay.addWidget(self.asset_row)

    def fill(self, tasks, message: str = "", why: str = ""):
        """The departments from fetch_tasks()'s answer: the first row starts with "Comment only"
        and the Version's own task; another row starts on "Choose a department"."""
        self.dept.blockSignals(True)
        self.dept.clear()
        if self.first:
            self.dept.addItem(message or "Comment only (no ShotGrid note)", ComposeBox.NO_NOTE)
            self.dept.setItemData(0, why or None, Qt.ItemDataRole.ToolTipRole)
        else:
            self.dept.addItem("Choose a department…", None)
        if tasks:
            for tid, label in skd.task_labels(tasks["tasks"]):
                self.dept.addItem(label, tid)
            steps = tasks.get("asset_steps") or []
            if steps:
                self.dept.insertSeparator(self.dept.count())
                for step in steps:
                    self.dept.addItem(f"{step} (asset)", step)
                    self.dept.setItemData(self.dept.count() - 1, f"A note on one asset for its {step} artist",
                                          Qt.ItemDataRole.ToolTipRole)
            i = self.dept.findData(tasks.get("default")) if self.first else 0
            self.dept.setCurrentIndex(max(i, 0))
        self.dept.setEnabled(bool(tasks) and not self.box.sending)
        self.dept.blockSignals(False)
        self.dept_changed(ask=True)

    def asset_step(self) -> str | None:
        """The asset department chosen, if one is."""
        d = self.dept.currentData()
        return d if isinstance(d, str) else None

    def task(self) -> int | None:
        """The chosen task, or None (Comment only, no department chosen, or no asset picked yet)."""
        if self.asset_step():
            tid = self.asset.currentData()
            return tid if isinstance(tid, int) else None
        tid = self.dept.currentData()
        return None if tid in (None, ComposeBox.NO_NOTE) else tid

    def pending(self) -> bool:
        """A department that can't be sent yet: a row with no department, or an asset department
        with no asset."""
        return self.task() is None and (not self.first or self.asset_step() is not None)

    def dept_changed(self, ask: bool):
        """Show the asset pickers for an asset department; ask means fetch the assets if they
        aren't here (again, after a failure)."""
        step = self.asset_step()
        self.asset_row.setVisible(step is not None)
        box = self.box
        if step is not None:
            if box.assets is None:
                if ask:
                    box.assets_message = ""
                    box.assetsWanted.emit()
                self._message(box.assets_message or "Loading assets from ShotGrid…")
            else:
                self._fill_groups(step)
        if self.task() is None:
            self.kickback.setChecked(False)
        self.changed.emit()

    def _message(self, text: str):
        for b in (self.group, self.asset):
            b.clear()
        self.group.addItem(text)
        self.group.setToolTip(text)
        self.group.setEnabled(False)
        self.asset.setEnabled(False)

    def _fill_groups(self, step: str):
        box = self.box
        groups = skd.asset_groups(box.assets["assets"], step)
        self.group.clear()
        self.group.setToolTip("The asset's group (its folder in the pipeline)")
        if not groups:
            self._message(f"No assets have a {step} task")
            return
        self.group.addItems(groups)
        last = box.last_group.get(step)
        pick = last if last in groups else groups[0]
        self.group.setCurrentIndex(groups.index(pick))
        self.group.setEnabled(not box.sending)
        self._fill_assets(step)

    def _fill_assets(self, step: str):
        box = self.box
        self.asset.clear()
        choices = skd.asset_choices(box.assets["assets"], step, self.group.currentText())
        for tid, label in choices:
            self.asset.addItem(label, tid)
        i = self.asset.findData(box.last_asset.get(step))
        self.asset.setCurrentIndex(i if i >= 0 else 0)
        self.asset.setEnabled(bool(choices) and not box.sending)

    def group_chosen(self, _=None):
        step = self.asset_step()
        if step and self.box.assets is not None:
            self.box.last_group[step] = self.group.currentText()
            self._fill_assets(step)
            self.changed.emit()

    def asset_chosen(self, _=None):
        step = self.asset_step()
        if step and isinstance(self.asset.currentData(), int):
            self.box.last_asset[step] = self.asset.currentData()
        self.changed.emit()

    def set_sending(self, on: bool):
        self.dept.setEnabled(not on and self.dept.count() > 1)
        if self.asset_step() and self.box.assets is not None:
            self.group.setEnabled(not on and self.group.count() > 0)
            self.asset.setEnabled(not on and self.asset.count() > 0)
        self.remove.setEnabled(not on)


class ComposeBox(QWidget):
    """Write a comment and, on a ShotGrid Version, send it as one note to one or more departments'
    artists.

    addRequested(text, note) asks the window to add the comment; note is None for a comment
    only, else {"departments": [{"task": task id, "kickback": bool}], "priority": code}. The
    text stays in the box until the window calls done(), so a note that fails to send isn't lost.

    Each department is a DeptRow; "+ Department" adds another (the first one names the note).
    The asset departments (Modeling, Rigging, Shading) are listed with the shot's; choosing one
    shows a group and an asset picker, and the note goes to that asset's task. The assets are
    asked for (assetsWanted) the first time one is chosen, and given with set_assets().
    """

    addRequested = Signal(str, object)
    assetsWanted = Signal()
    NO_NOTE = -1  # the first department picker's "Comment only" entry
    MAX_DEPARTMENTS = 8

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.text = QPlainTextEdit()
        self.text.setObjectName("Compose")
        self.text.setFixedHeight(64)
        self.text.installEventFilter(self)
        lay.addWidget(self.text)

        self.sending = False
        self.tasks = None                      # fetch_tasks()'s answer for the clip
        self.assets: dict | None = None        # fetch_assets()'s answer, once loaded
        self.assets_message = ""
        self.last_group: dict[str, str] = {}   # asset department -> the group last chosen
        self.last_asset: dict[str, int] = {}   # asset department -> the asset task last chosen
        self.rows_lay = QVBoxLayout()
        self.rows_lay.setSpacing(6)
        lay.addLayout(self.rows_lay)
        self.rows: list[DeptRow] = []
        self._add_row()

        row = QHBoxLayout()
        self.priority = skd.DEFAULT_PRIORITY
        self.priority_btn = QPushButton()
        self.priority_btn.setToolTip("The ShotGrid note's priority")
        pm = QMenu(self.priority_btn)
        for code, label in skd.PRIORITIES:
            pm.addAction(label, lambda c=code: self.set_priority(c))
        self.priority_btn.setMenu(pm)
        self.set_priority(self.priority)
        row.addWidget(self.priority_btn)
        self.more = QPushButton("+ Department")
        self.more.setToolTip("Send the same note to another department too (on the shot or an asset)")
        self.more.clicked.connect(lambda: self._add_row().fill(self.tasks))
        row.addWidget(self.more)
        row.addStretch(1)
        self.add = QPushButton("Add comment")
        self.add.clicked.connect(self._submit)
        row.addWidget(self.add)
        lay.addLayout(row)
        self.set_tasks(None)

    # the first department's widgets, by their old names
    dept = property(lambda self: self.rows[0].dept)
    group = property(lambda self: self.rows[0].group)
    asset = property(lambda self: self.rows[0].asset)
    asset_row = property(lambda self: self.rows[0].asset_row)
    kickback = property(lambda self: self.rows[0].kickback)

    def _add_row(self) -> DeptRow:
        r = DeptRow(self, first=not self.rows)
        r.changed.connect(self._row_changed)
        r.removeRequested.connect(self._remove_row)
        self.rows.append(r)
        self.rows_lay.addWidget(r)
        return r

    def _remove_row(self, r: DeptRow):
        if r.first or r not in self.rows:
            return
        self.rows.remove(r)
        r.hide()
        r.deleteLater()
        self._update()

    def _clear_extra(self):
        for r in self.rows[1:]:
            self._remove_row(r)

    def _row_changed(self):
        # "Comment only" on the first row means no note, so no other departments either
        if self.rows and self.rows[0].task() is None and self.rows[0].asset_step() is None:
            self._clear_extra()
        self._update()

    def set_frame(self, frame: int):
        self.text.setPlaceholderText(f"Comment on frame {frame + 1}  (\u2318/Ctrl+Enter)")

    def set_priority(self, code: str):
        self.priority = code
        self.priority_btn.setText(skd.PRIORITY_LABELS[code])

    def set_tasks(self, tasks, message: str = "", why: str = ""):
        """Fill the department picker from fetch_tasks()'s answer, selecting the Version's own
        task, with just the one department. With no tasks, it offers a comment only; message
        says why (not a ShotGrid Version, still loading, or ShotGrid failed, with the details in why)."""
        self.tasks = tasks
        self._clear_extra()
        self.rows[0].fill(tasks, message, why)

    def set_assets(self, assets: dict | None, message: str = ""):
        """Give the assets for the asset departments (fetch_assets()'s answer), or None with a
        message saying why there aren't any yet."""
        self.assets, self.assets_message = assets, message
        for r in self.rows:
            r.dept_changed(ask=False)

    def asset_step(self) -> str | None:
        return self.rows[0].asset_step()

    def task(self) -> int | None:
        """The first department's task (None: a comment only, or no asset picked yet)."""
        return self.rows[0].task()

    def departments(self) -> list[dict]:
        """[{"task", "kickback"}] for every department chosen, each task once."""
        out = {}
        for r in self.rows:
            tid = r.task()
            if tid is not None:
                out[tid] = out.get(tid, False) or r.kickback.isChecked()
        return [{"task": t, "kickback": k} for t, k in out.items()]

    def _update(self):
        to_sg = self.task() is not None
        pending = any(r.pending() for r in self.rows)
        self.priority_btn.setEnabled(to_sg and not self.sending)
        for r in self.rows:
            r.kickback.setEnabled(r.task() is not None and not self.sending)
        self.more.setVisible(bool(self.tasks))
        self.more.setEnabled(to_sg and not self.sending and len(self.rows) < self.MAX_DEPARTMENTS)
        # a department with no choice yet can't send, and isn't a comment only either
        self.add.setEnabled(not self.sending and not pending)
        n = len(self.departments())
        self.add.setText("Sending…" if self.sending else f"Send note to {n}" if n > 1 else "Send note" if to_sg
                         else "Add comment")

    def set_sending(self, on: bool):
        self.sending = on
        self.text.setReadOnly(on)
        for r in self.rows:
            r.set_sending(on)
        self._update()

    def done(self):
        """The comment was added: clear the text, the extra departments and the Kickback box
        (none of it is sticky)."""
        self.set_sending(False)
        self.text.clear()
        self._clear_extra()
        self.kickback.setChecked(False)

    def eventFilter(self, obj, e):
        if obj is self.text and e.type() == e.Type.KeyPress and e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) \
                and e.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier):
            self._submit()
            return True
        return super().eventFilter(obj, e)

    def _submit(self):
        t = self.text.toPlainText().strip()
        if not t or self.sending or any(r.pending() for r in self.rows):
            return
        depts = self.departments()
        self.addRequested.emit(t, {"departments": depts, "priority": self.priority} if depts else None)


# ---------------------------------------------------------------- preferences

class PrefsDialog(QDialog):
    def __init__(self, prefs, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Preferences")
        self.prefs = prefs
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.author = QLineEdit(prefs.author)
        form.addRow("Your name", self.author)
        hint = QLabel("Shown on your layers and comments.")
        hint.setObjectName("Muted")
        form.addRow("", hint)
        self.cache = QSpinBox()
        self.cache.setRange(256, 65536)
        self.cache.setSingleStep(256)
        self.cache.setSuffix(" MB")
        self.cache.setValue(prefs.cache_mb)
        form.addRow("Frame cache", self.cache)
        lay.addLayout(form)
        lab = QLabel("Path mappings")
        lab.setStyleSheet("font-weight: 600; margin-top: 8px;")
        lay.addWidget(lab)
        expl = QLabel(
            "When the same server is mounted at different paths on different machines, list the equivalent roots "
            "on one line, separated by “=”. BlendSketch tries each when footage isn't found.")
        expl.setWordWrap(True)
        expl.setObjectName("Muted")
        lay.addWidget(expl)
        self.maps = QPlainTextEdit(prefs.mappings_text)
        self.maps.setPlaceholderText("/Volumes/prod = P:/ = /mnt/prod")
        self.maps.setMinimumHeight(90)
        lay.addWidget(self.maps)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.resize(520, 380)

    def accept(self):
        if self.author.text().strip():
            self.prefs.author = self.author.text().strip()
        self.prefs.cache_mb = self.cache.value()
        self.prefs.mappings_text = self.maps.toPlainText()
        super().accept()


def scroll_wrap(w: QWidget) -> QScrollArea:
    sa = QScrollArea()
    sa.setWidget(w)
    sa.setWidgetResizable(True)
    sa.setFrameShape(QFrame.Shape.NoFrame)
    sa.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    return sa
