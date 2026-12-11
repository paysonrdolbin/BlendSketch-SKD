"""Compare Versions: a window for picking what to compare the current clip with: another Version
of its shot, a Version of another shot, another clip in the playlist, or a file."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup, QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QSplitter,
    QTabWidget, QVBoxLayout, QWidget,
)

from .panels import ShotFinder, VersionList

THIS_SHOT, OTHER_SHOT, CLIPS = "this", "other", "clips"


class CompareDialog(QDialog):
    """Pick what to compare with. Afterwards `choice` is {"kind": "version", "version": v},
    {"kind": "clip", "path", "label"} or {"kind": "file"}, or None.

    The window (`win`) keeps what's loaded from ShotGrid (entity_versions, shots, shot_versions)
    and fetches the rest; it calls versions_arrived, shots_arrived and shot_versions_arrived
    when an answer comes in."""

    def __init__(self, win, clip_label: str, vid: int | None, clips: list[tuple[str, str]]):
        super().__init__(win)
        self.win = win
        self.vid = vid
        self.choice: dict | None = None
        self.shot: dict | None = None  # the shot picked under Another Shot
        comparing = (win.compare or {}).get("vid")
        self.setWindowTitle("Compare Versions")
        self.resize(820, 560)

        lay = QVBoxLayout(self)
        title = QLabel(f"Compare <b>{clip_label}</b> with")
        lay.addWidget(title)
        self.tabs = QTabWidget()
        self.tabs.setObjectName("CompareTabs")
        lay.addWidget(self.tabs, 1)

        # Versions of this clip's shot or asset
        self.mine = VersionList("")
        self.mine.chosen.connect(lambda _: self._update())
        self.mine.activated.connect(lambda _: self.accept())
        self.mine.current = comparing
        self.tabs.addTab(self.mine, "This Shot")

        # Another shot, then one of its Versions
        other = QSplitter(Qt.Orientation.Horizontal)
        other.setChildrenCollapsible(False)
        self.finder = ShotFinder()
        self.finder.shotChosen.connect(self._shot_chosen)
        self.finder.refreshRequested.connect(lambda: win._load_shots(force=True))
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(8, 0, 0, 0)
        self.other_name = QLabel("Pick a shot")
        self.other_name.setObjectName("ShotName")
        rl.addWidget(self.other_name)
        self.theirs = VersionList()
        self.theirs.chosen.connect(lambda _: self._update())
        self.theirs.activated.connect(lambda _: self.accept())
        self.theirs.current = comparing
        rl.addWidget(self.theirs, 1)
        other.addWidget(self.finder)
        other.addWidget(right)
        other.setSizes([280, 520])
        self.tabs.addTab(other, "Another Shot")

        # Other clips in the playlist
        self.clips = QListWidget()
        self.clips.setObjectName("PlaylistList")
        for label, path in clips:
            it = QListWidgetItem(label)
            it.setData(Qt.ItemDataRole.UserRole, path)
            self.clips.addItem(it)
        self.clips.currentItemChanged.connect(lambda *_: self._update())
        self.clips.itemActivated.connect(lambda _: self.accept())
        self.tab_keys = [THIS_SHOT, OTHER_SHOT]
        if clips:
            self.tabs.addTab(self.clips, "Clips in This Playlist")
            self.tab_keys.append(CLIPS)

        bottom = QHBoxLayout()
        bottom.setSpacing(6)
        show_as = QLabel("Show as")
        show_as.setObjectName("Muted")
        bottom.addWidget(show_as)
        self.modes = QButtonGroup(self)
        for key, text in (("wipe", "Wipe"), ("side", "Side by Side")):
            b = QPushButton(text)
            b.setObjectName("ModeTab")
            b.setCheckable(True)
            b.setMinimumWidth(110)
            b.setChecked(win.compare_mode == key)
            b.toggled.connect(lambda on, k=key: on and win.set_compare_mode(k))
            self.modes.addButton(b)
            bottom.addWidget(b)
        bottom.addStretch(1)
        file_btn = QPushButton("A File…")
        file_btn.setToolTip("Compare with a movie or image on disk")
        file_btn.clicked.connect(self._file)
        bottom.addWidget(file_btn)
        self.stop_btn = QPushButton("Stop Comparing")
        self.stop_btn.setVisible(win.compare is not None)
        self.stop_btn.clicked.connect(lambda: (win.stop_compare(), self.reject()))
        bottom.addWidget(self.stop_btn)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        bottom.addWidget(cancel)
        self.ok = QPushButton("Compare")
        self.ok.setObjectName("Primary")
        self.ok.setDefault(True)
        self.ok.clicked.connect(self.accept)
        bottom.addWidget(self.ok)
        lay.addLayout(bottom)

        self.tabs.currentChanged.connect(self._tab_changed)
        self.versions_arrived(vid)
        self.shots_arrived("")
        last = win.compare_tab if win.compare_tab in self.tab_keys else (THIS_SHOT if vid else OTHER_SHOT)
        self.tabs.setCurrentIndex(self.tab_keys.index(last))
        self._tab_changed(self.tabs.currentIndex())

    # -- what's on each tab

    def key(self) -> str:
        return self.tab_keys[self.tabs.currentIndex()]

    def _tab_changed(self, _):
        self.win.compare_tab = self.key()
        if self.key() == OTHER_SHOT and self.win.shots is None:
            self.win._load_shots()
        self._update()

    def versions_arrived(self, vid):
        """This clip's shot's Versions came in (or couldn't)."""
        if vid != self.vid:
            return
        if not self.vid:
            self.mine.set_versions(None, "This clip isn't a ShotGrid Version, so there are no other Versions of it "
                                         "to list. Pick another shot instead.")
            return
        data = self.win.entity_versions.get(self.vid)
        if data is None:
            self.win._load_entity_versions(self.vid)
            self.mine.set_versions(None, "Loading Versions from ShotGrid…")
        elif isinstance(data, str):
            self.mine.set_versions(None, f"Couldn't load the Versions. {data}")
            self.win.entity_versions.pop(self.vid, None)  # try again next time the window opens
        else:
            self.tabs.setTabText(0, f"Versions of {data['entity']}")
            self.mine.empty = f"{data['entity']} has no other Versions."
            self.mine.set_versions([v for v in data["versions"] if v["id"] != self.vid])
        self._update()

    def shots_arrived(self, message: str):
        """The project's shots came in (or couldn't)."""
        if self.win.shots is None and not message:
            self.finder.set_shots(None, "Loading shots from ShotGrid…")
            return
        self.finder.set_shots(self.win.shots, f"Couldn't load the shots. {message}" if message else "",
                              (self.shot or self.win.compare_shot or {}).get("id"))
        if self.shot is None and self.win.compare_shot is not None:
            self._shot_chosen(self.win.compare_shot)

    def _shot_chosen(self, shot: dict):
        self.shot = shot
        self.win.compare_shot = shot
        self.other_name.setText(shot["code"])
        data = self.win.shot_versions.get(shot["id"])
        if data is not None:
            self.theirs.set_versions(data["versions"])
        else:
            self.theirs.set_versions(None, "Loading Versions from ShotGrid…")
            self.win._get_shot_versions(shot["id"])
        self._update()

    def shot_versions_arrived(self, shot_id: int, data: dict | None, message: str):
        if self.shot is None or self.shot["id"] != shot_id:
            return
        if data is not None:
            self.theirs.set_versions(data["versions"])
        else:
            self.theirs.set_versions(None, f"Couldn't load this shot's Versions. {message}")
        self._update()

    # -- choosing

    def _picked(self) -> dict | None:
        key = self.key()
        if key == THIS_SHOT and self.mine.selected():
            return {"kind": "version", "version": self.mine.selected()}
        if key == OTHER_SHOT and self.theirs.selected():
            return {"kind": "version", "version": self.theirs.selected()}
        it = self.clips.currentItem()
        if key == CLIPS and it is not None:
            return {"kind": "clip", "path": it.data(Qt.ItemDataRole.UserRole), "label": it.text()}
        return None

    def _update(self):
        self.ok.setEnabled(self._picked() is not None)

    def _file(self):
        self.choice = {"kind": "file"}
        super().accept()

    def accept(self):
        self.choice = self._picked()
        if self.choice is not None:
            super().accept()
