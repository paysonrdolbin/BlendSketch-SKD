"""ShotGrid reads and review notes for SKD, run by the pipeline's own Python.

BlendSketch never holds ShotGrid credentials. It runs this file with the sandwich
pipeline's interpreter, which can import `env_sg` (the gitignored credentials) and
`shotgun_api3`, and reads one JSON document from stdout:

    python -I sg_helper.py <pipeline src> playlists
    python -I sg_helper.py <pipeline src> versions <playlist id>
    python -I sg_helper.py <pipeline src> entity_versions <version id>   (the shot's or asset's other Versions)
    python -I sg_helper.py <pipeline src> shots         (the project's shots, for the Shots tab)
    python -I sg_helper.py <pipeline src> shot_versions <shot id>
    python -I sg_helper.py <pipeline src> tasks <version id>
    python -I sg_helper.py <pipeline src> assets        (the assets an asset department's note can be about)
    python -I sg_helper.py <pipeline src> note          (the request as JSON on stdin)
    python -I sg_helper.py <pipeline src> shot_notes <version id>
    python -I sg_helper.py <pipeline src> note_status   (the request as JSON on stdin)
    python -I sg_helper.py <pipeline src> note_edit     (the request as JSON on stdin)
    python -I sg_helper.py <pipeline src> whois <BYU ID>

On failure it prints {"error": "..."} and exits 1. The only writes are `note`'s (one Note,
and, when asked for, the chosen Tasks' status set to Kickback), `note_status`'s (one Note's
status) and `note_edit`'s (one Note's text and priority), for Notes on the Version's shot.

Notes are created, edited and given a status *as the reviewer* (the script's sudo_as_login,
with "as": their BYU ID, which is the start of their ShotGrid login), so ShotGrid applies
that person's own permission rules: what their role can't do, it refuses.
"""

import json
import re
import sys

# Note priority codes (the Note "sg_priority" status list), most urgent first
PRIORITIES = ("1", "2", "3", "cb")
KICKBACK = "kbk"
MAX_TEXT = 5000
MAX_NOTES = 200
# Pipeline-written "A_140 anim published" notes; not review notes, so not listed
HIDDEN_NOTE_TYPES = ("Publish",)
CLOSED = "clsd"  # closed notes aren't listed either
# Asset departments a review note can go to: the note is about one asset seen in the shot
ASSET_STEPS = ("Modeling", "Rigging", "Shading")


def connect(src: str, login: str | None = None):
    """The script's ShotGrid connection; with login, acting as that user (their permissions apply)."""
    if src not in sys.path:
        sys.path.insert(0, src)
    import shotgun_api3
    from env_sg import DB_Config

    sg = shotgun_api3.Shotgun(DB_Config.sg_server, DB_Config.sg_script, DB_Config.sg_key, sudo_as_login=login)
    return sg, {"type": "Project", "id": DB_Config.project_id}


def _iso(t):
    return t.isoformat() if t else None


def _ref(e):
    return {"type": e["type"], "id": e["id"]}


def playlists(sg, project):
    rows = sg.find("Playlist", [["project", "is", project]], ["code", "created_at", "updated_at", "versions"],
                   order=[{"field_name": "updated_at", "direction": "desc"}])
    return [{"id": r["id"], "code": r["code"] or "", "created": _iso(r["created_at"]),
             "updated": _iso(r["updated_at"]), "versions": len(r["versions"] or [])} for r in rows]


def versions(sg, project, playlist_id: int):
    pl = sg.find_one("Playlist", [["project", "is", project], ["id", "is", playlist_id]], ["code"])
    if pl is None:
        raise LookupError(f"Playlist {playlist_id} isn't in this project anymore.")
    links = sg.find("PlaylistVersionConnection", [["playlist", "is", {"type": "Playlist", "id": playlist_id}]],
                    ["version", "sg_sort_order"], order=[{"field_name": "sg_sort_order", "direction": "asc"}])
    ids = [link["version"]["id"] for link in links if link["version"]]
    found = {v["id"]: v for v in sg.find("Version", [["id", "in", ids]] if ids else [["id", "is", 0]], VERSION_FIELDS)}
    out = [_version_row(found[vid]) for vid in ids if vid in found]
    return {"playlist": {"id": pl["id"], "code": pl["code"] or ""}, "versions": out}


VERSION_FIELDS = ["code", "entity", "user", "sg_task", "description", "sg_path_to_frames", "sg_path_to_movie",
                  "sg_uploaded_movie", "created_at"]
MAX_VERSIONS = 200


def _version_row(v) -> dict:
    """What the app needs about a Version: its name, who made it, and where its footage is."""
    movie = v["sg_uploaded_movie"]
    return {
        "id": v["id"],
        "code": v["code"] or f"Version {v['id']}",
        "shot": (v["entity"] or {}).get("name"),
        "artist": (v["user"] or {}).get("name"),
        "task": (v["sg_task"] or {}).get("name"),
        "description": v["description"],
        "paths": [p for p in (v["sg_path_to_movie"], v["sg_path_to_frames"]) if p],
        "movie": {"name": movie.get("name"), "url": movie.get("url"), "id": movie.get("id")}
                 if isinstance(movie, dict) and movie.get("url") else None,
        "created": _iso(v["created_at"]),
    }


def _versions_of(sg, project, entity) -> list:
    """The entity's Versions, newest first, each with its department."""
    rows = sg.find("Version", [["project", "is", project], ["entity", "is", _ref(entity)]],
                   VERSION_FIELDS + ["sg_task.Task.step"],
                   order=[{"field_name": "created_at", "direction": "desc"}], limit=MAX_VERSIONS)
    return [dict(_version_row(r), step=(r.get("sg_task.Task.step") or {}).get("name") or "") for r in rows]


def entity_versions(sg, project, version_id: int):
    """Every Version of the Version's shot or asset (it included), newest first, each with its
    department, for comparing one against another."""
    v = _version(sg, project, version_id)
    return {"version": version_id, "entity": v["entity"].get("name"), "entity_type": v["entity"]["type"],
            "versions": _versions_of(sg, project, v["entity"])}


def shots(sg, project):
    """The project's shots, with their sequence, for picking one to review in the Shots tab."""
    rows = sg.find("Shot", [["project", "is", project]], ["code", "sg_sequence", "sg_status_list"],
                   order=[{"field_name": "code", "direction": "asc"}])
    return [{"id": r["id"], "code": r["code"] or f"Shot {r['id']}", "sequence": (r["sg_sequence"] or {}).get("name") or "",
             "status": r["sg_status_list"] or ""} for r in rows]


def shot_versions(sg, project, shot_id: int):
    """A shot's Versions, newest first, each with its department."""
    shot = sg.find_one("Shot", [["project", "is", project], ["id", "is", shot_id]], ["code"])
    if shot is None:
        raise LookupError(f"Shot {shot_id} isn't in this project anymore.")
    return {"shot": {"id": shot["id"], "code": shot["code"] or f"Shot {shot['id']}"},
            "versions": _versions_of(sg, project, {"type": "Shot", "id": shot["id"]})}


# ---------------------------------------------------------------- review notes

def _version(sg, project, version_id: int):
    v = sg.find_one("Version", [["project", "is", project], ["id", "is", version_id]], ["code", "entity", "sg_task"])
    if v is None:
        raise LookupError(f"Version {version_id} isn't in this project anymore.")
    if not v["entity"]:
        raise LookupError(f"{v['code']} isn't linked to a shot, so there's nobody to send a note to.")
    return v


def tasks(sg, project, version_id: int):
    """The tasks (departments) on the Version's shot, each with its assignees.

    `default` is the task the Version was made for, the usual one to send a note to.
    """
    v = _version(sg, project, version_id)
    rows = sg.find("Task", [["project", "is", project], ["entity", "is", _ref(v["entity"])]],
                   ["content", "step", "task_assignees", "sg_status_list"])
    out = [{"id": t["id"], "name": t["content"] or "", "step": (t["step"] or {}).get("name") or "No department",
            "assignees": [u["name"] for u in t["task_assignees"] or []], "status": t["sg_status_list"]}
           for t in rows]
    out.sort(key=lambda t: (t["step"].lower(), t["name"].lower(), t["id"]))
    return {"version": version_id, "code": v["code"], "entity": v["entity"].get("name"),
            "default": (v["sg_task"] or {}).get("id"), "tasks": out,
            "asset_steps": list(ASSET_STEPS)}


def assets(sg, project):
    """The project's assets that have a task in an asset department, grouped by their pipeline
    folder (sg_subdirectory: "shop", "exterior", ...), each with those tasks and their assignees."""
    rows = sg.find("Task", [["project", "is", project], ["entity", "type_is", "Asset"],
                            ["step.Step.code", "in", list(ASSET_STEPS)]],
                   ["content", "step", "task_assignees", "sg_status_list", "entity"])
    per_asset: dict = {}
    for t in rows:
        if t["entity"] and t["step"]:
            per_asset.setdefault(t["entity"]["id"], []).append(
                {"id": t["id"], "name": t["content"] or "", "step": t["step"]["name"],
                 "assignees": [u["name"] for u in t["task_assignees"] or []], "status": t["sg_status_list"]})
    found = sg.find("Asset", [["project", "is", project], ["id", "in", list(per_asset)]] if per_asset
                    else [["id", "is", 0]], ["code", "sg_subdirectory", "sg_asset_type"])
    out = []
    for a in found:
        group = (a["sg_subdirectory"] or a["sg_asset_type"] or "Other").strip().replace("_", " ")
        tasks = sorted(per_asset[a["id"]], key=lambda t: (t["step"], t["name"].lower(), t["id"]))
        out.append({"id": a["id"], "name": a["code"] or f"Asset {a['id']}", "group": group[:1].upper() + group[1:],
                    "type": a["sg_asset_type"] or "", "tasks": tasks})
    out.sort(key=lambda a: (a["name"].lower(), a["id"]))
    return {"steps": list(ASSET_STEPS), "assets": out}


def find_user(sg, author: str):
    """The active HumanUser BlendSketch's author name means: a login (a login's part before the
    @ counts, so the Linux login pdolbin finds pdolbin@school.edu) or a full name. None if it's
    no one, or more than one person."""
    author = (author or "").strip()
    if not author:
        return None
    rows = sg.find("HumanUser", [["sg_status_list", "is", "act"], {"filter_operator": "any", "filters": [
        ["login", "is", author], ["login", "starts_with", author + "@"], ["name", "is", author]]}],
        ["name", "login", "firstname"])
    return rows[0] if len(rows) == 1 else None


BYU_ID = re.compile(r"^[a-z][a-z0-9_.-]{0,31}$")


def user_for(sg, byu_id: str):
    """The active HumanUser whose ShotGrid login is this BYU ID (pdolbin -> pdolbin@byu.edu...),
    or None if it's no one, or more than one person."""
    byu_id = (byu_id or "").strip().lower()
    if not BYU_ID.match(byu_id):
        return None
    rows = sg.find("HumanUser", [["sg_status_list", "is", "act"], {"filter_operator": "any", "filters": [
        ["login", "is", byu_id], ["login", "starts_with", byu_id + "@"]]}], ["name", "login", "firstname"])
    return rows[0] if len(rows) == 1 else None


def _acting(sg, byu_id: str):
    """The ShotGrid user a change is made as; refuses when the BYU ID isn't one person in ShotGrid."""
    user = user_for(sg, byu_id)
    if user is None:
        raise PermissionError(f"No one in ShotGrid has the BYU ID {byu_id!r}, so it can't make changes as you.")
    return user


def _as_user(sudo, user, action: str, fn):
    """Run fn(connection) as the user; a refusal by their ShotGrid permissions says so plainly."""
    try:
        return fn(sudo(user["login"]))
    except Exception as e:
        text = str(e)
        if "ermission" in text or "not allowed" in text.lower() or "not authorized" in text.lower():
            raise PermissionError(f"ShotGrid doesn't let {user['name']} {action}. ({text.strip()[:300]})") from None
        raise


def subject(user, author: str, entity: str) -> str:
    """ShotGrid's own default note subject, e.g. "Payson's Note on A_250"."""
    first = (user or {}).get("firstname") or ((user or {}).get("name") or author).split()[0]
    return f"{first}'s Note on {entity}"


MAX_DEPARTMENTS = 8


def _departments(req: dict) -> list:
    """[(task id, kickback)] from a note request, in order, each task once. The request names
    them as "departments": [{"task", "kickback"}], or as one "task" and "kickback"."""
    rows = req.get("departments")
    if rows is None:
        rows = [{"task": req.get("task"), "kickback": req.get("kickback")}]
    if not isinstance(rows, list) or not rows or len(rows) > MAX_DEPARTMENTS:
        raise ValueError(f"A note goes to 1 to {MAX_DEPARTMENTS} departments.")
    out = {}
    for r in rows:
        tid = int(r["task"])
        out[tid] = out.get(tid, False) or bool(r.get("kickback"))
    return list(out.items())


def note(sg, project, req: dict, sudo=None):
    """Create one review Note on a Version for one or more departments, addressed to whoever is
    assigned each chosen task.

    req: {"version", "departments": [{"task", "kickback"}], "text", "frame", "author", "priority", "as",
    "playlist"} (or one "task" and "kickback"). The text ends with a line naming the frame, the
    Version and the review playlist: "(frame 12 of A_140_v025, playlist Dailies 11-25, from BlendSketch)". "as" is the reviewer's BYU ID: the Note is created as them
    (sudo), so it's theirs in ShotGrid; without it, or when it's no one, the script creates it. Each task has to be on the Version's own shot, or be an asset
    department's (ASSET_STEPS) task on an asset; the note is then also about that asset, linked to
    it. The Note links the shot and/or assets, then the Version, and lists every task; its subject
    and Pipeline Step come from the first department. With kickback, that task's status becomes
    Kickback.
    """
    version_id = int(req["version"])
    text = str(req.get("text") or "").strip()
    if not text or len(text) > MAX_TEXT:
        raise ValueError(f"A note needs text, at most {MAX_TEXT} characters.")
    priority = req.get("priority") or "2"
    if priority not in PRIORITIES:
        raise ValueError(f"Unknown priority {priority!r}.")
    author = str(req.get("author") or "").strip()
    wanted = _departments(req)
    v = _version(sg, project, version_id)
    found = {t["id"]: t for t in sg.find("Task", [["project", "is", project], ["id", "in", [tid for tid, _ in wanted]]],
                                         ["content", "step", "task_assignees", "entity"])}
    depts, links, to = [], [], []
    for tid, kick in wanted:
        t = found.get(tid)
        on_asset = bool(t and t["entity"] and t["entity"]["type"] == "Asset")
        if on_asset:
            if (t["step"] or {}).get("name") not in ASSET_STEPS:
                raise LookupError(f"Notes on assets go to {', '.join(ASSET_STEPS)} only.")
        elif t is None or not t["entity"] or _ref(t["entity"]) != _ref(v["entity"]):
            raise LookupError(f"That department's task isn't on {v['entity'].get('name')} anymore.")
        if _ref(t["entity"]) not in [_ref(x) for x in links]:
            links.append(t["entity"])
        people = [u for u in t["task_assignees"] or [] if u["type"] == "HumanUser"]
        to += [u for u in people if _ref(u) not in [_ref(x) for x in to]]
        depts.append((t, people, on_asset, kick))
    user = user_for(sg, req["as"]) if req.get("as") else find_user(sg, author)
    frame = req.get("frame")
    sign = f"frame {frame} of {v['code']}" if frame is not None else v["code"]
    # no parentheses or line breaks: the line has to stay one "(... from BlendSketch)" to be found again
    playlist = " ".join(re.sub(r"[()]", "", str(req.get("playlist") or "")).split())
    if playlist:
        sign = f"{sign}, playlist {playlist}"
    if user is None and author:
        sign = f"{author}, {sign}"
    # the shot first (ShotGrid's own subject names the first link), then the assets
    links.sort(key=lambda e: e["type"] != v["entity"]["type"])
    first = depts[0][0]
    data = {
        "project": project,
        "subject": subject(user, author or "BlendSketch", first["entity"].get("name") or v["code"]),
        "content": f"{text}\n\n({sign}, from BlendSketch)",
        "note_links": [_ref(e) for e in links] + [{"type": "Version", "id": version_id}],
        "tasks": [{"type": "Task", "id": t["id"]} for t, *_ in depts],
        "addressings_to": [_ref(u) for u in to],
        "sg_priority": priority,
    }
    if first["step"]:
        data["sg_pipe_step"] = _ref(first["step"])
    if user is not None:
        data["user"] = _ref(user)
    if user is not None and sudo is not None:
        created = _as_user(sudo, user, "send notes", lambda s: s.create("Note", data, ["id"]))
    else:
        created = sg.create("Note", data, ["id"])
    out_depts = []
    for t, people, on_asset, kick in depts:
        d = {"task": t["content"] or "", "step": (t["step"] or {}).get("name") or "",
             "to": [u["name"] for u in people], "kickback": False}
        if on_asset:
            d["asset"] = t["entity"].get("name") or ""
        if kick:
            try:
                sg.update("Task", t["id"], {"sg_status_list": KICKBACK})
                d["kickback"] = True
            except Exception as e:  # the note is in; say the status didn't change instead of failing it all
                d["kickback_error"] = f"{type(e).__name__}: {e}"
        out_depts.append(d)
    out = {"id": created["id"], "priority": priority, "departments": out_depts}
    # the first department's fields at the top too, as for a note to one department
    out.update({k: out_depts[0][k] for k in ("task", "step", "to", "kickback", "asset") if k in out_depts[0]})
    errors = [f"{d['step']}: {d['kickback_error']}" for d in out_depts if d.get("kickback_error")]
    if errors:
        out["kickback_error"] = "\n".join(errors)
    return out


def _note_statuses(sg):
    """[(code, name)] of the Note status list, in ShotGrid's order."""
    codes = sg.schema_field_read("Note", "sg_status_list")["sg_status_list"]["properties"]["valid_values"]["value"]
    names = {r["code"]: r["name"] for r in sg.find("Status", [["code", "in", codes]], ["code", "name"])}
    return [[c, names.get(c) or c] for c in codes]


def _on_shot(v):
    """Filter: Notes linked to the Version's shot or to the Version itself."""
    return {"filter_operator": "any", "filters": [["note_links", "is", _ref(v["entity"])],
                                                  ["note_links", "is", {"type": "Version", "id": v["id"]}]]}


def shot_notes(sg, project, version_id: int):
    """The open (not Closed) review Notes on the Version's shot (and asset notes sent from its
    Versions), newest first, with the statuses a Note can have."""
    v = _version(sg, project, version_id)
    rows = sg.find("Note", [["project", "is", project], _on_shot(v), ["sg_note_type", "not_in", list(HIDDEN_NOTE_TYPES)],
                            ["sg_status_list", "is_not", CLOSED]],
                   ["subject", "content", "user", "created_at", "addressings_to", "sg_status_list", "sg_priority",
                    "tasks", "sg_pipe_step", "note_links"],
                   order=[{"field_name": "created_at", "direction": "desc"}], limit=MAX_NOTES)
    notes = [{"id": n["id"], "subject": n["subject"] or "", "content": n["content"] or "",
              "author": (n["user"] or {}).get("name") or "", "created": _iso(n["created_at"]),
              "to": [u["name"] for u in n["addressings_to"] or [] if u.get("name")],
              "status": n["sg_status_list"], "priority": n["sg_priority"],
              # one Pipeline Step can't name several departments; their tasks do
              "step": (n["sg_pipe_step"] or {}).get("name") or "" if len(n["tasks"] or []) < 2 else "",
              "task": ", ".join(t.get("name") or "" for t in n["tasks"] or []),
              "versions": [link["id"] for link in n["note_links"] or [] if link["type"] == "Version"],
              "assets": [link.get("name") or "" for link in n["note_links"] or [] if link["type"] == "Asset"]}
             for n in rows]
    return {"version": version_id, "entity": v["entity"].get("name"), "statuses": _note_statuses(sg), "notes": notes}


def note_status(sg, project, req: dict, sudo):
    """Set a Note's status as the reviewer. req: {"version", "note", "status", "as"}; the Note has to
    be on the Version's shot."""
    v = _version(sg, project, int(req["version"]))
    status = req.get("status")
    if status not in [c for c, _ in _note_statuses(sg)]:
        raise ValueError(f"Unknown note status {status!r}.")
    user = _acting(sg, req.get("as"))
    n = sg.find_one("Note", [["project", "is", project], ["id", "is", int(req["note"])], _on_shot(v)], ["sg_status_list"])
    if n is None:
        raise LookupError(f"That note isn't on {v['entity'].get('name')} anymore.")
    _as_user(sudo, user, "change this note's status", lambda s: s.update("Note", n["id"], {"sg_status_list": status}))
    return {"id": n["id"], "status": status}


SIGNATURE = re.compile(r"\n*(\([^()\n]*from BlendSketch\))\s*$")


def note_edit(sg, project, req: dict, sudo):
    """Change a Note's text and priority as the reviewer, keeping the "(frame 12 of ..., from
    BlendSketch)" line a note sent from BlendSketch ends with.

    req: {"version", "note", "text", "priority", "was", "as"}. "was" is the Note's content when the
    reviewer started editing; if it has changed in ShotGrid since, nothing is changed.
    """
    v = _version(sg, project, int(req["version"]))
    text = str(req.get("text") or "").strip()
    if not text or len(text) > MAX_TEXT:
        raise ValueError(f"A note needs text, at most {MAX_TEXT} characters.")
    priority = req.get("priority") or "2"
    if priority not in PRIORITIES:
        raise ValueError(f"Unknown priority {priority!r}.")
    user = _acting(sg, req.get("as"))
    n = sg.find_one("Note", [["project", "is", project], ["id", "is", int(req["note"])], _on_shot(v)],
                    ["content", "sg_priority"])
    if n is None:
        raise LookupError(f"That note isn't on {v['entity'].get('name')} anymore.")
    if (n["content"] or "") != (req.get("was") or ""):
        raise LookupError("Someone changed this note in ShotGrid since it was loaded. Refresh, then edit it again.")
    sig = SIGNATURE.search(n["content"] or "")
    content = f"{text}\n\n{sig.group(1)}" if sig else text
    _as_user(sudo, user, "edit this note",
             lambda s: s.update("Note", n["id"], {"content": content, "sg_priority": priority}))
    return {"id": n["id"], "content": content, "priority": priority}


def main(argv, stdin=None):
    src, cmd, *rest = argv
    sg, project = connect(src)

    def sudo(login):
        return connect(src, login)[0]
    if cmd == "playlists":
        return playlists(sg, project)
    if cmd == "versions":
        return versions(sg, project, int(rest[0]))
    if cmd == "entity_versions":
        return entity_versions(sg, project, int(rest[0]))
    if cmd == "shots":
        return shots(sg, project)
    if cmd == "shot_versions":
        return shot_versions(sg, project, int(rest[0]))
    if cmd == "tasks":
        return tasks(sg, project, int(rest[0]))
    if cmd == "assets":
        return assets(sg, project)
    if cmd == "note":
        return note(sg, project, json.loads((stdin or sys.stdin).read()), sudo)
    if cmd == "shot_notes":
        return shot_notes(sg, project, int(rest[0]))
    if cmd == "note_status":
        return note_status(sg, project, json.loads((stdin or sys.stdin).read()), sudo)
    if cmd == "whois":
        u = user_for(sg, rest[0])
        if u is None:
            raise LookupError(f"No one in ShotGrid has the BYU ID {rest[0]!r}.")
        return {"id": rest[0].strip().lower(), "name": u["name"]}
    if cmd == "note_edit":
        return note_edit(sg, project, json.loads((stdin or sys.stdin).read()), sudo)
    raise ValueError(f"Unknown command {cmd!r}")


if __name__ == "__main__":
    try:
        result = main(sys.argv[1:])
    except Exception as e:  # report every failure as JSON so the app can show it
        plain = isinstance(e, (PermissionError, LookupError, ValueError))  # these are written for people
        print(json.dumps({"error": str(e) if plain else f"{type(e).__name__}: {e}"}))
        sys.exit(1)
    print(json.dumps(result))
