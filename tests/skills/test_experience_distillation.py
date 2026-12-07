import json

import pytest

from team_skills.evolution.experience.distillation import distill
from team_skills.evolution.experience.notes import experience_filename, review_bundle
from team_skills.evolution.experience.recurrence import recurring_experiences, recurring_query_context


@pytest.mark.asyncio
async def test_automatic_distillation_reviews_two_turn_correction_without_praise():
    class Model:
        async def chat(self, messages, **kwargs):
            payload = json.loads(messages[1]["content"])
            followup = next(row for row in payload["signals"] if row["kind"] == "followup")
            assert followup["user"] == "只讲错题，按错因给练习"
            return json.dumps({"notes": [{
                "title": "错题按错因安排练习", "when": "根据批改试卷制作讲评",
                "procedure": "先定位学生错因，再匹配针对性练习",
                "check": "片尾练习能对应前面讲过的错因", "signal_ids": [followup["id"]],
            }]})

    [note] = await distill(Model(), name="video-studio", published={"SKILL.md": b"# Teaching design"},
                           sessions=[{"session_id": "paper", "turns": [
                               {"prompt_text": "做试卷讲评"},
                               {"prompt_text": "只讲错题，按错因给练习"},
                           ]}])
    assert note["sources"] == [{"session_id": "paper", "turn": 2}]


def reviewed(*prompts):
    return [{"prompt_text": text} for text in (*prompts, *(
        ["先看一下预览"] if len(prompts) == 1 else []
    ), "这版做得很好")]


@pytest.mark.asyncio
async def test_short_requests_survive_extraction_and_only_independent_openings_reach_planning():
    path = "references/experience/路线地图.md"
    skill_md = "# Map production\n核对地图上的路线节点与方向。"
    published = {"SKILL.md": skill_md.encode(), path: "# 路线地图\n核对地图上的路线节点与方向。".encode()}
    sessions = [
        {"session_id": sid, "_independent_session_id": parent, "turns": reviewed(query)}
        for sid, parent, query in [
            ("case-a", "parent-a", "用地图讲清历史撤退时的跨海路线"),
            ("case-a-split", "parent-a", "用地图讲清历史撤退时的跨海路线"),
            ("case-b", "parent-b", "用动画地图解释另一场跨海撤退"),
        ]
    ]

    class Model:
        async def chat(self, messages, **kwargs):
            data = json.loads(messages[1]["content"])
            assert path in data["existing_notes"]
            openings = [row for row in data["signals"] if row["kind"] == "opening_request"]
            assert len(openings) == 3
            return json.dumps({"notes": [{
                "title": "路线地图", "when": "历史跨海撤退以地图为主要讲解画面",
                "procedure": "核对地图上的路线节点与方向", "check": "代表帧可见正确的起点、终点和方向",
                "signal_ids": [row["id"] for row in openings],
            }]})

    [note] = await distill(Model(), name="map", sessions=sessions, published=published)
    assert "历史跨海撤退以地图为主要讲解画面" in note["markdown"]
    batch = {"sources": [{"path": path, "sources": note["sources"]}]}
    assert recurring_experiences(batch, published, sessions[:2]) == []
    leads = recurring_experiences(batch, published, sessions)
    assert leads[0]["independent_sessions"] == 2
    queries = recurring_query_context(leads, sessions)
    assert len(queries[path]) == 2
    assert {entry["opening_request"] for entry in queries[path]} == {
        "用地图讲清历史撤退时的跨海路线", "用动画地图解释另一场跨海撤退",
    }


@pytest.mark.asyncio
async def test_automatic_distillation_keeps_implemented_route_and_later_review_without_user_signals():
    class Model:
        async def chat(self, messages, **kwargs):
            payload = json.loads(messages[1]["content"])
            build, praise, critique = payload["signals"]
            assert payload["opening_requests"] == {
                praise["id"]: "讲解沿海撤离路线", critique["id"]: "讲解沿海撤离路线",
            }
            assert build["kind"] == "production"
            assert critique["user"] == "近景港口的质感和前后不一致"
            receipts = json.dumps(build["production_receipts"], ensure_ascii=False)
            assert "MapLibre" in receipts and "Terrarium" in receipts and "rendered: 120" in receipts
            assert "/mnt/skills/example/scripts/render" in receipts
            assert "Cesium" not in receipts and "Leaflet" not in receipts and "WebGL" not in receipts
            assert any("WebGL rendered: 0" in error for error in build["tool_errors"])
            return json.dumps({"notes": [{
                "title": "高程沙盘与港口近景分工", "when": "以真实地形讲解空间关系",
                "procedure": "用 MapLibre 加载 Terrarium 高程制作全景沙盘",
                "check": "抽帧核对地形起伏可见，并检查近景材质与前后镜头一致",
                "signal_ids": [build["id"], critique["id"]],
            }]})

    results = [
        {"tool_name": "Bash", "tool_call_id": "failed", "content": "exit_code: 1\nCesium setup failed"},
        {"tool_name": "task_get", "content": '{"status":"failed","description":"WebGL rendered: 0"}'},
        {"tool_name": "Read", "tool_call_id": "guide", "content": "Leaflet is available"},
        {"tool_name": "Bash", "tool_call_id": "render", "content": "rendered: 120 frames; decode passed"},
        *({"tool_name": "Bash", "content": "done"} for _ in range(7)),
    ]
    calls = [{"id": key, "function": {"arguments": json.dumps(args)}} for key, args in [
        ("guide", {"file_path": "/mnt/skills/example/SKILL.md"}),
        ("render", {"command": "python /mnt/skills/example/scripts/render MapLibre from local Terrarium DEM"}),
    ]]
    notes = await distill(Model(), name="video", sessions=[{"session_id": "archived-terrain", "turns": [
        {"prompt_text": "讲解沿海撤离路线", "tool_calls": calls, "tool_results": results},
        {"prompt_text": "近景港口的质感和前后不一致"},
        {"prompt_text": "这版做得很好"},
    ]}], published={"SKILL.md": b"# Manual"})
    assert notes[0]["sources"] == [{"session_id": "archived-terrain", "turn": 1},
                                   {"session_id": "archived-terrain", "turn": 2}]


@pytest.mark.asyncio
async def test_distillation_prioritizes_business_time_over_ingest_time():
    sessions = [
        {"session_id": "old", "business_time": "2026-11-26T10:00:00+08:00",
         "ingested_at": "2026-11-29T00:00:00Z", "turns": reviewed("old")},
        {"session_id": "unknown", "ingested_at": "2026-11-30T00:00:00Z",
         "turns": reviewed("unknown")},
        {"session_id": "new", "business_time": "2026-11-27T02:00:00Z",
         "ingested_at": "2026-11-27T03:00:00Z", "turns": reviewed("early", "follow-up")},
    ]

    class Model:
        async def chat(self, messages, **kwargs):
            payload = json.loads(messages[1]["content"])
            signals = payload["signals"]
            assert [s["case"] for s in signals[:3]] == ["new", "old", "unknown"]
            assert [s["user"] for s in signals if s["kind"] == "opening_request"] == ["early", "old", "unknown"]
            return '{"notes":[]}'

    assert await distill(Model(), name="video", sessions=sessions, published={"SKILL.md": b"# Manual"}) == []


@pytest.mark.asyncio
async def test_optional_experience_can_use_one_session_and_keeps_source_outside_markdown():
    quote = "The minimap should turn with the player."
    session = {"session_id": "sesn-example", "turns": reviewed(quote)}
    published = {"SKILL.md": b"# Current instructions"}

    class Model:
        async def chat(self, messages, **kwargs):
            payload = json.loads(messages[1]["content"])
            assert payload["skill_md"] == "# Current instructions"
            [opening] = [row for row in payload["signals"] if row["kind"] == "opening_request"]
            note = {"title": "Direction", "when": "Games with a map overlay",
                    "procedure": "Try syncing the overlay to the shot", "check": "Compare heading at turns",
                    "signal_ids": [opening["id"], "invented"]}
            return json.dumps({"notes": [
                {**note, "title": quote},
                {**note, "procedure": "access_token=abcdefghijklmnop"},
                {**note, "title": "Ungrounded", "signal_ids": ["invented"]},
                {**note, "when": "用户明确要求小地图跟随时"},
                note, note,
            ]})

    notes = await distill(Model(), name="video", sessions=[session], published=published)
    assert len(notes) == 1 and quote not in notes[0]["markdown"]
    assert notes[0]["path"] == "references/experience/Direction.md"
    assert "sesn-example" not in notes[0]["markdown"]
    assert notes[0]["sources"] == [{"session_id": "sesn-example", "turn": 1}]
    assert review_bundle(published, notes, max_file_bytes=4096) == (None, "missing_optional_entry")
    published["SKILL.md"] += b"\nOptional: references/experience/\n"
    bundle, state = review_bundle(published, notes, max_file_bytes=4096)
    assert state == "ready_for_review"
    assert bundle[notes[0]["path"]] == notes[0]["markdown"].encode()
    assert bundle["SKILL.md"].startswith(published["SKILL.md"])
    assert f"({notes[0]['path']})　适用场景：Games with a map overlay".encode() in bundle["SKILL.md"]
    assert review_bundle(bundle, notes, max_file_bytes=4096) == (None, "already_covered")


def test_readable_note_names_remove_path_characters_and_suffix_collisions():
    used = set()
    assert experience_filename("科技感音效：卡点/节奏", used) == "references/experience/科技感音效卡点节奏.md"
    assert experience_filename("科技感音效：卡点/节奏", used) == "references/experience/科技感音效卡点节奏-2.md"
    assert experience_filename("  ..  ", used) == "references/experience/experience.md"
    assert experience_filename("a" * 200, used).split("/")[-1] == "a" * 60 + ".md"


@pytest.mark.asyncio
async def test_coverage_keeps_late_signals_and_independent_checks_instead_of_six_note_cap():
    session = {"session_id": "multi-requirement",
               "turns": [{"prompt_text": f"source material {i}"} for i in range(85)]}
    received = []

    class Model:
        async def chat(self, messages, **kwargs):
            payload = json.loads(messages[1]["content"])
            rows = payload["signals"]
            received.extend(x["id"] for x in rows)
            return json.dumps({"notes": [
                {"title": f"Check {row['turn']}", "when": "Interactive effects", "procedure": "Measure the event",
                 "check": "Check the rendered time alignment", "signal_ids": [row["id"]]} for row in rows
            ]})

    notes = await distill(Model(), name="video", sessions=[session], published={"SKILL.md": b"# Manual"})
    assert len(received) == len(set(received)) == len(notes) == 85
    assert {note["sources"][0]["turn"] for note in notes} == set(range(1, 86))


@pytest.mark.asyncio
async def test_distillation_keeps_the_playbook_in_a_single_model_step():
    duty = "按发票与账单核对结算，标出重复和未匹配的记录。"
    procedure = (
        "1. 按供应商和发票号做联合匹配，金额只用于核对。\n"
        "2. 同一键下有多条记录时暂停自动配对，保留重复组。\n"
        "3. 将单边出现的发票列为未匹配，留给人工复核。"
    )

    class Model:
        async def chat(self, messages, **kwargs):
            payload = json.loads(messages[1]["content"])
            assert duty in payload["skill_md"]
            [opening] = [row for row in payload["signals"] if row["kind"] == "opening_request"]
            when = "发票和账单同时含供应商及发票号"
            return json.dumps({"notes": [
                {"title": "发票用联合键匹配并隔离重复", "when": when, "procedure": procedure,
                 "check": "分别抽一个正常键、重复键和单边键，确认只有正常键进入自动对账。",
                 "signal_ids": [opening["id"]]},
            ]})

    published = {"SKILL.md": f"# 财务对账\n\n{duty}\n\n按需查阅 references/experience/。\n".encode()}
    sessions = [{"session_id": "invoice-case",
                 "turns": reviewed("匹配条件是供应商与发票号；重复和单边记录都另外核对")}]
    [note] = await distill(Model(), name="reconcile", sessions=sessions, published=published)
    bundle, status = review_bundle(published, [note], max_file_bytes=8_192)
    assert status == "ready_for_review"
    assert procedure.encode() in bundle[note["path"]]
    assert "适用场景：发票和账单同时含供应商及发票号" in bundle["SKILL.md"].decode()
