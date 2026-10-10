"""Код обращения — его имя, и оно обязано быть одно на всю смену.

Нумерация раньше шла внутри турнира, и в одну смену рождались два разных
обращения с кодом D2108-03. В отчёте по смене они вставали двумя строками, и
менеджер видел одно обращение, наказанное дважды.
"""
from app.models import InboundMessage
from tests.conftest import RecordingAdapter, approve_player, use_recording_adapter


def _writes(client, tournament: str, user_id: str, text: str = "нужна помощь"):
    if tournament == "super_mixer":
        approve_player(client, user_id, tournament=tournament)
    return client.app.state.service.handle_inbound(InboundMessage(
        platform="telegram", external_user_id=user_id, display_name="Игрок",
        external_username=f"player{user_id}", conversation_ref={"chat_id": int(user_id)},
        text=text, source="bot_dm", tournament=tournament,
    ))


def test_codes_do_not_repeat_across_contours(client):
    use_recording_adapter(client)
    client.app.state.service.adapters["discord:mixer_cup"] = RecordingAdapter()

    codes = [
        _writes(client, "super_mixer", "1").ticket_code,
        _writes(client, "mixer_cup", "2").ticket_code,
        _writes(client, "super_mixer", "3").ticket_code,
        _writes(client, "mixer_cup", "4").ticket_code,
    ]

    assert len(set(codes)) == len(codes), f"коды повторяются: {codes}"
    assert [code[-2:] for code in codes] == ["01", "02", "03", "04"], (
        "нумерация сквозная по смене, а не своя в каждом турнире"
    )


def test_the_code_still_names_the_shift(client):
    """Буква и дата по-прежнему говорят, в какую смену пришло обращение."""
    use_recording_adapter(client)
    code = _writes(client, "mixer_cup", "9").ticket_code
    assert code[0] in "DN"
    assert len(code) == len("D2108-01")
