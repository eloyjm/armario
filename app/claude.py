"""Claude con la suscripción del servidor, igual que el chat de finanzas: describe las fotos y monta los looks.

Va con el Agent SDK (`claude-agent-sdk`, que trae su propio binario de Claude Code), sin API key ni coste aparte: se
identifica con CLAUDE_CODE_OAUTH_TOKEN (de `claude setup-token`, en ~/.config/armario/armario.env). Cada pregunta es
un solo turno sin herramientas (ni Read, ni Bash, ni web, ni MCP, ni CLAUDE.md): entra el texto (y la foto) y sale
JSON. El proceso de Claude ocupa ~150 MB mientras contesta, así que va de una en una y no arranca si falta memoria.
"""
import asyncio
import base64
import logging
import os
import tempfile
from pathlib import Path

from . import ia

log = logging.getLogger("armario")
MODELO = os.environ.get("ARMARIO_CLAUDE_MODELO", "claude-sonnet-5-5")
# HOME del proceso de Claude: su configuración y sus ficheros, aparte del ~/.claude de quien corre la app
HOME = Path(os.environ.get("ARMARIO_CLAUDE_HOME", Path(__file__).resolve().parent.parent / ".claude-armario"))
SEGUNDOS = 120
MEMORIA_MIN_MB = 350
SISTEMA = ("Eres una parte de una app de armario personal. Contesta siempre con un único objeto JSON válido, sin "
           "texto antes ni después y sin bloques de código.")
_turno = asyncio.Semaphore(1)   # una pregunta a la vez en toda la app (la cola y los looks)


def activado() -> bool:
    return bool(os.environ.get("CLAUDE_CODE_OAUTH_TOKEN")) or (HOME / ".claude" / ".credentials.json").exists()


def memoria_libre_mb() -> int | None:
    try:
        for linea in Path("/proc/meminfo").read_text().splitlines():
            if linea.startswith("MemAvailable:"):
                return int(linea.split()[1]) // 1024
    except OSError:
        pass
    return None


def opciones():
    from claude_agent_sdk import ClaudeAgentOptions
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    carpeta = Path(tempfile.gettempdir()) / "armario-claude"   # vacía: no hay nada que leer ahí (ni con qué)
    carpeta.mkdir(exist_ok=True)
    return ClaudeAgentOptions(
        system_prompt=SISTEMA,
        tools=[],                       # ninguna herramienta de Claude Code
        disallowed_tools=["Bash", "Read", "Write", "Edit", "Glob", "Grep", "WebFetch", "WebSearch", "Task",
                          "NotebookEdit", "Skill"],
        strict_mcp_config=True,         # ni los MCP del usuario del sistema
        setting_sources=[],             # ni CLAUDE.md ni ajustes
        permission_mode="bypassPermissions",
        max_turns=1,
        model=MODELO,
        cwd=str(carpeta),
        env={"HOME": str(HOME)},
    )


def _query(prompt, options):
    from claude_agent_sdk import query
    return query(prompt=prompt, options=options)


def _contenido(instruccion: str, foto: bytes | list[bytes] | None) -> list[dict]:
    """`foto`: una o varias (p. ej. la esfera y la trasera de un reloj)."""
    fotos = foto if isinstance(foto, list) else [foto] if foto else []
    imagenes = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                             "data": base64.b64encode(f).decode()}} for f in fotos]
    return [*imagenes, {"type": "text", "text": instruccion}]


async def preguntar(instruccion: str, foto: bytes | list[bytes] | None = None) -> str:
    """El texto que contesta Claude. Saturado si no puede ahora (límite de uso, memoria, conexión): se reintenta."""
    from claude_agent_sdk import AssistantMessage, ClaudeSDKError, ResultMessage, TextBlock

    if not activado():
        raise ia.IAError("Claude no está activado en el servidor (falta CLAUDE_CODE_OAUTH_TOKEN).")
    libre = memoria_libre_mb()
    if libre is not None and libre < MEMORIA_MIN_MB:
        raise ia.Saturado("El servidor va justo de memoria ahora mismo.")

    async def mensajes():   # en modo streaming, que es el que admite imágenes
        yield {"type": "user", "message": {"role": "user", "content": _contenido(instruccion, foto)}}

    texto, final = "", None
    try:
        async with _turno, asyncio.timeout(SEGUNDOS):
            async for m in _query(mensajes(), opciones()):
                if isinstance(m, AssistantMessage):
                    if m.error:
                        log.warning("Claude: %s", m.error)
                    texto += "".join(b.text for b in m.content if isinstance(b, TextBlock))
                elif isinstance(m, ResultMessage):
                    final = m
    except TimeoutError:
        raise ia.Saturado("Claude está tardando demasiado.") from None
    except ClaudeSDKError as e:
        log.warning("Claude: %s", e)
        raise ia.Saturado("No se ha podido hablar con Claude.") from None
    if final is None or final.is_error:
        estado = final and final.api_error_status
        log.warning("Claude: %s %s", estado, final and (final.result or final.errors))
        if estado in (401, 403):
            raise ia.IAError("Claude rechaza el token del servidor (CLAUDE_CODE_OAUTH_TOKEN).")
        raise ia.Saturado("Claude no está disponible ahora mismo" + (f" ({estado})." if estado else "."))
    return texto or final.result or ""
