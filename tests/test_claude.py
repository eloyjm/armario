import asyncio
import base64

import pytest
from claude_agent_sdk import AssistantMessage, CLIConnectionError, ResultMessage, TextBlock

import app.claude as claude
from app import ia

PREGUNTAR = claude.preguntar   # el de verdad: conftest lo sustituye en claude, no en esta copia


def resultado(error=False, estado=None, texto="{}"):
    return ResultMessage(subtype="error" if error else "success", duration_ms=1, duration_api_ms=1, is_error=error,
                         num_turns=1, session_id="s", result=texto, api_error_status=estado)


@pytest.fixture
def sdk(monkeypatch):
    """Sustituye el proceso de Claude: devuelve lo que haya en `sdk.mensajes` y apunta lo que se le pide."""
    class Falso:
        mensajes = [AssistantMessage(content=[TextBlock(text='{"ok": 1}')], model="m"), resultado()]
        pedido, opciones = None, None
    falso = Falso()

    def query(prompt, options):
        async def correr():
            falso.pedido = [m async for m in prompt]
            falso.opciones = options
            for m in falso.mensajes:
                if isinstance(m, Exception):
                    raise m
                yield m
        return correr()
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "token-de-prueba")
    monkeypatch.setattr(claude, "_query", query)
    monkeypatch.setattr(claude, "memoria_libre_mb", lambda: 2000)
    return falso


def test_pregunta_con_foto_y_sin_herramientas(sdk, tmp_path, monkeypatch):
    monkeypatch.setattr(claude, "HOME", tmp_path / "home")
    assert asyncio.run(PREGUNTAR("Describe", b"foto")) == '{"ok": 1}'
    imagen, texto = sdk.pedido[0]["message"]["content"]
    assert imagen["source"]["data"] == base64.b64encode(b"foto").decode() and texto == {"type": "text", "text": "Describe"}
    o = sdk.opciones
    assert o.tools == [] and o.setting_sources == [] and o.strict_mcp_config and o.max_turns == 1
    assert o.model == claude.MODELO and o.env == {"HOME": str(tmp_path / "home")}
    asyncio.run(PREGUNTAR("Solo texto"))
    assert sdk.pedido[0]["message"]["content"] == [{"type": "text", "text": "Solo texto"}]


@pytest.mark.parametrize("mensajes, error, texto", [
    ([resultado(True, 429)], ia.Saturado, "no está disponible"),
    ([resultado(True, 401)], ia.IAError, "token"),
    ([CLIConnectionError("se cayó")], ia.Saturado, "No se ha podido hablar"),
    ([], ia.Saturado, "no está disponible"),
])
def test_errores(sdk, mensajes, error, texto):
    sdk.mensajes = mensajes
    with pytest.raises(error, match=texto):
        asyncio.run(PREGUNTAR("x"))


def test_sin_token_o_sin_memoria(sdk, monkeypatch, tmp_path):
    monkeypatch.setattr(claude, "memoria_libre_mb", lambda: 100)
    with pytest.raises(ia.Saturado, match="memoria"):
        asyncio.run(PREGUNTAR("x"))
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN")
    monkeypatch.setattr(claude, "HOME", tmp_path)
    with pytest.raises(ia.IAError, match="CLAUDE_CODE_OAUTH_TOKEN") as e:
        asyncio.run(PREGUNTAR("x"))
    assert not isinstance(e.value, ia.Saturado)
