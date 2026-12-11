"""Comments that become ShotGrid notes: sg_helper's tasks/note commands against a fake ShotGrid,
and the labels the apps show. Run: .venv/bin/python -m pytest tests"""

import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

from blendsketch import sg_helper, skd  # noqa: E402

PROJECT = {"type": "Project", "id": 1}
SHOT = {"type": "Shot", "id": 7841, "name": "A_140"}
OTHER_SHOT = {"type": "Shot", "id": 9999, "name": "B_010"}
PAYSON = {"type": "HumanUser", "id": 4248, "name": "Payson Dolbin", "login": "pdolbin@school.edu_artist", "firstname": "Payson"}
SHINNAE = {"type": "HumanUser", "id": 4246, "name": "Shinnae Lee", "login": "slee@school.edu", "firstname": "Shinnae"}
STEP_LGT = {"type": "Step", "id": 7, "name": "Lighting"}
STEP_FX = {"type": "Step", "id": 6, "name": "FX"}
STEP_SHD = {"type": "Step", "id": 346, "name": "Shading"}
STEP_RIG = {"type": "Step", "id": 505, "name": "Rigging"}
STEP_UV = {"type": "Step", "id": 600, "name": "UVs"}
MAILBOX = {"type": "Asset", "id": 13001, "name": "Mailbox"}
YOON = {"type": "Asset", "id": 13094, "name": "Mr. Yoon"}
HANNA = {"type": "HumanUser", "id": 4300, "name": "Hanna Song", "login": "hsong@school.edu", "firstname": "Hanna"}


class FakeSG:
    """Just enough of shotgun_api3.Shotgun for sg_helper's review-note calls."""

    def __init__(self, fail_update=False):
        self.versions = {38352: {"type": "Version", "id": 38352, "code": "A_140_v025_lighting", "entity": SHOT,
                                 "sg_task": {"type": "Task", "id": 55320, "name": "Final Lighting"}}}
        self.tasks = {
            55320: {"type": "Task", "id": 55320, "content": "Final Lighting", "step": STEP_LGT, "entity": SHOT,
                    "task_assignees": [SHINNAE], "sg_status_list": "rfr"},
            51072: {"type": "Task", "id": 51072, "content": "FX_2", "step": STEP_FX, "entity": SHOT,
                    "task_assignees": [], "sg_status_list": "ip"},
            51073: {"type": "Task", "id": 51073, "content": "FX_3", "step": STEP_FX, "entity": SHOT,
                    "task_assignees": [PAYSON, {"type": "Group", "id": 3, "name": "Lighters"}], "sg_status_list": "ip"},
            60000: {"type": "Task", "id": 60000, "content": "Elsewhere", "step": STEP_FX, "entity": OTHER_SHOT,
                    "task_assignees": [PAYSON], "sg_status_list": "ip"},
            70001: {"type": "Task", "id": 70001, "content": "Shading", "step": STEP_SHD, "entity": MAILBOX,
                    "task_assignees": [HANNA], "sg_status_list": "wtg"},
            70002: {"type": "Task", "id": 70002, "content": "Rig", "step": STEP_RIG, "entity": YOON,
                    "task_assignees": [PAYSON], "sg_status_list": "ip"},
            70003: {"type": "Task", "id": 70003, "content": "Facial Rig", "step": STEP_RIG, "entity": YOON,
                    "task_assignees": [], "sg_status_list": "wtg"},
            70004: {"type": "Task", "id": 70004, "content": "UVs", "step": STEP_UV, "entity": MAILBOX,
                    "task_assignees": [HANNA], "sg_status_list": "wtg"},
        }
        self.assets = {13001: {"id": 13001, "code": "Mailbox", "sg_subdirectory": "exterior", "sg_asset_type": "Set Piece"},
                       13094: {"id": 13094, "code": "Mr. Yoon", "sg_subdirectory": None, "sg_asset_type": "Character"}}
        self.users = [PAYSON, SHINNAE]
        self.notes = {
            1: {"id": 1, "subject": "Note from Editorial", "content": "Better contact", "user": SHINNAE,
                "created_at": None, "addressings_to": [PAYSON], "sg_status_list": "opn", "sg_priority": "2",
                "tasks": [], "sg_pipe_step": None, "note_links": [SHOT], "sg_note_type": None},
            2: {"id": 2, "subject": "A_140 anim published", "content": "", "user": None, "created_at": None,
                "addressings_to": [], "sg_status_list": "clsd", "sg_priority": "2", "tasks": [], "sg_pipe_step": None,
                "note_links": [SHOT], "sg_note_type": "Publish"},
            3: {"id": 3, "subject": "Elsewhere", "content": "", "user": None, "created_at": None, "addressings_to": [],
                "sg_status_list": "opn", "sg_priority": "2", "tasks": [], "sg_pipe_step": None,
                "note_links": [OTHER_SHOT], "sg_note_type": None},
        }
        self.created, self.updated, self.acted = [], [], []
        self.fail_update = fail_update

    @staticmethod
    def _id(filters):
        return next(f[2] for f in filters if isinstance(f, list) and f[0] == "id")

    def _on(self, note, filters):
        links = next(f["filters"] for f in filters if isinstance(f, dict))
        return any(sg_helper._ref(link) == f[2] for link in note["note_links"] for f in links)

    def find_one(self, entity, filters, fields):
        if entity == "Note":
            n = self.notes.get(self._id(filters))
            return n if n and self._on(n, filters) else None
        table = self.versions if entity == "Version" else self.tasks
        return table.get(self._id(filters))

    def schema_field_read(self, entity, field=None):
        return {field: {"properties": {"valid_values": {"value": ["opn", "ip", "clsd"]}}}}

    def find(self, entity, filters, fields, **kw):
        if entity == "Task" and any(f[0] == "step.Step.code" for f in filters):
            steps = next(f[2] for f in filters if f[0] == "step.Step.code")
            return [t for t in self.tasks.values() if t["entity"]["type"] == "Asset" and t["step"]["name"] in steps]
        if entity == "Asset":
            ids = next(f[2] for f in filters if f[0] == "id")
            return [{"type": "Asset", **self.assets[i]} for i in ids]
        if entity == "Task" and any(f[0] == "id" for f in filters):
            ids = next(f[2] for f in filters if f[0] == "id")
            return [self.tasks[i] for i in ids if i in self.tasks]
        if entity == "Task":
            ent = next(f[2] for f in filters if f[0] == "entity")
            return [t for t in self.tasks.values() if sg_helper._ref(t["entity"]) == ent]
        if entity == "Status":
            return [{"code": "opn", "name": "Open"}, {"code": "ip", "name": "In Progress"}, {"code": "clsd", "name": "Closed"}]
        if entity == "Note":
            hidden = next(f[2] for f in filters if isinstance(f, list) and f[0] == "sg_note_type")
            closed = next(f[2] for f in filters if isinstance(f, list) and f[0] == "sg_status_list")
            return [n for n in self.notes.values() if self._on(n, filters) and n["sg_note_type"] not in hidden
                    and n["sg_status_list"] != closed]
        if entity == "HumanUser":
            a = filters[1]["filters"][0][2].lower()
            return [u for u in self.users
                    if u["login"].lower() == a or u["login"].lower().startswith(a + "@") or u["name"].lower() == a]
        raise AssertionError(entity)

    def create(self, entity, data, fields):
        self.created.append((entity, data))
        return {"type": entity, "id": 25200}

    def update(self, entity, eid, data):
        if self.fail_update:
            raise RuntimeError("API update() CRUD ERROR")
        self.updated.append((entity, eid, data))
        table = self.notes if entity == "Note" else self.tasks
        table[eid].update(data)
        return table[eid]

    def sudo(self, login):
        """sg_helper's sudo(login): this ShotGrid, acting as login; logins in self.denied may not write."""
        return Acting(self, login)


class Acting:
    def __init__(self, sg, login):
        self.sg, self.login = sg, login

    def _check(self):
        if self.login in getattr(self.sg, "denied", ()):
            raise RuntimeError("API update() CRUD ERROR #5: Update failed for [Note.content]: Permission denied")
        self.sg.acted.append(self.login)

    def create(self, *a):
        self._check()
        return self.sg.create(*a)

    def update(self, *a):
        self._check()
        return self.sg.update(*a)


def req(**kw):
    return {"version": 38352, "task": 55320, "text": "Rim light is too hot", "frame": 12, "author": "pdolbin",
            "priority": "1", "kickback": False, **kw}


def test_tasks_lists_the_shots_departments_and_the_versions_own_task():
    out = sg_helper.tasks(FakeSG(), PROJECT, 38352)
    assert out["default"] == 55320 and out["entity"] == "A_140"
    assert [(t["step"], t["name"]) for t in out["tasks"]] == [("FX", "FX_2"), ("FX", "FX_3"), ("Lighting", "Final Lighting")]
    assert out["tasks"][2]["assignees"] == ["Shinnae Lee"]


def test_note_goes_to_the_tasks_artist_with_the_default_subject():
    sg = FakeSG()
    out = sg_helper.note(sg, PROJECT, req())
    (entity, data), = sg.created
    assert entity == "Note"
    assert data["subject"] == "Payson's Note on A_140"
    assert data["addressings_to"] == [{"type": "HumanUser", "id": 4246}]
    assert data["note_links"] == [{"type": "Shot", "id": 7841}, {"type": "Version", "id": 38352}]
    assert data["tasks"] == [{"type": "Task", "id": 55320}]
    assert data["sg_priority"] == "1" and data["sg_pipe_step"] == {"type": "Step", "id": 7}
    assert data["user"] == {"type": "HumanUser", "id": 4248}, "the Linux login finds the reviewer"
    assert data["content"].startswith("Rim light is too hot\n\n") and "frame 12 of A_140_v025_lighting" in data["content"]
    assert sg.updated == [], "no kickback unless asked"
    assert out == {"id": 25200, "task": "Final Lighting", "step": "Lighting", "to": ["Shinnae Lee"], "priority": "1",
                   "kickback": False, "departments": [
                       {"task": "Final Lighting", "step": "Lighting", "to": ["Shinnae Lee"], "kickback": False}]}


def test_kickback_sets_only_the_chosen_tasks_status():
    sg = FakeSG()
    out = sg_helper.note(sg, PROJECT, req(task=51073, kickback=True))
    assert sg.updated == [("Task", 51073, {"sg_status_list": "kbk"})]
    assert out["kickback"] and out["to"] == ["Payson Dolbin"], "groups aren't addressed as people"
    assert sg.tasks[55320]["sg_status_list"] == "rfr"


def test_a_failed_kickback_still_reports_the_sent_note():
    out = sg_helper.note(FakeSG(fail_update=True), PROJECT, req(kickback=True))
    assert out["id"] == 25200 and not out["kickback"] and "CRUD ERROR" in out["kickback_error"]


def test_the_note_names_the_review_playlist():
    sg = FakeSG()
    sg_helper.note(sg, PROJECT, req(playlist="Dailies (11/25)\nLighting"))
    content = sg.created[0][1]["content"]
    assert content.endswith("\n\n(frame 12 of A_140_v025_lighting, playlist Dailies 11/25 Lighting, from BlendSketch)")
    assert skd.note_text({"content": content}) == "Rim light is too hot", "still recognized as BlendSketch's line"


def test_unknown_reviewer_is_named_in_the_note_instead():
    sg = FakeSG()
    sg_helper.note(sg, PROJECT, req(author="guest reviewer"))
    data = sg.created[0][1]
    assert "user" not in data and data["subject"] == "guest's Note on A_140"
    assert "(guest reviewer, frame 12 of" in data["content"]


def test_refuses_a_task_on_another_shot_bad_priority_and_empty_text():
    for bad, err in ((req(task=60000), LookupError), (req(priority="urgent"), ValueError), (req(text="  "), ValueError)):
        sg = FakeSG()
        with pytest.raises(err):
            sg_helper.note(sg, PROJECT, bad)
        assert not sg.created and not sg.updated


def test_main_reads_the_note_request_from_stdin(monkeypatch):
    sg = FakeSG()
    monkeypatch.setattr(sg_helper, "connect", lambda src, login=None: (sg, PROJECT))
    out = sg_helper.main(["/src", "note"], io.StringIO(json.dumps(req())))
    assert out["id"] == 25200 and sg.created


def test_department_labels_name_the_task_only_when_a_department_has_several():
    tasks = sg_helper.tasks(FakeSG(), PROJECT, 38352)["tasks"]
    assert [label for _, label in skd.task_labels(tasks)] == [
        "FX · FX_2 — nobody assigned", "FX · FX_3 — Payson Dolbin, Lighters", "Lighting — Shinnae Lee"]


def test_note_summary_and_record():
    rec = skd.note_record({"id": 5, "step": "Lighting", "task": "Final Lighting", "to": ["Shinnae Lee"],
                           "priority": "1", "kickback": True, "kickback_error": None})
    assert rec == {"id": 5, "step": "Lighting", "task": "Final Lighting", "to": ["Shinnae Lee"], "priority": "1",
                   "kickback": True}
    assert skd.note_summary(rec) == "ShotGrid note to Shinnae Lee (Lighting) · Priority 1 · Kickback"


def test_send_note_passes_the_request_to_the_helper(monkeypatch):
    seen = {}
    monkeypatch.setattr(skd, "_helper", lambda *a, stdin=None: seen.update(args=a, stdin=stdin) or {"id": 1})
    skd.send_note(38352, [{"task": 55320, "kickback": True}, {"task": 70001}], "hi", 12, "Payson", "cb", as_id="pdolbin")
    assert seen == {"args": ("note",), "stdin": {
        "version": 38352, "departments": [{"task": 55320, "kickback": True}, {"task": 70001, "kickback": False}],
        "text": "hi", "frame": 12, "author": "Payson", "priority": "cb", "as": "pdolbin", "playlist": ""}}
    with pytest.raises(skd.SKDError):
        skd.send_note(38352, [{"task": 55320}], "hi", 12, "pdolbin", "urgent")


def test_shot_notes_lists_review_notes_on_the_shot_only():
    out = sg_helper.shot_notes(FakeSG(), PROJECT, 38352)
    assert out["entity"] == "A_140" and out["statuses"] == [["opn", "Open"], ["ip", "In Progress"], ["clsd", "Closed"]]
    assert [n["id"] for n in out["notes"]] == [1], "not publish notes, not other shots' notes"
    sg = FakeSG()
    sg.notes[1]["sg_status_list"] = "clsd"
    assert sg_helper.shot_notes(sg, PROJECT, 38352)["notes"] == [], "not closed notes"
    assert out["notes"][0]["author"] == "Shinnae Lee" and out["notes"][0]["to"] == ["Payson Dolbin"]


def test_note_status_changes_only_notes_on_the_shot_to_known_statuses_as_the_reviewer():
    sg = FakeSG()
    me = {"version": 38352, "as": "pdolbin"}
    assert sg_helper.note_status(sg, PROJECT, {**me, "note": 1, "status": "ip"}, sg.sudo) == {"id": 1, "status": "ip"}
    assert sg.notes[1]["sg_status_list"] == "ip" and sg.acted == ["pdolbin@school.edu_artist"], "as the reviewer"
    for bad, err in (({"note": 3, "status": "clsd"}, LookupError), ({"note": 1, "status": "done"}, ValueError),
                     ({"note": 1, "status": "clsd", "as": "nobody"}, PermissionError),
                     ({"note": 1, "status": "clsd", "as": None}, PermissionError)):
        with pytest.raises(err):
            sg_helper.note_status(sg, PROJECT, {**me, **bad}, sg.sudo)
    sg.denied = {"slee@school.edu"}
    with pytest.raises(PermissionError, match="doesn't let Shinnae Lee change this note's status"):
        sg_helper.note_status(sg, PROJECT, {**me, "note": 1, "status": "clsd", "as": "slee"}, sg.sudo)
    assert sg.updated == [("Note", 1, {"sg_status_list": "ip"})]


def test_notes_are_created_as_the_reviewer_when_their_byu_id_is_known():
    sg = FakeSG()
    sg_helper.note(sg, PROJECT, req(**{"as": "slee", "author": "Shinnae"}), sg.sudo)
    (_, data), = sg.created
    assert sg.acted == ["slee@school.edu"] and data["user"] == {"type": "HumanUser", "id": 4246}
    assert data["subject"] == "Shinnae's Note on A_140"
    sg = FakeSG()
    sg_helper.note(sg, PROJECT, req(**{"as": "nobody"}), sg.sudo)
    assert sg.created and not sg.acted and "user" not in sg.created[0][1], "an unknown BYU ID: the script sends it"
    sg = FakeSG()
    sg.denied = {"slee@school.edu"}
    with pytest.raises(PermissionError):
        sg_helper.note(sg, PROJECT, req(**{"as": "slee"}), sg.sudo)
    assert not sg.created and not sg.updated, "no note, no kickback"


def test_note_edit_keeps_the_blendsketch_line_and_follows_permissions():
    sg = FakeSG()
    sg.notes[1]["content"] = "Rim hot\n\n(frame 12 of A_140_v025_lighting, from BlendSketch)"
    edit = {"version": 38352, "note": 1, "text": " Rim is still hot ", "priority": "1", "as": "pdolbin",
            "was": sg.notes[1]["content"]}
    out = sg_helper.note_edit(sg, PROJECT, edit, sg.sudo)
    assert out == {"id": 1, "content": "Rim is still hot\n\n(frame 12 of A_140_v025_lighting, from BlendSketch)",
                   "priority": "1"}
    assert sg.notes[1]["content"] == out["content"] and sg.notes[1]["sg_priority"] == "1"
    assert sg.acted == ["pdolbin@school.edu_artist"]
    with pytest.raises(LookupError, match="changed this note"):
        sg_helper.note_edit(sg, PROJECT, edit, sg.sudo)  # "was" is stale now
    edit["was"] = sg.notes[1]["content"]
    for bad, err in (({"note": 3}, LookupError), ({"text": " "}, ValueError), ({"priority": "9"}, ValueError),
                     ({"as": "nobody"}, PermissionError)):
        with pytest.raises(err):
            sg_helper.note_edit(sg, PROJECT, {**edit, **bad}, sg.sudo)
    sg.denied = {"pdolbin@school.edu_artist"}
    with pytest.raises(PermissionError, match="doesn't let Payson Dolbin edit this note"):
        sg_helper.note_edit(sg, PROJECT, edit, sg.sudo)
    sg.notes[1]["content"] = edit["was"] = "Written in ShotGrid"
    sg.denied = set()
    assert sg_helper.note_edit(sg, PROJECT, {**edit, "text": "Rewritten"}, sg.sudo)["content"] == "Rewritten"


def test_edit_note_and_status_send_this_machines_byu_id(monkeypatch):
    seen = []
    monkeypatch.setattr(skd, "_helper", lambda *a, stdin=None: seen.append((a, stdin)) or {"id": 1})
    monkeypatch.setattr(skd, "byu_id", lambda: "pdolbin")
    skd.edit_note(38352, 1, "hi", "cb", "old")
    skd.set_note_status(38352, 1, "clsd")
    skd.set_note_status(38352, 1, "clsd", as_id="slee")
    assert seen == [(("note_edit",), {"version": 38352, "note": 1, "text": "hi", "priority": "cb", "was": "old", "as": "pdolbin"}),
                    (("note_status",), {"version": 38352, "note": 1, "status": "clsd", "as": "pdolbin"}),
                    (("note_status",), {"version": 38352, "note": 1, "status": "clsd", "as": "slee"})]


def test_note_text_and_frames():
    assert skd.note_text({"content": "Rim hot\n\n(frame 12 of A_140_v025, from BlendSketch)"}) == "Rim hot"
    assert skd.note_text({"content": "(1058-1059) blink"}) == "(1058-1059) blink"
    item = {"comments": {"a": {"frame": 4, "deleted": False, "sg_note": {"id": 9}},
                         "b": {"frame": 5, "deleted": True, "sg_note": {"id": 10}}, "c": {"frame": 6, "deleted": False}}}
    assert skd.note_frames(item) == {9: 4}


def test_tasks_offer_the_asset_departments():
    out = sg_helper.tasks(FakeSG(), PROJECT, 38352)
    assert out["asset_steps"] == ["Modeling", "Rigging", "Shading"]


def test_assets_lists_asset_department_tasks_by_group():
    out = sg_helper.assets(FakeSG(), PROJECT)
    assert [(a["name"], a["group"]) for a in out["assets"]] == [("Mailbox", "Exterior"), ("Mr. Yoon", "Character")]
    assert [t["name"] for t in out["assets"][0]["tasks"]] == ["Shading"], "UVs isn't an asset department for notes"
    assert [t["name"] for t in out["assets"][1]["tasks"]] == ["Facial Rig", "Rig"]


def test_an_asset_note_is_about_the_asset_and_kicks_back_its_task():
    sg = FakeSG()
    out = sg_helper.note(sg, PROJECT, req(task=70001, kickback=True))
    (_, data), = sg.created
    assert data["subject"] == "Payson's Note on Mailbox"
    assert data["note_links"] == [{"type": "Asset", "id": 13001}, {"type": "Version", "id": 38352}]
    assert data["addressings_to"] == [{"type": "HumanUser", "id": 4300}] and data["sg_pipe_step"] == {"type": "Step", "id": 346}
    assert "frame 12 of A_140_v025_lighting" in data["content"]
    assert sg.updated == [("Task", 70001, {"sg_status_list": "kbk"})]
    assert out["asset"] == "Mailbox" and out["step"] == "Shading" and out["kickback"]


def test_refuses_an_asset_task_outside_the_asset_departments():
    with pytest.raises(LookupError):
        sg_helper.note(FakeSG(), PROJECT, req(task=70004))


def test_asset_groups_and_choices():
    assets = sg_helper.assets(FakeSG(), PROJECT)["assets"]
    assert skd.asset_groups(assets, "Rigging") == ["Character"]
    assert skd.asset_groups(assets, "Shading") == ["Exterior"], "only groups with an asset in the department"
    assert skd.asset_choices(assets, "Rigging", "Character") == [
        (70003, "Mr. Yoon · Facial Rig — nobody assigned"), (70002, "Mr. Yoon · Rig — Payson Dolbin")]
    assert skd.asset_choices(assets, "Shading", "Exterior") == [(70001, "Mailbox — Hanna Song")]
    rec = skd.note_record({"id": 5, "step": "Shading", "task": "Shading", "to": ["Hanna Song"], "priority": "1",
                           "kickback": True, "asset": "Mailbox"})
    assert rec["asset"] == "Mailbox"
    assert skd.note_summary(rec) == "ShotGrid note to Hanna Song (Shading · Mailbox) · Priority 1 · Kickback"
    assert "asset" not in skd.note_record({"id": 5})


def test_one_note_can_go_to_a_shot_department_and_an_asset_department():
    sg = FakeSG()
    out = sg_helper.note(sg, PROJECT, req(departments=[{"task": 70001, "kickback": True}, {"task": 55320, "kickback": False},
                                                       {"task": 51073}, {"task": 70001}]))
    (_, data), = sg.created
    assert data["tasks"] == [{"type": "Task", "id": 70001}, {"type": "Task", "id": 55320}, {"type": "Task", "id": 51073}], \
        "each task once"
    assert data["note_links"] == [{"type": "Shot", "id": 7841}, {"type": "Asset", "id": 13001}, {"type": "Version", "id": 38352}]
    assert data["addressings_to"] == [{"type": "HumanUser", "id": 4300}, {"type": "HumanUser", "id": 4246},
                                      {"type": "HumanUser", "id": 4248}]
    assert data["subject"] == "Payson's Note on Mailbox" and data["sg_pipe_step"] == {"type": "Step", "id": 346}, \
        "the first department names it"
    assert sg.updated == [("Task", 70001, {"sg_status_list": "kbk"})], "kickback only where it was ticked"
    assert [(d["step"], d.get("asset"), d["kickback"]) for d in out["departments"]] == [
        ("Shading", "Mailbox", True), ("Lighting", None, False), ("FX", None, False)]
    rec = skd.note_record(out)
    assert rec["to"] == ["Hanna Song", "Shinnae Lee", "Payson Dolbin"] and rec["kickback"] and len(rec["departments"]) == 3
    assert skd.note_summary(rec) == ("ShotGrid note to Hanna Song (Shading · Mailbox, Kickback), Shinnae Lee (Lighting), "
                                     "Payson Dolbin (FX) · Priority 1")


def test_a_note_refuses_too_many_departments_or_none():
    for depts in ([], [{"task": 55320}] * (sg_helper.MAX_DEPARTMENTS + 1)):
        with pytest.raises(ValueError):
            sg_helper.note(FakeSG(), PROJECT, req(departments=depts))
    with pytest.raises(LookupError):
        sg_helper.note(FakeSG(), PROJECT, req(departments=[{"task": 55320}, {"task": 60000}]))


# ---------------------------------------------------------------- comparing versions

def _version(vid, code, created, task=None, step=None, entity=SHOT, user=SHINNAE):
    return {"type": "Version", "id": vid, "code": code, "entity": entity, "user": user,
            "sg_task": task, "description": None, "sg_path_to_frames": None, "sg_path_to_movie": f"/x/{code}.mov",
            "sg_uploaded_movie": None, "created_at": created, "sg_task.Task.step": step}


def test_entity_versions_lists_the_shots_versions_newest_first():
    import datetime as dt
    sg = FakeSG()
    rows = [_version(38352, "A_140_v025_lighting", dt.datetime(2026, 11, 20), step=STEP_LGT),
            _version(38001, "A_140_v023_lighting", dt.datetime(2026, 11, 2), step=STEP_LGT),
            _version(37000, "A_140_anim_v004", dt.datetime(2026, 10, 1), user=PAYSON)]
    seen = {}

    def find(entity, filters, fields, **kw):
        seen.update(entity=entity, filters=filters, fields=fields, kw=kw)
        return rows
    sg.find = find
    out = sg_helper.entity_versions(sg, PROJECT, 38352)
    assert seen["entity"] == "Version" and ["entity", "is", {"type": "Shot", "id": 7841}] in seen["filters"]
    assert seen["kw"]["order"] == [{"field_name": "created_at", "direction": "desc"}]
    assert out["entity"] == "A_140" and out["entity_type"] == "Shot" and out["version"] == 38352
    assert [(v["id"], v["step"], v["artist"]) for v in out["versions"]] == [
        (38352, "Lighting", "Shinnae Lee"), (38001, "Lighting", "Shinnae Lee"), (37000, "", "Payson Dolbin")]
    assert out["versions"][1]["paths"] == ["/x/A_140_v023_lighting.mov"]


def test_sg_playlist_id_only_for_playlists_opened_from_shotgrid():
    class P:
        def __init__(self, pid):
            self.data = {"id": pid}
    assert skd.sg_playlist_id(P("sg_playlist_4812")) == 4812
    assert skd.sg_playlist_id(P("3f2a9c1e")) is None


def test_footage_prefers_disk_then_the_cached_upload(tmp_path, monkeypatch):
    disk = tmp_path / "A_140_v023.mov"
    disk.write_bytes(b"x")
    assert skd.footage({"id": 1, "code": "v", "paths": [str(disk)]}, "v", lambda *a: None, lambda: False) == str(disk)
    monkeypatch.setattr(skd, "MEDIA_CACHE", str(tmp_path / "cache"))
    got = []
    monkeypatch.setattr(skd, "download", lambda url, dest, progress, cancelled: got.append((url, dest)) or True)
    v = {"id": 2, "code": "v2", "paths": [], "movie": {"name": "v2.mp4", "url": "https://sg/v2"}}
    assert skd.footage(v, "v2", lambda *a: None, lambda: False) == str(tmp_path / "cache" / "2" / "v2.mp4")
    assert got == [("https://sg/v2", str(tmp_path / "cache" / "2" / "v2.mp4"))]
    with pytest.raises(skd.SKDError):
        skd.footage({"id": 3, "code": "v3", "paths": [], "movie": None}, "v3", lambda *a: None, lambda: False)


# ---------------------------------------------------------------- the Shots tab

def test_shots_lists_the_projects_shots_with_their_sequence():
    sg = FakeSG()
    seen = {}

    def find(entity, filters, fields, **kw):
        seen.update(entity=entity, filters=filters)
        return [{"id": 7841, "code": "A_140", "sg_sequence": {"type": "Sequence", "id": 3, "name": "A"}, "sg_status_list": "ip"},
                {"id": 7900, "code": None, "sg_sequence": None, "sg_status_list": None}]
    sg.find = find
    out = sg_helper.shots(sg, PROJECT)
    assert seen["entity"] == "Shot" and ["project", "is", PROJECT] in seen["filters"]
    assert out == [{"id": 7841, "code": "A_140", "sequence": "A", "status": "ip"},
                   {"id": 7900, "code": "Shot 7900", "sequence": "", "status": ""}]


def test_shot_versions_lists_one_shots_versions_newest_first():
    import datetime as dt
    sg = FakeSG()
    sg.find_one = lambda entity, filters, fields: {"id": 7841, "code": "A_140"} if ["id", "is", 7841] in filters else None
    seen = {}

    def find(entity, filters, fields, **kw):
        seen.update(entity=entity, filters=filters, kw=kw)
        return [_version(38352, "A_140_v025_lighting", dt.datetime(2026, 11, 20), step=STEP_LGT)]
    sg.find = find
    out = sg_helper.shot_versions(sg, PROJECT, 7841)
    assert ["entity", "is", {"type": "Shot", "id": 7841}] in seen["filters"]
    assert seen["kw"]["order"] == [{"field_name": "created_at", "direction": "desc"}]
    assert out["shot"] == {"id": 7841, "code": "A_140"}
    assert [(v["id"], v["step"], v["shot"]) for v in out["versions"]] == [(38352, "Lighting", "A_140")]
    with pytest.raises(LookupError):
        sg_helper.shot_versions(sg, PROJECT, 1)


def test_fetch_shots_sorts_by_sequence_then_name(monkeypatch):
    monkeypatch.setattr(skd, "_helper", lambda *a, **kw: [
        {"id": 3, "code": "B_010", "sequence": "B", "status": ""}, {"id": 1, "code": "x_loose", "sequence": "", "status": ""},
        {"id": 2, "code": "A_140", "sequence": "A", "status": ""}, {"id": 4, "code": "A_020", "sequence": "A", "status": ""}])
    assert [s["code"] for s in skd.fetch_shots()] == ["A_020", "A_140", "B_010", "x_loose"]


def test_version_labels_and_departments():
    this_year = __import__("datetime").date.today().year
    v = {"id": 1, "code": "A_140_v025", "step": "Lighting", "artist": "Shinnae Lee", "created": f"{this_year}-11-20T10:00:00"}
    assert skd.version_label(v) == "Lighting · Shinnae Lee · Nov 20"
    assert skd.version_label({"id": 2, "code": "x", "task": "anim", "created": "2024-10-01T10:00:00"}) == "anim · Oct 1, 2024"
    assert skd.version_label({"id": 3, "code": "x"}) == ""
    assert skd.version_steps([v, {"step": "Animation"}, {"step": ""}, {"task": "comp"}, v]) == ["Animation", "comp", "Lighting"]


def test_a_shots_review_file(tmp_path, monkeypatch):
    from blendsketch.playlist import Playlist
    monkeypatch.setattr(skd, "REVIEW_DIR", str(tmp_path))
    path = skd.shot_notes_path(7841)
    assert path == str(tmp_path / "shots" / "sg_shot_7841.bsplaylist")
    pl = Playlist.create(path, "A_140", "dana", pid=skd.shot_file_id(7841), write=False)
    assert not os.path.exists(path), "not written until a Version is opened"
    assert skd.sg_shot_id(pl) == 7841 and skd.sg_playlist_id(pl) is None
    movie = tmp_path / "A_140_v025.mov"
    movie.write_bytes(b"x")
    v = {"id": 38352, "code": "A_140_v025", "shot": "A_140", "artist": "Shinnae Lee"}
    info = {"width": 1920, "height": 1080, "fps": 24, "frames": 48}
    item = skd.add_version(pl, v, str(movie), info, "dana")
    assert item["id"] == "sg38352" and item["label"] == "A_140_v025"
    assert item["sg"] == {"version_id": 38352, "code": "A_140_v025", "shot": "A_140", "artist": "Shinnae Lee"}
    item["comments"]["c1"] = {"id": "c1", "frame": 3, "text": "keep", "deleted": False}
    other = tmp_path / "cache.mp4"
    other.write_bytes(b"y")
    again = skd.add_version(pl, v, str(other), info, "dana")
    assert again is item and len(pl.items()) == 1 and item["comments"]["c1"]["text"] == "keep", "the same clip, relinked"
    assert pl.resolve(item, []) == str(other)
    skd.ensure_shots_dir()
    pl.save()
    assert Playlist.open(path).item("sg38352")["sg"]["version_id"] == 38352
