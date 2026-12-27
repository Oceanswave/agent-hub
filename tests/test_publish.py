from types import SimpleNamespace

import pytest

from agenthub import publish
from agenthub.gateway import Store
from agenthub.storage import atomic


def test_review_permissions_and_rollback(publisher, examples):
    result = publisher.plan(examples)
    assert not publisher.target.exists()
    preview = publisher.review()
    assert "Checklist" in preview["files"]["service-health"]["references/checklist.md"]
    assert not preview["servers"]
    before = result["revision"]
    with pytest.raises(ValueError):
        publisher.publish(examples, "0" * 16)
    publisher.publish(examples, before)
    assert not publisher.target.stat().st_mode & 0o022
    assert publisher.target.stat().st_mode & 0o004
    store = Store(publisher.target)
    p = examples.parent / "skills/service-health/references/checklist.md"
    p.write_text("New text")
    change = publisher.plan(examples)
    assert change["changes"]["changed"] == [
        "file:service-health/references/checklist.md",
        "skill:service-health",
    ]
    p.write_text("Moved again")
    with pytest.raises(ValueError, match="Source files changed"):
        publisher.publish(examples, change["revision"])
    assert publisher.current()["revision"] == before
    after = publisher.plan(examples)["revision"]
    publisher.publish(examples, after)
    assert store.get().revision == after
    assert len(publisher.history()) == 2
    assert not publisher.publish(examples, publisher.plan(examples)["revision"])[
        "changed"
    ]
    assert publisher.rollback(before)["revision"] == before
    assert store.get().revision == before
    with pytest.raises(ValueError):
        publisher.rollback("../somewhere")
    with pytest.raises(ValueError):
        publisher.rollback("a" * 16)
    assert not any(
        "state" in f.name or "review" in f.name for f in publisher.directory.iterdir()
    )


def test_stale_plan_and_damaged_release(published, examples):
    live = Store(published.target)
    old = published.target.read_bytes()
    first = published.plan(examples)
    spec = examples.read_text()
    examples.write_text(spec.replace("operations", "reports"))
    with pytest.raises(ValueError, match="Registry changed"):
        published.publish(examples, first["revision"])
    second = published.plan(examples)
    published.publish(examples, second["revision"])
    assert live.get().revision == second["revision"]
    published.plan(examples)
    published.rollback(first["revision"])
    with pytest.raises(ValueError, match="Destination changed"):
        published.publish(examples, second["revision"])
    atomic(published.target, b"{")
    assert live.get().revision == second["revision"] and live.invalid
    atomic(published.target, old)
    assert live.get().revision == first["revision"] and not live.invalid


@pytest.mark.parametrize(
    "text",
    [
        "Bearer " + "a" * 24,
        "password=" + "a" * 18,
        "api_key: " + "b" * 14,
        "person@example.invalid",
        "/home/example/work",
        "192.168.2.9",
    ],
)
def test_private_data_blocks_release(publisher, examples, text):
    path = examples.parent / "skills/service-health/references/checklist.md"
    path.write_text(text)
    with pytest.raises(ValueError):
        publisher.plan(examples)
    assert not publisher.target.exists()


def test_selection_cannot_follow_links_or_collect_extras(publisher, examples, tmp_path):
    root = examples.parent / "skills/release-notes"
    (root / "unlisted.md").write_text("Unpublished private notes")
    (root / "credentials.json").write_text("{}")
    (root / "hint.md").symlink_to(tmp_path / "arbitrary.md")
    (tmp_path / "arbitrary.md").write_text("Surprise")
    publisher.plan(examples)
    assert list(publisher.review()["files"]["release-notes"]) == ["SKILL.md"]
    spec = examples.read_text()
    for f in ("../arbitrary.md", "hint.md", "credentials.json", ".env"):
        examples.write_text(spec.replace('group = "writing"', f'files = ["{f}"]'))
        with pytest.raises((ValueError, OSError)):
            publisher.plan(examples)


@pytest.mark.parametrize(
    "url",
    [
        "http://example.org",
        "https://user:example@example.org",
        "https://example.org/mcp?key=user",
        "https://example.org/#fine",
        "https://example.org:8080/mcp",
        "file:///example",
    ],
)
def test_provider_address(url):
    with pytest.raises(ValueError):
        publish.address("docs", url)


def test_pinned_upstream(publisher, examples, monkeypatch):
    class Provider:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def list_tools(self):
            return [
                SimpleNamespace(
                    name="query",
                    description="Query user guide",
                    input_schema={
                        "type": "object",
                        "properties": {"query": {"type": "string"}},
                    },
                    annotations=SimpleNamespace(
                        read_only_hint=True, destructive_hint=False
                    ),
                ),
                SimpleNamespace(
                    name="other",
                    description="External action",
                    input_schema={},
                    annotations=None,
                ),
            ]

    calls = []

    def stub(url, cred):
        calls.append((url, cred))
        return Provider()

    monkeypatch.setattr(publish, "upstream", stub)
    with examples.open("a") as f:
        f.write('\n[servers.docs]\nurl="https://example.org/mcp"\ntools=["query"]\n')
    with pytest.raises(ValueError, match="Selection changed"):
        publisher.plan(examples)
    assert calls == []
    p = publisher.plan(examples, True)
    assert calls == [("https://example.org/mcp", None)]
    publisher.publish(examples, p["revision"])
    assert len(calls) == 1
    assert list(publisher.current()["servers"]["docs"]["tools"]) == ["query"]
    assert publisher.plan(examples)["revision"] == p["revision"]
    examples.write_text(
        examples.read_text().replace('tools=["query"]', 'tools=["other"]')
    )
    with pytest.raises(ValueError):
        publisher.plan(examples, True)


def test_separate_scoped_profile(tmp_path, examples):
    profile = tmp_path / "profiles" / "staff"
    key = tmp_path / "access.txt"
    publish.create_profile(profile, key, "discover")
    assert key.stat().st_mode & 0o077 == 0
    assert key.read_text().strip() not in (profile / "profile.json").read_text()
    operator = publish.Publisher(tmp_path / "state", profile, private=True)
    rev = operator.plan(examples)["revision"]
    operator.publish(examples, rev)
    assert operator.target.stat().st_mode & 0o077 == 0
    wrong = publish.Publisher(tmp_path / "state", profile, private=False)
    with pytest.raises(ValueError):
        wrong.publish(examples, rev)
    with pytest.raises(ValueError):
        publish.create_profile(profile, key, "discover")
    with pytest.raises(ValueError):
        publish.create_profile(tmp_path / "shared", key, "discover")


def test_reject_unknown_annotation_and_external_schema_refs():
    from agenthub.controls import validator

    with pytest.raises(ValueError):
        validator(
            {
                "type": "object",
                "properties": {"x": {"$ref": "https://example.org/s.json"}},
            }
        )
