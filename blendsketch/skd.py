"""SKD Open Playlist: review a sandwich ShotGrid playlist in BlendSketch.

A ShotGrid playlist becomes one shared .bsplaylist in REVIEW_DIR, named by the playlist's
ShotGrid id, so everyone who opens it draws into the same file. Each Version becomes the
clip with id `sg<version id>`, so two people syncing the same playlist add the same clip
instead of two copies. A Version plays from its movie on disk when there is one;
otherwise its ShotGrid upload is downloaded once into MEDIA_CACHE and shared from there.
Downloads nobody has opened for CACHE_DAYS are deleted; opening the playlist again
downloads them again, and its notes are untouched.

The Shots tab works the same way per shot: one shared .bsplaylist per ShotGrid shot in
REVIEW_DIR/shots, whose clips are the shot's Versions opened there.

ShotGrid is read through sg_helper.py, run with the pipeline's Python (see that file).
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import time
import urllib.request
import uuid
from dataclasses import dataclass

from .playlist import now

PIPELINE = os.environ.get("SKD_PIPELINE", "/job/sandwich/.pipeline")
PIPELINE_SRC = os.path.join(PIPELINE, "src")
PIPELINE_PYTHON = os.environ.get("SKD_PIPELINE_PYTHON", os.path.join(PIPELINE, ".venv", "bin", "python"))
REVIEW_DIR = os.environ.get("SKD_REVIEW_DIR", "/job/sandwich/edit/review")
MEDIA_CACHE = os.environ.get("SKD_MEDIA_CACHE", "/cache/sandwich/review_media")
HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sg_helper.py")
CACHE_DAYS = 30
MOVIE_EXTS = {".mov", ".mp4", ".m4v", ".mxf", ".mkv", ".avi", ".webm"}

# Department, then the words in playlist names that mean it. Names are typed by hand
# ("oct19 fx", "10/13 dailies <Shading>", "Anim Dailies 8/6/26"), so match whole words.
DEPARTMENTS: list[tuple[str, tuple[str, ...]]] = [
    ("Animation", ("anim", "animation")),
    ("CFX", ("cfx",)),
    ("Compositing", ("comp", "comps", "compositing")),
    ("FX", ("fx", "effects")),
    ("Layout", ("layout",)),
    ("Lighting", ("lighting", "light", "lgt")),
    ("Modeling", ("modeling", "modelling", "model", "models")),
    ("Previs", ("previs",)),
    ("Rigging", ("rig", "rigging")),
    ("RLO", ("rlo",)),
    ("Shading", ("shading", "shd", "lookdev", "surfacing")),
]
OTHER = "Other"
_ALIASES = {word: name for name, words in DEPARTMENTS for word in words}
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_ISO = re.compile(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)")
_NUMERIC = re.compile(r"(?<![\d/-])(\d{1,2})[/-](\d{1,2})(?:[/-](\d{4}|\d{2})?)?(?![\d/-]*\d)")
_NAMED = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sept?|oct|nov|dec)[a-z]*\.?\s*(\d{1,2})(?:,?\s+(\d{4}))?(?!\d)",
                    re.IGNORECASE)
# A name without a year is in the year that puts it nearest the playlist's last update,
# so "12/30" updated on 1/2 is last December's, while "10/19" made on 10/15 is this week's.
_AHEAD = dt.timedelta(days=120)


class SKDError(Exception):
    pass


@dataclass
class ReviewPlaylist:
    id: int
    code: str
    department: str
    date: dt.date | None
    versions: int

    @property
    def date_label(self) -> str:
        return f"{self.date:%a %b} {self.date.day}, {self.date.year}" if self.date else "No date"


# ---------------------------------------------------------------- names

def _date(month: int, day: int, year: str | None, ref: dt.date) -> dt.date | None:
    try:
        if year:
            y = int(year)
            return dt.date(y + 2000 if y < 100 else y, month, day)
        d = dt.date(ref.year, month, day)
        return d.replace(year=ref.year - 1) if d - ref > _AHEAD else d
    except ValueError:  # 2/30, 13/1 and so on: not a date
        return None


def parse_name(code: str, ref: dt.date) -> tuple[str, dt.date | None]:
    """The department and review date a playlist name means. `ref` is when it was last updated."""
    date, rest = None, code
    for pattern in (_ISO, _NUMERIC, _NAMED):
        m = pattern.search(code)
        if not m:
            continue
        if pattern is _ISO:
            year, a, b = m.groups()
        else:
            a, b, year = m.groups()
        month = _MONTHS.index(a.lower()[:3]) + 1 if pattern is _NAMED else int(a)
        date = _date(month, int(b), year, ref)
        if date:
            rest = code[:m.start()] + " " + code[m.end():]
            break
    words = re.findall(r"[a-z]+", rest.lower())
    department = next((_ALIASES[w] for w in words if w in _ALIASES), OTHER)
    return department, date


def _ref_date(row: dict) -> dt.date:
    for key in ("updated", "created"):
        if row.get(key):
            return dt.datetime.fromisoformat(row[key]).date()
    return dt.date.today()


def group_by_department(rows: list[dict]) -> dict[str, list[ReviewPlaylist]]:
    """Playlists by department, newest review date first; undated ones last."""
    groups: dict[str, list[ReviewPlaylist]] = {}
    for row in rows:
        dept, date = parse_name(row["code"], _ref_date(row))
        groups.setdefault(dept, []).append(ReviewPlaylist(row["id"], row["code"], dept, date, row.get("versions", 0)))
    for pls in groups.values():
        pls.sort(key=lambda p: (p.date is not None, p.date or dt.date.min, p.id), reverse=True)
    order = [name for name, _ in DEPARTMENTS] + [OTHER]
    return {name: groups[name] for name in order if name in groups}


# ---------------------------------------------------------------- ShotGrid

def _helper(*args: str, stdin: object = None) -> object:
    """Run sg_helper.py with the pipeline's Python. stdin, if given, is sent to it as JSON."""
    if not os.path.isfile(PIPELINE_PYTHON):
        raise SKDError(f"The sandwich pipeline isn't available on this machine ({PIPELINE_PYTHON} is missing).")
    try:
        r = subprocess.run([PIPELINE_PYTHON, "-I", HELPER, PIPELINE_SRC, *args],
                           input=json.dumps(stdin) if stdin is not None else None,
                           capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise SKDError(f"Couldn't reach ShotGrid: {e}") from e
    try:
        out = json.loads(r.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise SKDError(f"Couldn't read ShotGrid's answer.\n{(r.stderr or r.stdout).strip()[-600:]}") from None
    if isinstance(out, dict) and "error" in out:
        raise SKDError(f"ShotGrid: {out['error']}")
    return out


def fetch_playlists() -> dict[str, list[ReviewPlaylist]]:
    return group_by_department(_helper("playlists"))


def fetch_versions(playlist_id: int) -> dict:
    """{"playlist": {id, code}, "versions": [...]} in the playlist's order."""
    return _helper("versions", str(playlist_id))


def sg_playlist_id(pl) -> int | None:
    """The ShotGrid playlist a BlendSketch playlist was opened from (SKD Open Playlist), if any."""
    m = re.fullmatch(r"sg_playlist_(\d+)", str(pl.data.get("id") or ""))
    return int(m.group(1)) if m else None


# ---------------------------------------------------------------- the Shots tab

def fetch_shots() -> list[dict]:
    """The project's shots: [{id, code, sequence, status}], by sequence, then name."""
    rows = _helper("shots")
    return sorted(rows, key=lambda r: (r["sequence"].lower() or "\uffff", r["code"].lower(), r["id"]))


def fetch_shot_versions(shot_id: int) -> dict:
    """{"shot": {id, code}, "versions": [...]}: the shot's Versions, newest first, each with its "step"."""
    return _helper("shot_versions", str(int(shot_id)))


def _when(created: str | None) -> str:
    """"Nov 18", or "Oct 1, 2024" in another year; "" if there's no date."""
    try:
        d = dt.datetime.fromisoformat(created or "")
    except ValueError:
        return ""
    return f"{d:%b} {d.day}" + (f", {d.year}" if d.year != dt.date.today().year else "")


def version_label(v: dict) -> str:
    """The second line of a Version in the Shots tab: "Lighting · Shinnae Lee · Nov 18"."""
    return " · ".join(x for x in (v.get("step") or v.get("task") or "", v.get("artist") or "", _when(v.get("created"))) if x)


def version_steps(versions: list[dict]) -> list[str]:
    """The departments a shot's Versions were made in, A to Z, for the Shots tab's filter."""
    return sorted({v.get("step") or v.get("task") or "" for v in versions} - {""}, key=str.lower)


def shot_notes_path(shot_id: int) -> str:
    """The shared review file for a shot's Versions: drawings and comments made in the Shots tab."""
    return os.path.join(REVIEW_DIR, "shots", f"sg_shot_{int(shot_id)}.bsplaylist")


def shot_file_id(shot_id: int) -> str:
    """The id of a shot's review file, the same for everyone, so two people's copies merge."""
    return f"sg_shot_{int(shot_id)}"


def ensure_shots_dir():
    _shared_dir(REVIEW_DIR)
    _shared_dir(os.path.join(REVIEW_DIR, "shots"))


def sg_shot_id(pl) -> int | None:
    """The ShotGrid shot a BlendSketch file holds the Versions of (the Shots tab), if any."""
    m = re.fullmatch(r"sg_shot_(\d+)", str(pl.data.get("id") or ""))
    return int(m.group(1)) if m else None


def add_version(pl, v: dict, path: str, info: dict, author: str) -> dict:
    """Put a Version into a shot's review file as the clip `sg<version id>` (as in playlists), or
    point its clip at this footage if the clip's footage can't be found. Returns the clip."""
    iid = item_id(v)
    item = pl.item(iid)
    if item is None or item.get("deleted"):
        item = pl.add_item(path, info, author, iid=iid)
    else:
        pl.relink(iid, path, info)
    sg = {"version_id": v["id"], "code": v["code"], "shot": v.get("shot"), "artist": v.get("artist")}
    item.update(sg=sg, label=v["code"], deleted=False, modified=now())
    return item


# ---------------------------------------------------------------- comparing versions

def fetch_entity_versions(version_id: int) -> dict:
    """The Versions of a Version's shot or asset, newest first (sg_helper.entity_versions):
    {"version", "entity", "entity_type", "versions": [{id, code, artist, task, step, created, paths, movie, ...}]}."""
    return _helper("entity_versions", str(int(version_id)))


# ---------------------------------------------------------------- review notes

# Note priorities: ShotGrid code (High, Medium, Low, Could Be Better), then the label SKD uses.
# ShotGrid's default is 2.
PRIORITIES: list[tuple[str, str]] = [("1", "Priority 1"), ("2", "Priority 2"), ("3", "Priority 3"), ("cb", "CBB")]
DEFAULT_PRIORITY = "2"
PRIORITY_LABELS = dict(PRIORITIES)


def fetch_tasks(version_id: int) -> dict:
    """The departments (tasks) on a Version's shot, for addressing a note:
    {"version", "code", "entity", "default": task id or None, "tasks": [{id, name, step, assignees, status}]}."""
    return _helper("tasks", str(int(version_id)))


def fetch_assets() -> dict:
    """The assets an asset department's note can be about (sg_helper.assets):
    {"steps": ["Modeling", ...], "assets": [{id, name, group, type, tasks: [{id, name, step, assignees, status}]}]}."""
    return _helper("assets")


def asset_groups(assets: list[dict], step: str) -> list[str]:
    """The groups (asset folders) to pick from for an asset department, A to Z."""
    return sorted({a["group"] for a in assets if any(t["step"] == step for t in a["tasks"])}, key=str.lower)


def asset_choices(assets: list[dict], step: str, group: str) -> list[tuple[int, str]]:
    """(task id, label) for an asset department's tasks in a group: "Mailbox — Hanna Song", with the
    task's name when the asset has several in the department ("Mr. Yoon · Facial Rig — ...")."""
    out = []
    for a in assets:
        if a["group"] != group:
            continue
        ts = [t for t in a["tasks"] if t["step"] == step]
        for t in ts:
            name = a["name"] if len(ts) == 1 else f"{a['name']} · {t['name'] or t['step']}"
            out.append((t["id"], f"{name} — {', '.join(t['assignees']) or 'nobody assigned'}"))
    return out


def task_labels(tasks: list[dict]) -> list[tuple[int, str]]:
    """(task id, label) for a department picker: "Lighting — Payson Dolbin", with the task's
    name too when a department has several tasks on the shot ("FX · FX_2 — Gavin Nelson")."""
    per_step: dict[str, int] = {}
    for t in tasks:
        per_step[t["step"]] = per_step.get(t["step"], 0) + 1
    out = []
    for t in tasks:
        dept = t["step"] if per_step[t["step"]] == 1 or not t["name"] or t["name"] == t["step"] else f"{t['step']} · {t['name']}"
        who = ", ".join(t["assignees"]) or "nobody assigned"
        out.append((t["id"], f"{dept} — {who}"))
    return out


def byu_id() -> str:
    """Who this desktop user is to ShotGrid: their Linux login, which is their BYU ID (never the
    name in Preferences, which anyone can change)."""
    import getpass
    return getpass.getuser().strip().lower()


def send_note(version_id: int, departments: list[dict], text: str, frame: int | None, author: str,
              priority: str = DEFAULT_PRIORITY, as_id: str | None = None, playlist: str | None = None) -> dict:
    """Create one ShotGrid Note on the Version for the chosen tasks' assignees (see sg_helper.note).
    departments: [{"task": task id, "kickback": bool}], the first naming the note. `frame` is as
    shown to the user (1-based); `playlist` is the review playlist's name, named in the note's last
    line with the frame. The Note is created as the ShotGrid user with BYU ID as_id
    (this machine's login unless given), under their permissions. Returns {"id", "priority", "departments": [{task, step, to,
    kickback, asset?}], the first department's fields, and "kickback_error" if the note went in
    but a status didn't change}."""
    if priority not in PRIORITY_LABELS:
        raise SKDError(f"Unknown priority {priority!r}.")
    depts = [{"task": int(d["task"]), "kickback": bool(d.get("kickback"))} for d in departments]
    return _helper("note", stdin={"version": int(version_id), "departments": depts, "text": text, "frame": frame,
                                  "author": author, "priority": priority, "as": as_id or byu_id(),
                                  "playlist": playlist or ""})


def fetch_shot_notes(version_id: int) -> dict:
    """The review Notes on a Version's shot, newest first (sg_helper.shot_notes):
    {"version", "entity", "statuses": [[code, name]], "notes": [{id, subject, content, author, created,
    to, status, priority, step, task, versions}]}."""
    return _helper("shot_notes", str(int(version_id)))


def set_note_status(version_id: int, note_id: int, status: str, as_id: str | None = None) -> dict:
    """Change the status of a Note on the Version's shot, as the ShotGrid user with BYU ID as_id
    (this machine's login unless given), under their permissions. Returns {"id", "status"}."""
    return _helper("note_status", stdin={"version": int(version_id), "note": int(note_id), "status": str(status),
                                         "as": as_id or byu_id()})


def whois(byu_id: str) -> dict:
    """{"id", "name"}: the ShotGrid person with this BYU ID (SKDError if there's no one)."""
    return _helper("whois", byu_id)


def edit_note(version_id: int, note_id: int, text: str, priority: str, was: str, as_id: str | None = None) -> dict:
    """Change a Note's text and priority as the ShotGrid user with BYU ID as_id (this machine's
    login unless given), under their permissions. `was` is the Note's content as loaded; if
    ShotGrid's differs, nothing changes. Returns {"id", "content", "priority"}."""
    if priority not in PRIORITY_LABELS:
        raise SKDError(f"Unknown priority {priority!r}.")
    return _helper("note_edit", stdin={"version": int(version_id), "note": int(note_id), "text": text,
                                       "priority": priority, "was": was, "as": as_id or byu_id()})


def note_text(note: dict) -> str:
    """A Note's text without the "(frame 12 of A_140_v025, playlist ..., from BlendSketch)" line BlendSketch adds."""
    return re.sub(r"\n*\([^()\n]*from BlendSketch\)\s*$", "", note.get("content") or "").strip()


def note_frames(item: dict | None) -> dict[int, int]:
    """ShotGrid note id -> the frame of the comment that became it, for the clip's comments."""
    out = {}
    for c in ((item or {}).get("comments") or {}).values():
        n = c.get("sg_note")
        if n and not c.get("deleted"):
            out[int(n["id"])] = c["frame"]
    return out


def _dept_record(d: dict) -> dict:
    out = {"step": str(d.get("step") or ""), "task": str(d.get("task") or ""), "to": [str(n) for n in d.get("to") or []],
           "kickback": bool(d.get("kickback"))}
    if d.get("asset"):
        out["asset"] = str(d["asset"])
    return out


def note_record(result: dict) -> dict:
    """What a comment keeps about the ShotGrid note it became (shown under the comment): the first
    department's step, task, asset; everyone it went to; and, for several, each department."""
    depts = [_dept_record(d) for d in result.get("departments") or [result]]
    to = []
    for d in depts:
        to += [n for n in d["to"] if n not in to]
    rec = {"id": int(result["id"]), **depts[0], "to": to, "priority": str(result.get("priority") or DEFAULT_PRIORITY),
           "kickback": any(d["kickback"] for d in depts)}
    if len(depts) > 1:
        rec["departments"] = depts
    return rec


def _dept_label(d: dict) -> str:
    return " · ".join(x for x in (d.get("step") or d.get("task"), d.get("asset")) if x)


def note_summary(sg_note: dict) -> str:
    """One line for a sent comment: "ShotGrid note to Payson Dolbin (Lighting) · Priority 1 · Kickback",
    or for several departments "ShotGrid note to Hanna Song (Shading · Mailbox, Kickback), Shinnae
    Lee (Lighting) · Priority 1"."""
    prio = PRIORITY_LABELS.get(sg_note.get("priority"), PRIORITY_LABELS[DEFAULT_PRIORITY])
    depts = sg_note.get("departments") or []
    if len(depts) > 1:
        each = []
        for d in depts:
            what = ", ".join(x for x in (_dept_label(d), "Kickback" if d.get("kickback") else "") if x)
            each.append((", ".join(d.get("to") or []) or "nobody assigned") + (f" ({what})" if what else ""))
        return f"ShotGrid note to {', '.join(each)} · {prio}"
    who = ", ".join(sg_note.get("to") or []) or "nobody assigned"
    dept = _dept_label(sg_note)
    parts = [f"ShotGrid note to {who}" + (f" ({dept})" if dept else ""), prio]
    if sg_note.get("kickback"):
        parts.append("Kickback")
    return " · ".join(parts)


# ---------------------------------------------------------------- files

def _shared_dir(path: str) -> str:
    """Make a folder the whole sandwich group can add to (umask would drop group write)."""
    if not os.path.isdir(path):
        os.makedirs(path, exist_ok=True)
        try:
            os.chmod(path, 0o2775)
        except OSError:
            pass
    return path


def notes_path(playlist_id: int) -> str:
    return os.path.join(REVIEW_DIR, f"sg_playlist_{playlist_id}.bsplaylist")


def ensure_review_dir():
    _shared_dir(REVIEW_DIR)


def disk_movie(version: dict) -> str | None:
    """The Version's movie on disk, if it names one that exists."""
    for p in version.get("paths", []):
        if os.path.splitext(p)[1].lower() in MOVIE_EXTS and os.path.isfile(p):
            return p
    return None


def prune_cache(days: float = CACHE_DAYS) -> int:
    """Delete downloaded Versions nobody has opened in `days`. Returns how many were deleted.

    Each Version has its own folder; opening a playlist touches the files it uses (see
    prepare), so a folder whose newest file is older than the cutoff is unused.
    """
    cutoff = time.time() - days * 86400
    try:
        folders = [e for e in os.scandir(MEDIA_CACHE) if e.is_dir(follow_symlinks=False) and e.name.isdigit()]
    except OSError:
        return 0
    deleted = 0
    for folder in folders:
        try:
            newest = max((f.stat().st_mtime for f in os.scandir(folder.path)), default=folder.stat().st_mtime)
            if newest < cutoff:
                shutil.rmtree(folder.path)
                deleted += 1
        except OSError:  # someone else deleted it first, or a file isn't ours to remove: try again next time
            pass
    return deleted


def cached_movie(version: dict) -> str | None:
    """Where the Version's ShotGrid upload is (or would be) cached."""
    movie = version.get("movie")
    if not movie:
        return None
    name = os.path.basename(movie.get("name") or f"{version['code']}.mp4")
    return os.path.join(MEDIA_CACHE, str(version["id"]), name)


def download(url: str, dest: str, progress=None, cancelled=lambda: False) -> bool:
    """Download to dest atomically. progress(done, total) is called as bytes arrive. False if cancelled."""
    folder = os.path.dirname(dest)
    _shared_dir(MEDIA_CACHE)
    _shared_dir(folder)
    tmp = os.path.join(folder, f".{os.path.basename(dest)}.{uuid.uuid4().hex[:8]}.part")
    try:
        with urllib.request.urlopen(url, timeout=60) as r, open(tmp, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while chunk := r.read(1 << 20):
                if cancelled():
                    return False
                f.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
        os.replace(tmp, dest)
        return True
    except OSError as e:
        raise SKDError(f"Couldn't download {os.path.basename(dest)}: {e}") from e
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


# ---------------------------------------------------------------- the shared playlist

def item_id(version: dict) -> str:
    return f"sg{version['id']}"


def sync(pl, versions: list[dict], media: dict[int, tuple[str, dict]], mappings, author: str) -> bool:
    """Bring the BlendSketch playlist in line with the ShotGrid one. Returns True if anything changed.

    media maps version id to (path, probe info) for the Versions that have footage. Clips
    whose Version left the ShotGrid playlist are kept, after the rest, so their notes survive.
    """
    changed = False
    for v in versions:
        iid = item_id(v)
        found = media.get(v["id"])
        item = pl.item(iid)
        if item is None or item.get("deleted"):
            if not found:
                continue
            path, info = found
            item = pl.add_item(path, info, author, iid=iid)
            changed = True
        elif found and not pl.resolve(item, mappings):
            pl.relink(iid, *found)
            changed = True
        sg = {"version_id": v["id"], "code": v["code"], "shot": v.get("shot"), "artist": v.get("artist")}
        if item.get("sg") != sg or item["label"] != v["code"]:
            item.update(sg=sg, label=v["code"], modified=now())
            changed = True
    wanted = [item_id(v) for v in versions if pl.item(item_id(v))]
    order = wanted + [i for i in pl.data["order"]["value"] if i not in wanted]
    if order != pl.data["order"]["value"]:
        pl.set_order(order)
        changed = True
    return changed



def footage(v: dict, label: str, report, cancelled) -> str | None:
    """A Version's movie: on disk if it has one, else its ShotGrid upload, downloaded into the
    shared cache the first time. None if cancelled; SKDError if there's none to get."""
    path = disk_movie(v)
    if path:
        return path
    path = cached_movie(v)
    if not path:
        raise SKDError("no movie on disk or in ShotGrid")
    if os.path.isfile(path):
        try:
            os.utime(path)  # in use: keeps prune_cache from deleting it
        except OSError:
            pass
        return path

    def progress(done, total):
        report(f"Downloading {label}… {done / 1e6:.1f} of {total / 1e6:.1f} MB" if total
               else f"Downloading {label}… {done / 1e6:.1f} MB", done, total)
    return path if download(v["movie"]["url"], path, progress, cancelled) else None


def prepare_compare(v: dict, report, cancelled) -> dict | None:
    """Get a Version's footage for comparing: {"version", "path", "info"}, or None if cancelled."""
    from .media import MediaError, probe

    path = footage(v, v["code"], report, cancelled)
    if path is None:
        return None
    report(f"Reading {v['code']}…", 0, 0)
    try:
        return {"version": v, "path": path, "info": probe(path)}
    except MediaError as e:
        raise SKDError(str(e)) from e


def prepare(playlist_id: int, report, cancelled) -> dict | None:
    """Fetch a playlist's Versions and get footage for each, downloading uploads not yet cached.

    report(text, done, total) shows progress. Returns None if cancelled, else
    {"playlist", "versions", "media": {version id: (path, info)}, "skipped": [why, ...]}.
    """
    from .media import MediaError, probe

    report("Reading the playlist from ShotGrid…", 0, 0)
    prune_cache()
    data = fetch_versions(playlist_id)
    versions = data["versions"]
    media: dict[int, tuple[str, dict]] = {}
    skipped: list[str] = []
    for n, v in enumerate(versions, 1):
        if cancelled():
            return None
        label = f"{v['code']}  ({n} of {len(versions)})"
        try:
            path = footage(v, label, report, cancelled)
        except SKDError as e:
            skipped.append(f"{v['code']}: {e}")
            continue
        if path is None:
            return None
        report(f"Reading {label}…", n, len(versions))
        try:
            media[v["id"]] = (path, probe(path))
        except MediaError as e:
            skipped.append(f"{v['code']}: {e}")
    return {**data, "media": media, "skipped": skipped}
