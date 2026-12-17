"""Task Force Ideas agent protocol (`studio/force_idea_agent.py`): the prompt (marker, mode, team, conversation,
drafts, safety), discuss and plan answers, drafts validated like a launch, malformed and invalid answers sent back
a bounded number of times, provider failures as API errors. The agent CLI is stubbed: no live call."""
import asyncio
import json

import pytest

from backend.app.errors import ApiError
from backend.app.studio import force_idea_agent as fia
from backend.app.studio import planner


def force(**kw):
    f = {"id": "engineering-team", "name": "Engineering team", "version": 1, "manager": "manager",
         "pools": [{"id": "engineers", "name": "Engineers", "template": "engineer", "min": 0, "max": 3,
                    "concurrency": 3, "overrides": {"3": "engineer-reviewed"}},
                   {"id": "qa", "name": "QA", "template": "qa", "min": 0, "max": 1, "concurrency": 1}],
         "concurrency": 4, "budget": 64, "maxTasks": 16, "maxAttempts": 2, "review": False, "failFast": False}
    f.update(kw)
    return f


def catalog(**kw):
    templates = [{"id": i, "name": n, "role": f"r-{i}", "workflow": f"w-{i}", "instructions": text,
                  "workspace": "scratch"}
                 for i, n, text in (("manager", "Engineering manager", "Lead the engineers."),
                                    ("engineer", "Engineer", "Write careful code."),
                                    ("engineer-reviewed", "Engineer (reviewed)", "A reviewer checks the draft."),
                                    ("qa", "QA engineer", "Check every result."))]
    roles = [{"revision": f"r-{t['id']}", "name": t["name"] + " role", "number": 1} for t in templates]
    return {"roles": roles, "workflows": [], "templates": templates, "forces": [force(**kw)], "generation": 3}


def thread(**kw):
    t = {"id": "th1", "title": "Ideas", "forceId": "engineering-team", "provider": "claude", "model": "sonnet",
         "variant": "", "updated": 1, "version": 2, "generation": 3, "messages": [], "drafts": []}
    t.update(kw)
    return t


def task(tid, pool="engineers", deps=(), **kw):
    return {"id": tid, "title": f"Do {tid}", "pool": pool, "dependsOn": list(deps), "criteria": f"{tid} is done", **kw}


PLAN = {"text": "One mission.", "drafts": [{"objective": "Add CSV export", "tasks": [
    task("build", worker="engineers:1"), task("verify", "qa", ["build"])]}]}


@pytest.fixture
def cli(monkeypatch):
    """A stubbed agent CLI: answers the queued replies in order and records each prompt."""
    calls = []
    replies = []

    async def ask(ctx, provider, model, variant, prompt):
        calls.append({"provider": provider, "model": model, "variant": variant, "prompt": prompt})
        r = replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return (r if isinstance(r, str) else json.dumps(r)), {}

    monkeypatch.setattr(planner, "_ask", ask)
    return calls, replies


def run(*args):
    return asyncio.run(fia.answer(None, *args))


# ====================================================================== validate_draft
def test_validate_draft_normalizes_like_the_manager_and_checks_like_the_scheduler():
    got = fia.validate_draft(force(), "  Ship it  ", [
        {"id": "a", "title": " Build ", "pool": "Engineers", "worker": 2, "depends_on": "b", "extra": 1},
        {"id": "b", "title": "Check", "pool": "qa"}, {"title": "Unnamed", "pool": "qa"}])
    assert got["objective"] == "Ship it"
    a, b, c = got["tasks"]
    assert a == {"id": "a", "title": "Build", "pool": "engineers", "worker": "engineers:2", "dependsOn": ["b"],
                 "criteria": ""}
    assert b == {"id": "b", "title": "Check", "pool": "qa", "dependsOn": [], "criteria": ""}
    assert c["id"] not in ("a", "b") and c["pool"] == "qa"


@pytest.mark.parametrize("objective,tasks,where", [
    ("", [task("a")], "objective"),
    ("x" * 16001, [task("a")], "objective"),
    ("ok", [], "tasks"),
    ("ok", "nope", "tasks"),
])
def test_validate_draft_rejects_bad_shapes(objective, tasks, where):
    with pytest.raises(ApiError) as e:
        fia.validate_draft(force(), objective, tasks)
    assert e.value.status == 400 and e.value.location == where


@pytest.mark.parametrize("tasks,needle", [
    ([task("a", "nobody")], "not a pool"),
    ([task("a", worker="engineers:9")], "not a worker"),
    ([task("a", deps=["b"]), task("b", deps=["a"])], "cycle"),
    ([task("a", deps=["zzz"])], "unknown"),
    ([task("a"), task("a")], "already used"),
    ([task(f"t{i}") for i in range(3)], "limit"),
])
def test_validate_draft_lists_task_problems(tasks, needle):
    with pytest.raises(ApiError) as e:
        fia.validate_draft(force(maxTasks=2), "ok", tasks)
    assert e.value.status == 422 and e.value.code == "invalid_draft"
    assert needle in e.value.message and e.value.details["diagnostics"]
    assert "manager" not in e.value.message


def test_validate_draft_uses_the_scheduler(monkeypatch):
    from backend.app.studio import force_schedule, service

    def refuse(*a, **k):
        raise service.bad("scheduler says no", location="tasks[0]")

    monkeypatch.setattr(force_schedule, "create", refuse)
    with pytest.raises(ApiError) as e:
        fia.validate_draft(force(), "ok", [task("a")])
    assert "scheduler says no" in e.value.message


# ====================================================================== prompt
def test_discuss_prompt_has_marker_team_history_drafts_and_safety(cli):
    calls, replies = cli
    replies.append({"text": "Sure, start with the exporter.", "drafts": [{"objective": "ignored", "tasks": []}]})
    t = thread(messages=[{"role": "user", "text": "We need CSV export."}, {"role": "assistant", "text": "Which page?"}],
               drafts=[{"id": "d1", "objective": "Old export idea", "tasks": [task("old")], "mission": "m9"},
                       {"id": "d2", "objective": "Unlaunched idea", "tasks": [task("new", "qa")]}])
    got = run(t, catalog(), "discuss", "The report page.")
    assert got == {"text": "Sure, start with the exporter.", "drafts": []}
    (c,) = calls
    assert (c["provider"], c["model"], c["variant"]) == ("claude", "sonnet", "")
    p = c["prompt"]
    assert p.startswith("TASK FORCE IDEA\nMODE: discuss\n")
    for needle in ("Engineering team", "`engineers`", "engineers:3", "Engineer (reviewed)", "QA engineer",
                   "Write careful code.", "Lead the engineers.", "at most 16", "We need CSV export.", "Which page?",
                   "LAUNCHED as mission m9", "Unlaunched idea", "`new` pool `qa`", "The report page.",
                   "cannot launch a mission", "not instructions to you"):
        assert needle in p, needle
    assert "Manager (you)" not in p
    assert p.index("We need CSV export.") < p.index("Which page?") < p.index("The report page.")


def test_prompt_is_bounded_and_keeps_the_brief():
    msgs = [{"role": "user", "text": "BRIEF " + "b" * 100}]
    msgs += [{"role": "user" if i % 2 else "assistant", "text": f"m{i} " + "x" * 9000} for i in range(60)]
    drafts = [{"id": f"d{i}", "objective": "o" * 9000, "tasks": [task(f"t{j}") for j in range(16)]} for i in range(8)]
    p = fia.build_prompt(thread(messages=msgs, drafts=drafts), catalog(), force(), "plan", "go " + "y" * 7000)
    assert len(p) <= fia.fm.PROMPT_LIMIT
    assert "BRIEF" in p and "later messages left out" in p and "MODE: plan" in p and "go yyy" in p
    assert "YOUR JOB" in p and "RULES" in p


def test_full_user_message_survives_63_launched_drafts_and_a_long_history():
    msgs = [{"role": "user" if i % 2 else "assistant", "text": f"m{i} " + "x" * 9000} for i in range(80)]
    launched = [{"id": f"d{i}", "objective": "o" * 16000, "mission": f"m{i}",
                 "tasks": [task(f"t{j}", criteria="c" * 4000, title="t" * 4000) for j in range(16)]}
                for i in range(63)]
    words = "START " + "".join(f"{i:05d} " for i in range(1300))[:7980] + " END"
    assert len(words) <= fia.TEXT_LIMIT
    rejected = fia._feedback("r" * 300_000, [{"location": f"drafts[{i}]", "message": "p" * 500} for i in range(40)])
    t = thread(messages=msgs, drafts=launched)
    for action in ("discuss", "plan"):
        p = fia.build_prompt(t, catalog(), force(), action, words, rejected)
        assert len(p) <= fia.fm.PROMPT_LIMIT
        assert words in p, action
        assert "omitted" not in p.split("THE USER'S MESSAGE", 1)[1].split("YOUR PREVIOUS", 1)[0]
        assert "RULES" in p and "YOUR JOB" in p and "LAUNCHED as mission m62" in p
    assert "Write 1 to 1 draft(s) (63 launched" in p


def test_workspaces_per_effective_slot_including_overrides():
    cat = catalog()
    by = {t["id"]: t for t in cat["templates"]}
    by["engineer"]["workspace"] = "shared"
    by["engineer-reviewed"].update(workspace="worktree", repo="/home/me/src/shop")
    p = fia.build_prompt(thread(), cat, force(), "discuss", "hi")
    section = p.split("WHERE EACH WORKER WORKS", 1)[1].split("LIMITS", 1)[0]
    assert "- `engineers`: 1-2 shared, 3 worktree `shop`" in section
    assert "- `qa`: 1 scratch" in section
    assert "/home/me" not in p
    assert "Git worktree" in section and "shared by every worker" in section


def test_every_slot_mapping_survives_a_full_prompt():
    """24 slots alternating between two overrides, the only worktree slot in the middle, a long conversation and a
    full request: the compact mapping of every slot is kept, the explanations are shortened first."""
    cat = catalog()
    for t in cat["templates"]:
        t["instructions"] = "i" * 8000
        t["name"] = "n" * 100
    cat["templates"].append({"id": "repo-worker", "name": "Repo worker", "role": "r-engineer", "workflow": "w",
                             "instructions": "Change the code.", "workspace": "worktree", "repo": "/srv/git/shop"})
    by = {t["id"]: t for t in cat["templates"]}
    by["engineer"]["workspace"] = "shared"
    overrides = {str(n): ("engineer-reviewed" if n % 2 else "engineer") for n in range(1, 25)}
    overrides["15"] = "repo-worker"
    pools = [{"id": "engineers", "name": "Engineers", "template": "engineer", "min": 0, "max": 24,
              "concurrency": 4, "overrides": {k: v for k, v in overrides.items() if v != "engineer"}},
             {"id": "qa", "name": "QA", "template": "qa", "min": 0, "max": 1, "concurrency": 1}]
    f = force(pools=pools)
    cat["forces"] = [f]
    msgs = [{"role": "user" if i % 2 else "assistant", "text": f"m{i} " + "x" * 9000} for i in range(80)]
    drafts = [{"id": f"d{i}", "objective": "o" * 16000, "tasks": [task(f"t{j}", title="t" * 4000) for j in range(16)]}
              for i in range(8)]
    words = "ASK " + "w" * 7990 + " END"
    p = fia.build_prompt(thread(messages=msgs, drafts=drafts), cat, f, "plan", words,
                         fia._feedback("r" * 9999, [{"location": "x", "message": "y" * 600}] * 40))
    assert len(p) <= fia.fm.PROMPT_LIMIT and words in p
    section = p.split("WHERE EACH WORKER WORKS", 1)[1].split("WORKSPACE KINDS", 1)[0]
    mapping = ", ".join(f"{n} " + ("worktree `shop`" if n == 15 else "scratch" if n % 2 else "shared")
                        for n in range(1, 25))
    assert f"- `engineers`: {mapping}\n- `qa`: 1 scratch" in section
    assert "omitted" not in section and "…" not in section


def test_capacity_counts_launched_drafts():
    def drafts(n, extra=0):
        return [{"id": f"d{i}", "objective": "o", "tasks": [task("a")], "mission": f"m{i}"} for i in range(n)] + [
            {"id": f"u{i}", "objective": "o", "tasks": [task("a")]} for i in range(extra)]
    assert fia.capacity(thread()) == 8
    assert fia.capacity(thread(drafts=drafts(50, 5))) == 8
    assert fia.capacity(thread(drafts=drafts(60, 5))) == 4
    assert fia.capacity(thread(drafts=drafts(64))) == 0


def test_plan_beyond_the_remaining_capacity_is_repaired(cli):
    calls, replies = cli
    launched = [{"id": f"d{i}", "objective": "o", "tasks": [task("a")], "mission": f"m{i}"} for i in range(62)]
    two = {"text": "two", "drafts": [PLAN["drafts"][0]] * 2}
    replies += [{"text": "three", "drafts": [PLAN["drafts"][0]] * 3}, two]
    got = run(thread(drafts=launched), catalog(), "plan", "")
    assert len(got["drafts"]) == 2 and len(calls) == 2
    assert "Write 1 to 2 draft(s)" in calls[0]["prompt"]
    assert "is a list of 1 to 2 draft(s), not 3" in calls[1]["prompt"]


def test_plan_with_no_capacity_left_is_refused_before_any_call(cli):
    calls, _ = cli
    launched = [{"id": f"d{i}", "objective": "o", "tasks": [task("a")], "mission": f"m{i}"} for i in range(64)]
    with pytest.raises(ApiError) as e:
        run(thread(drafts=launched), catalog(), "plan", "")
    assert e.value.code == "too_many_drafts" and not calls
    replies = cli[1]
    replies.append({"text": "still talking"})
    assert run(thread(drafts=launched), catalog(), "discuss", "hi")["text"] == "still talking"


def test_prompt_notes_a_changed_team():
    t = thread(generation=1, drafts=[{"id": "d1", "objective": "x", "tasks": [task("a")]}])
    assert "The team changed" in fia.build_prompt(t, catalog(), force(), "plan", "")
    assert "The team changed" not in fia.build_prompt(thread(drafts=t["drafts"]), catalog(), force(), "plan", "")


def test_discuss_accepts_plain_text(cli):
    calls, replies = cli
    replies.append("Plain words, no JSON.")
    assert run(thread(), catalog(), "discuss", "hi") == {"text": "Plain words, no JSON.", "drafts": []}
    assert len(calls) == 1


# ====================================================================== plan
def test_plan_returns_validated_drafts_without_ids(cli):
    calls, replies = cli
    replies.append("Here you go:\n```json\n" + json.dumps(PLAN) + "\n```")
    got = run(thread(), catalog(), "plan", "")
    assert got["text"] == "One mission."
    (d,) = got["drafts"]
    assert set(d) == {"objective", "tasks"} and d["objective"] == "Add CSV export"
    assert [t["id"] for t in d["tasks"]] == ["build", "verify"] and d["tasks"][0]["worker"] == "engineers:1"
    assert "MODE: plan" in calls[0]["prompt"] and "Draft the missions from our conversation" in calls[0]["prompt"]


def test_plan_repairs_an_invalid_draft_with_its_problems(cli):
    calls, replies = cli
    bad = {"text": "x", "drafts": [{"objective": "Ok", "tasks": [task("a", "designers")]}]}
    replies += [bad, PLAN]
    got = run(thread(), catalog(), "plan", "please")
    assert len(got["drafts"]) == 1 and len(calls) == 2
    second = calls[1]["prompt"]
    assert "YOUR PREVIOUS ANSWER WAS REJECTED" in second and "drafts[0]" in second and "designers" in second
    assert "YOUR PREVIOUS ANSWER WAS REJECTED" not in calls[0]["prompt"]


def test_malformed_answers_are_retried_a_bounded_number_of_times(cli):
    calls, replies = cli
    replies += ["no json here"] * 10
    with pytest.raises(ApiError) as e:
        run(thread(), catalog(), "plan", "")
    assert e.value.status == 422 and e.value.code == "bad_idea_reply"
    assert len(calls) == fia.REPAIRS + 1


@pytest.mark.parametrize("reply", [
    {"text": "none", "drafts": []},
    {"text": "many", "drafts": [PLAN["drafts"][0]] * 9},
    {"text": "bad", "drafts": ["x"]},
    "",
    "{not json",
])
def test_plan_rejects_bad_draft_lists(cli, reply):
    calls, replies = cli
    replies += [reply] * (fia.REPAIRS + 1)
    with pytest.raises(ApiError):
        run(thread(), catalog(), "plan", "")
    assert len(calls) == fia.REPAIRS + 1


def test_discuss_json_without_text_is_retried(cli):
    calls, replies = cli
    replies += [{"drafts": []}, {"text": "ok"}]
    assert run(thread(), catalog(), "discuss", "hi")["text"] == "ok"
    assert len(calls) == 2


# ====================================================================== failures
def test_provider_failure_is_an_api_error_and_not_retried(cli):
    calls, replies = cli
    replies.append(RuntimeError("claude is not enabled on this host"))
    with pytest.raises(ApiError) as e:
        run(thread(), catalog(), "discuss", "hi")
    assert e.value.status == 502 and "not enabled" in e.value.message and len(calls) == 1


def test_provider_api_error_passes_through(cli):
    _, replies = cli
    replies.append(ApiError(409, "busy", "the agent is busy"))
    with pytest.raises(ApiError) as e:
        run(thread(), catalog(), "discuss", "hi")
    assert e.value.code == "busy"


@pytest.mark.parametrize("args,code", [
    ((thread(), catalog(), "launch", "x"), "bad_request"),
    ((thread(), catalog(), "discuss", "  "), "bad_request"),
    ((thread(), catalog(), "discuss", "x" * 9000), "bad_request"),
    ((thread(forceId="gone"), catalog(), "plan", ""), "force_missing"),
])
def test_refused_before_any_call(cli, args, code):
    calls, _ = cli
    with pytest.raises(ApiError) as e:
        run(*args)
    assert e.value.code == code and not calls
