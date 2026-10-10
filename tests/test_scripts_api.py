from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login, seed_ticket, use_recording_adapter


class FakeEmbeddingProvider:
    provider = "fake"
    model = "tiny"

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [[float("санкц" in text.casefold()), 1.0] for text in texts]


def _cm_login(client, username="cm1"):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": username, "password": "cm-password-1", "display_name": "CM"})
    client.post("/api/auth/logout")
    login(client, username, "cm-password-1")


def test_superuser_creates_script_content_is_sanitized(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    res = client.post("/api/scripts", json={
        "title": "Приветствие",
        "content": '<b>Привет!</b><div>Открой <a href="https://mixer-cup.gg">сайт</a></div><script>bad()</script>',
    })
    assert res.status_code == 201
    body = res.json()
    # disallowed tags stripped, blocks → newlines, links kept
    assert body["content"] == '<b>Привет!</b>\nОткрой <a href="https://mixer-cup.gg">сайт</a>'
    assert body["preview"].startswith("Привет!")


def test_cm_can_list_but_not_edit(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    sid = client.post("/api/scripts", json={"title": "T", "content": "<b>x</b>"}).json()["id"]
    _cm_login(client)

    assert client.get("/api/scripts").status_code == 200
    assert len(client.get("/api/scripts").json()["scripts"]) == 1
    # write actions are superuser-only
    assert client.post("/api/scripts", json={"title": "N", "content": "y"}).status_code == 403
    assert client.patch(f"/api/scripts/{sid}", json={"title": "New"}).status_code == 403
    assert client.delete(f"/api/scripts/{sid}").status_code == 403


def test_send_script_with_image_sends_sequence(client):
    # a script whose image sits between two text blocks (￼ = U+FFFC marker)
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    sid = client.post("/api/scripts", json={
        "title": "Онбординг",
        "content": "<b>Шаг 1</b>\n￼\n<b>Шаг 2</b>",
        "image_media_id": "img1",
    }).json()["id"]
    client.app.state.media.save("img1", ".png", b"pngbytes")

    ticket = seed_ticket(client)
    use_recording_adapter(client)
    _cm_login(client)

    res = client.post(f"/api/tickets/{ticket.id}/reply-script", json={"script_id": sid})
    assert res.status_code == 200

    msgs = client.get(f"/api/tickets/{ticket.id}").json()["messages"]
    out = [m for m in msgs if m["direction"] == "out"]
    # text-before → photo → text-after
    assert len(out) == 3
    assert out[0]["text"] == "<b>Шаг 1</b>"
    assert out[1]["attachments"] and out[1]["attachments"][0]["type"] == "photo"
    assert out[2]["text"] == "<b>Шаг 2</b>"


def test_script_marker_matches_single_image_state(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)

    no_image = client.post("/api/scripts", json={"title": "T1", "content": "до￼после"}).json()
    assert no_image["content"] == "допосле"

    with_image = client.post("/api/scripts", json={
        "title": "T2", "content": "до￼середина￼после", "image_media_id": "img1",
    }).json()
    assert with_image["content"] == "до￼серединапосле"

    cleared = client.patch(f"/api/scripts/{with_image['id']}", json={"image_media_id": None}).json()
    assert cleared["content"] == "досерединапосле"


def test_send_script_with_extra_markers_does_not_leak_marker(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    sid = client.app.state.scripts.create("Bad legacy script", "A￼B￼C", "img1")["id"]
    client.app.state.media.save("img1", ".png", b"pngbytes")
    ticket = seed_ticket(client)
    adapter = use_recording_adapter(client)
    _cm_login(client)

    res = client.post(f"/api/tickets/{ticket.id}/reply-script", json={"script_id": sid})
    assert res.status_code == 200
    assert adapter.sent == [({"chat_id": 555}, "A"), ({"chat_id": 555}, "[media:img1.png]"), ({"chat_id": 555}, "BC")]


def test_send_script_without_image_is_single_message(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    sid = client.post("/api/scripts", json={"title": "T", "content": "<b>просто текст</b>"}).json()["id"]
    ticket = seed_ticket(client)
    use_recording_adapter(client)
    _cm_login(client)

    client.post(f"/api/tickets/{ticket.id}/reply-script", json={"script_id": sid})
    out = [m for m in client.get(f"/api/tickets/{ticket.id}").json()["messages"] if m["direction"] == "out"]
    assert len(out) == 1 and out[0]["text"] == "<b>просто текст</b>"


def test_superuser_updates_and_deletes(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    sid = client.post("/api/scripts", json={"title": "T", "content": "<b>x</b>"}).json()["id"]

    upd = client.patch(f"/api/scripts/{sid}", json={"content": "<i>обновлено</i>"}).json()
    assert upd["content"] == "<i>обновлено</i>"

    assert client.delete(f"/api/scripts/{sid}").status_code == 204
    assert client.get("/api/scripts").json()["scripts"] == []


def test_library_separates_regulations_from_scripts(client):
    """The library holds both kinds; the toggle filters, and a regulation is
    internal — it must never reach a user."""
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    script = client.post("/api/scripts", json={"title": "Ответ", "content": "текст"}).json()
    regulation = client.post(
        "/api/scripts", json={"title": "Инструкция", "content": "как отвечать", "kind": "regulation"}
    ).json()

    assert script["kind"] == "script"  # default keeps existing behaviour
    assert regulation["kind"] == "regulation"

    assert [s["id"] for s in client.get("/api/scripts?kind=script").json()["scripts"]] == [script["id"]]
    assert [s["id"] for s in client.get("/api/scripts?kind=regulation").json()["scripts"]] == [regulation["id"]]
    assert len(client.get("/api/scripts").json()["scripts"]) == 2

    ticket = seed_ticket(client)
    use_recording_adapter(client)
    client.post("/api/cms", json={"username": "cm2", "password": "cm-password-1", "display_name": "CM"})
    client.cookies.clear()
    login(client, "cm2", "cm-password-1")

    res = client.post(f"/api/tickets/{ticket.id}/reply-script", json={"script_id": regulation["id"]})
    assert res.status_code == 400
    assert client.post(f"/api/tickets/{ticket.id}/reply-script", json={"script_id": script["id"]}).status_code == 200


def test_superuser_can_inspect_and_search_knowledge_index(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    created = client.post(
        "/api/scripts",
        json={
            "title": "Санкции",
            "content": "За повторную неявку решение принимает судья.",
            "kind": "regulation",
            "tournament": "super_mixer",
            "source": "discord",
            "topic": "gameplay",
            "safety": "human_only",
        },
    ).json()

    rebuilt = client.post("/api/scripts/knowledge/rebuild").json()
    assert rebuilt["chunks"] == 1

    overview = client.get("/api/scripts/knowledge?tournament=super_mixer").json()
    assert overview["mode"] == "fts"
    assert overview["chunks_total"] == 1
    assert overview["chunks_embedded"] == 0
    assert overview["chunks_missing_embeddings"] == 1
    assert overview["by_safety"]["human_only"] == 1
    assert client.post("/api/scripts/knowledge/embed").status_code == 503

    found = client.get(
        "/api/scripts/knowledge/search",
        params={"q": "повторную неявку", "tournament": "super_mixer", "source": "discord"},
    ).json()["results"]
    assert found[0]["source_id"] == created["id"]
    assert found[0]["safety"] == "human_only"

    graph = client.get(
        "/api/scripts/knowledge/graph",
        params={"tournament": "super_mixer", "source": "discord", "topic": "gameplay"},
    ).json()
    assert graph["mode"] == "metadata"
    assert graph["nodes"][0]["chunk_id"] == f"regulation:{created['id']}:0"
    assert graph["nodes"][0]["has_embedding"] is False
    assert 0 <= graph["nodes"][0]["x"] <= 1
    assert 0 <= graph["nodes"][0]["y"] <= 1

    _cm_login(client, "cm-rag")
    assert client.get("/api/scripts/knowledge").status_code == 403
    assert client.get("/api/scripts/knowledge/graph").status_code == 403


def test_superuser_can_embed_missing_knowledge_chunks(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post(
        "/api/scripts",
        json={
            "title": "Санкции",
            "content": "За повторную неявку решение принимает судья.",
            "kind": "regulation",
            "tournament": "super_mixer",
            "source": "discord",
            "topic": "gameplay",
            "safety": "human_only",
        },
    )
    client.post("/api/scripts/knowledge/rebuild").json()

    client.app.state.knowledge_embedding_provider = FakeEmbeddingProvider()
    result = client.post("/api/scripts/knowledge/embed").json()
    assert result["embedded"] == 1

    overview = client.get("/api/scripts/knowledge?tournament=super_mixer").json()
    assert overview["mode"] == "hybrid"
    assert overview["chunks_embedded"] == 1
    assert overview["chunks_missing_embeddings"] == 0

    graph = client.get("/api/scripts/knowledge/graph?tournament=super_mixer").json()
    assert graph["mode"] == "vector"
    assert graph["nodes"][0]["has_embedding"] is True


def test_superuser_can_run_rag_eval(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post(
        "/api/scripts",
        json={
            "title": "Финал",
            "content": "Финал Super Mixer проходит после регулярной части.",
            "kind": "regulation",
            "tournament": "super_mixer",
            "topic": "gameplay",
            "safety": "auto",
        },
    )
    client.app.state.rag_eval.upsert_case(
        question="когда финал super mixer",
        expected_title="Финал",
        expected_safety="auto",
        tournament="super_mixer",
        topic="gameplay",
    )

    before = client.get("/api/scripts/knowledge/eval").json()
    assert len(before["cases"]) == 1
    assert before["latest_run"] is None

    run = client.post("/api/scripts/knowledge/eval/run").json()["run"]
    assert run["total"] == 1
    assert run["passed"] == 1
    assert run["results"][0]["passed"] is True

    _cm_login(client, "cm-rag-eval")
    assert client.post("/api/scripts/knowledge/eval/run").status_code == 403
