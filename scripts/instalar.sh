#!/usr/bin/env bash
# Instala (o actualiza) armario en el servidor, como eloy: el código en ~/armario (clon de GitHub), las claves, el
# servicio de usuario, el despliegue automático desde main de GitHub (armario-github.timer, cada 5 min) y la
# publicación en la tailnet. Se puede repetir. Mismo esquema que pelucos.
#
#   scripts/instalar.sh [URL de GitHub]   (por defecto, la de origin de este repo)
#
# Claves, en ~/.config/armario/armario.env (no está en el repo ni en las copias):
#   ARMARIO_OPENAI_CLAVE   la pone Eloy (platform.openai.com → API keys); sin ella, la cola se queda en pausa.
#   CLAUDE_CODE_OAUTH_TOKEN   Claude con la suscripción (describe las fotos y monta los looks, ver app/claude.py):
#                             si falta, se copia el del chat de finanzas (~/finanzas/.env); si no, `claude setup-token`.
#
# Solo hace falta root para `loginctl enable-linger` y `tailscale serve` (https://<servidor>:10005 → 127.0.0.1:8600).
set -euo pipefail
cd "$(dirname "$0")/.."
URL="${1:-$(git remote get-url origin)}"
APP="$HOME/armario"
LIB="$HOME/.local/lib/armario"
UNIDADES="$HOME/.config/systemd/user"
CLAVES="$HOME/.config/armario/armario.env"
PUERTO=8600
PUERTO_TAILNET=10005
export XDG_RUNTIME_DIR="/run/user/$(id -u)"

echo "==> Código en $APP (clon de $URL)"
[[ -d "$APP/.git" ]] || git clone -q "$URL" "$APP"
[[ -d "$APP/.venv" ]] || python3 -m venv "$APP/.venv"
"$APP/.venv/bin/pip" install -q -r "$APP/requirements.txt"
mkdir -p "$APP/datos/fotos" "$APP/datos/entrada" && chmod 700 "$APP/datos"

echo "==> Claves en $CLAVES"
install -d -m 700 "$(dirname "$CLAVES")"
[[ -f "$CLAVES" ]] || install -m 600 /dev/null "$CLAVES"
grep -q '^ARMARIO_OPENAI_CLAVE=.' "$CLAVES" || echo "!! Falta ARMARIO_OPENAI_CLAVE en $CLAVES: la cola no generará fotos" >&2
if ! grep -q '^CLAUDE_CODE_OAUTH_TOKEN=.' "$CLAVES"; then
  grep '^CLAUDE_CODE_OAUTH_TOKEN=.' "$HOME/finanzas/.env" >> "$CLAVES" 2>/dev/null || true
  grep -q '^CLAUDE_CODE_OAUTH_TOKEN=.' "$CLAVES" && echo "    Copiado el token de Claude del chat de finanzas." \
    || echo "!! Falta CLAUDE_CODE_OAUTH_TOKEN en $CLAVES (claude setup-token): sin él no hay fichas ni looks" >&2
fi

echo "==> Copia instalada en $LIB (un despliegue roto no la rompe; cada despliegue bueno la renueva)"
install -D -m 755 "$APP/scripts/desplegar.sh" "$LIB/desplegar.sh"

echo "==> Unidades systemd de usuario"
mkdir -p "$UNIDADES"
cat > "$UNIDADES/armario.service" <<EOF
[Unit]
Description=Armario (web del catálogo de ropa y su cola de fotos de catálogo)
After=network-online.target

[Service]
WorkingDirectory=%h/armario
Environment=PYTHONUNBUFFERED=1
EnvironmentFile=%h/.config/armario/armario.env
# Solo escucha en el propio equipo: desde fuera se entra por Tailscale (tailscale serve), con HTTPS
ExecStart=%h/armario/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port $PUERTO --proxy-headers --forwarded-allow-ips 127.0.0.1
Restart=always
RestartSec=5
UMask=0077
# La web y la cola ~150 MB; cada pregunta a Claude arranca su proceso (~150-250 MB), de una en una
MemoryMax=800M

[Install]
WantedBy=default.target
EOF
cat > "$UNIDADES/armario-github.service" <<'EOF'
[Unit]
Description=Armario: desplegar main de GitHub si hay un commit nuevo
After=network-online.target

[Service]
Type=oneshot
ExecStart=%h/.local/lib/armario/desplegar.sh
EOF
cat > "$UNIDADES/armario-github.timer" <<'EOF'
[Unit]
Description=Mirar main de GitHub de armario cada 5 min

[Timer]
OnBootSec=4min
OnUnitActiveSec=5min
AccuracySec=20s

[Install]
WantedBy=timers.target
EOF
loginctl show-user "$USER" -p Linger --value 2>/dev/null | grep -qx yes || sudo loginctl enable-linger "$USER"
systemctl --user daemon-reload
systemctl --user enable --quiet armario.service
systemctl --user restart armario.service
systemctl --user enable --now --quiet armario-github.timer
for _ in $(seq 1 15); do
  sleep 1
  curl -fsS -o /dev/null "http://127.0.0.1:$PUERTO/salud" && break
done
curl -fsS -o /dev/null "http://127.0.0.1:$PUERTO/salud" || { echo "La web no responde: journalctl --user -u armario -n 50" >&2; exit 1; }
echo "    En marcha en http://127.0.0.1:$PUERTO"

echo "==> Tailscale (https, solo dentro de la tailnet)"
if tailscale serve status 2>/dev/null | grep -q ":$PUERTO_TAILNET "; then
  echo "    Ya publicado."
else
  sudo tailscale serve --bg --https=$PUERTO_TAILNET "http://127.0.0.1:$PUERTO"
fi
nombre=$(tailscale status --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')
echo "==> Listo: https://$nombre:$PUERTO_TAILNET   ·   Fotos en lote: $APP/datos/entrada   ·   Logs: journalctl --user -u armario -u armario-github"
