"""The workspace settings over HTTP (docs/phases/phase-2.md D42 (1); phase 5's reminder_emails,
D123): all three start off; a patch
writes only what changes and appends one workspace.settings_changed event naming it; a patch
that changes nothing writes no event; each workspace sees and changes only its own row. Both
also say whether reminder emails can be sent (`reminder_emails_available`, false here: the
test settings carry no Transactional Email key)."""

import pytest
from api_support import auth_for, client_for, make_settings, ok

pytestmark = pytest.mark.db

OFF = {
    "ai_private_accounts": False,
    "ai_private_accounts_consented_by": [],
    "ai_private_accounts_active": False,
    "ai_tenant_documents": False,
    "auto_accept_llm": False,
    "reminder_emails": False,
    "reminder_emails_available": False,
    "advice_mode": "own_use",  # phase 9 D251: not a switch, the default mode
    "ai_provider": "anthropic",  # phase 10 D666 (migration 0075): Claude until changed
}


def _settings_events(client) -> list[dict]:
    return [
        event
        for event in ok(client.get("/api/events?entity_type=workspace"))
        if event["type"] == "workspace.settings_changed"
    ]


def test_all_three_switches_start_off(client_a):
    assert ok(client_a.get("/api/workspace/settings")) == OFF


def test_a_change_writes_one_event_naming_only_what_changed(client_a, auth_a):
    on = ok(client_a.patch("/api/workspace/settings", json={"ai_tenant_documents": True}))
    assert on == {**OFF, "ai_tenant_documents": True}
    assert ok(client_a.get("/api/workspace/settings")) == on

    [event] = _settings_events(client_a)
    assert event["entity_type"] == "workspace"
    assert event["entity_id"] == str(auth_a.workspace_id)
    assert event["payload"] == {"changes": {"ai_tenant_documents": True}, "consented_by": None}
    assert event["actor_type"] == "user"

    # Sending both, one of them unchanged: the event names only the one that changed.
    both = ok(
        client_a.patch(
            "/api/workspace/settings",
            json={"ai_tenant_documents": True, "auto_accept_llm": True},
        )
    )
    assert both == {**OFF, "ai_tenant_documents": True, "auto_accept_llm": True}
    assert [e["payload"] for e in _settings_events(client_a)] == [
        {"changes": {"ai_tenant_documents": True}, "consented_by": None},
        {"changes": {"auto_accept_llm": True}, "consented_by": None},
    ]


def test_reminder_emails_changes_through_settings_changed(client_a, auth_a):
    """Phase 5 (D123): the digest switch rides workspace.settings_changed like the other two."""
    on = ok(client_a.patch("/api/workspace/settings", json={"reminder_emails": True}))
    assert on == {**OFF, "reminder_emails": True}
    assert ok(client_a.get("/api/workspace/settings")) == on

    [event] = _settings_events(client_a)
    assert event["entity_type"] == "workspace"
    assert event["entity_id"] == str(auth_a.workspace_id)
    assert event["payload"] == {"changes": {"reminder_emails": True}, "consented_by": None}

    assert ok(client_a.patch("/api/workspace/settings", json={"reminder_emails": False})) == OFF
    assert [e["payload"] for e in _settings_events(client_a)] == [
        {"changes": {"reminder_emails": True}, "consented_by": None},
        {"changes": {"reminder_emails": False}, "consented_by": None},
    ]


def test_a_patch_that_changes_nothing_writes_no_event(client_a):
    assert ok(client_a.patch("/api/workspace/settings", json={})) == OFF
    assert ok(client_a.patch("/api/workspace/settings", json={"auto_accept_llm": False})) == OFF
    assert _settings_events(client_a) == []


def test_unknown_and_null_settings_are_refused(client_a):
    for body in ({"something_else": True}, {"auto_accept_llm": None}, {"reminder_emails": None}):
        response = client_a.patch("/api/workspace/settings", json=body)
        assert response.status_code == 422, body
        assert response.json()["error"] == "validation"
    assert _settings_events(client_a) == []


def test_each_workspace_changes_only_its_own_settings(client_a, client_b):
    ok(client_a.patch("/api/workspace/settings", json={"auto_accept_llm": True}))
    assert ok(client_b.get("/api/workspace/settings")) == OFF
    assert _settings_events(client_b) == []


def test_reminder_emails_available_follows_the_mail_settings(client_a, api_app, tmp_path):
    """Phase 5 (D123): true once the TEM key, project and sender are set; the switch itself is
    the workspace's and unchanged by it."""
    api_app.state.settings = make_settings(
        tmp_path,
        tem_secret_key="tem-secret-0123456789abcdef",
        tem_project_id="11111111-2222-3333-4444-555555555555",
        mail_from="hausbuch@mail.example.org",
    )
    assert ok(client_a.get("/api/workspace/settings")) == {**OFF, "reminder_emails_available": True}
    on = ok(client_a.patch("/api/workspace/settings", json={"reminder_emails": True}))
    assert on == {**OFF, "reminder_emails": True, "reminder_emails_available": True}
    # The flag is never a setting a patch can send.
    response = client_a.patch("/api/workspace/settings", json={"reminder_emails_available": False})
    assert response.status_code == 422


def _consents(client) -> list[dict]:
    return [
        event
        for event in ok(client.get("/api/events?entity_type=workspace"))
        if event["type"] == "workspace.ai_consent_recorded"
    ]


def test_the_switching_members_consent_is_enough(client_a, auth_a, api_app, sessions):
    """Phase 6 D168 as amended 12 Nov 2026: switching ai_private_accounts on records the
    switching member's consent, and the switch takes effect with it. Another member may add
    their own consent; switching it off and on again records the consent afresh."""
    sessions["token-a-second"] = second = auth_for(auth_a.workspace_id)
    other = client_for(api_app, "token-a-second")

    refused = client_a.post("/api/workspace/settings/ai-consent")
    assert refused.status_code == 422
    assert refused.json()["code"] == "settings.consent_switch_off"

    on = ok(client_a.patch("/api/workspace/settings", json={"ai_private_accounts": True}))
    assert on["ai_private_accounts"] is True
    assert on["ai_private_accounts_consented_by"] == [str(auth_a.user_id)]
    assert on["ai_private_accounts_active"] is True
    [event] = _settings_events(client_a)
    assert event["payload"] == {
        "changes": {"ai_private_accounts": True},
        "consented_by": str(auth_a.user_id),
    }

    again = client_a.post("/api/workspace/settings/ai-consent")
    assert again.status_code == 422
    assert again.json()["code"] == "settings.consent_already_recorded"

    both = ok(other.post("/api/workspace/settings/ai-consent"))
    assert both["ai_private_accounts_consented_by"] == [str(auth_a.user_id), str(second.user_id)]
    assert both["ai_private_accounts_active"] is True
    [consent] = _consents(client_a)
    assert consent["payload"] == {
        "setting": "ai_private_accounts",
        "consented_by": str(second.user_id),
    }

    off = ok(client_a.patch("/api/workspace/settings", json={"ai_private_accounts": False}))
    assert off == OFF
    on_again = ok(other.patch("/api/workspace/settings", json={"ai_private_accounts": True}))
    assert on_again["ai_private_accounts_consented_by"] == [str(second.user_id)]
    assert on_again["ai_private_accounts_active"] is True
    other.close()


def test_a_consent_counts_only_in_its_own_workspace(client_a, client_b):
    ok(client_a.patch("/api/workspace/settings", json={"ai_private_accounts": True}))
    assert ok(client_b.get("/api/workspace/settings")) == OFF
    refused = client_b.post("/api/workspace/settings/ai-consent")
    assert refused.json()["code"] == "settings.consent_switch_off"


def _advice_events(client) -> list[dict]:
    return [
        event
        for event in ok(client.get("/api/events?entity_type=workspace"))
        if event["type"] == "workspace.advice_mode_changed"
    ]


def test_advice_mode_changes_through_its_own_event(client_a, client_b, auth_a):
    """Phase 9 D251: advice_mode is set by the same PATCH and writes workspace.advice_mode_changed
    (from, to), never a settings_changed event; an unchanged mode writes nothing."""
    generic = ok(client_a.patch("/api/workspace/settings", json={"advice_mode": "generic"}))
    assert generic == {**OFF, "advice_mode": "generic"}
    assert ok(client_a.get("/api/workspace/settings")) == generic
    [event] = _advice_events(client_a)
    assert event["entity_type"] == "workspace"
    assert event["entity_id"] == str(auth_a.workspace_id)
    assert event["payload"] == {"from_mode": "own_use", "to_mode": "generic"}
    assert _settings_events(client_a) == []

    # Unchanged: no event. Together with a switch: one event each.
    ok(client_a.patch("/api/workspace/settings", json={"advice_mode": "generic"}))
    both = ok(
        client_a.patch(
            "/api/workspace/settings", json={"advice_mode": "own_use", "auto_accept_llm": True}
        )
    )
    assert both == {**OFF, "auto_accept_llm": True}
    assert [e["payload"] for e in _advice_events(client_a)] == [
        {"from_mode": "own_use", "to_mode": "generic"},
        {"from_mode": "generic", "to_mode": "own_use"},
    ]
    assert [e["payload"] for e in _settings_events(client_a)] == [
        {"changes": {"auto_accept_llm": True}, "consented_by": None},
    ]
    assert ok(client_b.get("/api/workspace/settings")) == OFF

    for body in ({"advice_mode": "advice"}, {"advice_mode": None}):
        response = client_a.patch("/api/workspace/settings", json=body)
        assert response.status_code == 422, body


def _provider_events(client) -> list[dict]:
    return [
        event
        for event in ok(client.get("/api/events?entity_type=workspace"))
        if event["type"] == "workspace.ai_provider_changed"
    ]


def test_the_ai_provider_changes_through_its_own_event_and_clears_the_bar(
    client_a, client_b, auth_a, app_engine
):
    """Phase 10 §7.59 1 (D666): the provider is set by the same PATCH, writes
    workspace.ai_provider_changed (from, to), never a settings_changed event, and clears the
    AI health's failure streak, so „KI ist aus“ about the old provider goes at once; an
    unchanged provider writes nothing and leaves the streak; the jobs read it per workspace."""
    from hausbuch.ai.client import ModelCallError
    from hausbuch.ai.per_workspace import workspace_provider
    from hausbuch.db.session import workspace_transaction
    from hausbuch.services import ai_health

    ws = auth_a.workspace_id
    with workspace_transaction(app_engine, ws) as conn:
        assert workspace_provider(conn) == "anthropic"
        ai_health.record_outcome(conn, ws, failure=ModelCallError(retryable=False, status=401))
    assert ok(client_a.get("/api/ai/health"))["reason"] == "auth"

    gemini = ok(client_a.patch("/api/workspace/settings", json={"ai_provider": "gemini_vertex"}))
    assert gemini == {**OFF, "ai_provider": "gemini_vertex"}
    assert ok(client_a.get("/api/workspace/settings")) == gemini
    assert ok(client_a.get("/api/ai/health")) == {"off": False, "reason": None, "since": None}
    [event] = _provider_events(client_a)
    assert event["entity_id"] == str(ws)
    assert event["payload"] == {"from_provider": "anthropic", "to_provider": "gemini_vertex"}
    assert _settings_events(client_a) == []
    with workspace_transaction(app_engine, ws) as conn:
        assert workspace_provider(conn) == "gemini_vertex"
        ai_health.record_outcome(conn, ws, failure=ModelCallError(retryable=False, status=401))

    # Unchanged: no event, and the streak stays.
    ok(client_a.patch("/api/workspace/settings", json={"ai_provider": "gemini_vertex"}))
    assert len(_provider_events(client_a)) == 1
    assert ok(client_a.get("/api/ai/health"))["off"] is True
    assert ok(client_b.get("/api/workspace/settings")) == OFF

    for body in ({"ai_provider": "openai"}, {"ai_provider": None}):
        response = client_a.patch("/api/workspace/settings", json=body)
        assert response.status_code == 422, body
