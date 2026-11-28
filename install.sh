#!/usr/bin/env bash
# Installer for the Telegram sales bot. Run it as root from inside the cloned folder:
#   bash install.sh               install, or repair an existing install
#   bash install.sh update        pull the latest code and restart
#   bash install.sh reconfigure   answer the setup questions again (rewrites .env)
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="$APP_DIR/.env"
SERVICE="salesbot"
RUN_USER="salesbot"
XUI_BIN="${XUI_BIN:-/usr/local/x-ui/x-ui}"

red() { printf '\033[31m%s\033[0m\n' "$*"; }
green() { printf '\033[32m%s\033[0m\n' "$*"; }
yellow() { printf '\033[33m%s\033[0m\n' "$*"; }
die() {
    red "error: $*"
    exit 1
}

# ask VAR "question" [default] [optional]
ask() {
    local var=$1 question=$2 default=${3-} optional=${4-} value
    while true; do
        if [[ -n $default ]]; then
            read -r -p "$question [$default]: " value || true
            value=${value:-$default}
        else
            read -r -p "$question: " value || true
        fi
        value="${value#"${value%%[![:space:]]*}"}"
        value="${value%"${value##*[![:space:]]}"}"
        if [[ -n $value || $optional == optional ]]; then
            break
        fi
        yellow "  this one is required"
    done
    printf -v "$var" '%s' "$value"
}

install_packages() {
    if ! command -v git >/dev/null || ! command -v curl >/dev/null || ! python3 -c 'import ensurepip' 2>/dev/null; then
        green "installing python3-venv, git and curl..."
        apt-get update -qq
        DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-venv git curl >/dev/null
    fi
}

setup_venv() {
    green "installing Python packages..."
    [[ -x $APP_DIR/venv/bin/python ]] || python3 -m venv "$APP_DIR/venv"
    "$APP_DIR/venv/bin/pip" install -q --upgrade pip
    "$APP_DIR/venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"
}

ensure_user() {
    id -u "$RUN_USER" >/dev/null 2>&1 ||
        useradd --system --home-dir "$APP_DIR" --no-create-home --shell /usr/sbin/nologin "$RUN_USER"
    mkdir -p "$APP_DIR/data"
    chown -R "$RUN_USER:$RUN_USER" "$APP_DIR/data"
    chmod 750 "$APP_DIR/data"
}

# Builds https://127.0.0.1:<port><web base path> from the local 3x-ui settings.
detect_panel_url() {
    [[ -x $XUI_BIN ]] || return 1
    local show port path
    show=$("$XUI_BIN" setting -show true 2>/dev/null) || return 1
    port=$(grep -Eo 'port: [0-9]+' <<<"$show" | head -n1 | awk '{print $2}')
    path=$(grep -Eo 'webBasePath: [^[:space:]]+' <<<"$show" | head -n1 | awk '{print $2}')
    [[ -n $port && -n $path ]] || return 1
    [[ $path == /* ]] || path="/$path"
    [[ $path == */ ]] || path="$path/"
    printf 'https://127.0.0.1:%s%s' "$port" "$path"
}

panel_api() {
    curl -sk --max-time 15 -X "$1" -H "Authorization: Bearer $PANEL_TOKEN" -H 'Accept: application/json' \
        "${PANEL_URL}$2"
}

list_inbounds() {
    panel_api GET panel/api/inbounds/list | python3 -c '
import json, sys
try:
    data = json.load(sys.stdin)
except Exception:
    sys.exit(1)
if not isinstance(data, dict) or not data.get("success"):
    sys.exit(1)
for ib in data.get("obj") or []:
    print("  %s  %s  (port %s)" % (ib.get("id"), ib.get("remark"), ib.get("port")))
'
}

detect_sub_uri() {
    panel_api POST panel/api/setting/all | python3 -c '
import json, sys
try:
    print((json.load(sys.stdin).get("obj") or {}).get("subURI") or "")
except Exception:
    pass
'
}

configure() {
    echo
    green "Bot settings. You can change them later in $ENV_FILE"
    ask BOT_TOKEN "Bot token from @BotFather"
    ask ADMIN_IDS "Your numeric Telegram ID from @userinfobot (several: comma-separated)"

    local detected=""
    detected=$(detect_panel_url || true)
    ask PANEL_URL "Panel address including its web base path" "$detected"
    [[ $PANEL_URL == */ ]] || PANEL_URL="$PANEL_URL/"
    ask PANEL_TOKEN "Panel API token (Panel Settings > Authentication > API tokens, scope Admin)"

    echo "checking the panel..."
    local inbounds=""
    if inbounds=$(list_inbounds) && [[ -n $inbounds ]]; then
        green "panel OK. Inbounds (ID  name  port):"
        echo "$inbounds"
    else
        yellow "could not read the inbounds with this address and token."
        yellow "fix PANEL_URL or PANEL_TOKEN in $ENV_FILE later, then: systemctl restart $SERVICE"
    fi
    ask INBOUND_IDS "IDs of the inbounds new users get, comma-separated (empty = set later)" "" optional

    local sub_detected=""
    sub_detected=$(detect_sub_uri || true)
    ask SUB_URL_PREFIX "Subscription link prefix (a subscription link without its last part)" "$sub_detected"
    [[ $SUB_URL_PREFIX == */ ]] || SUB_URL_PREFIX="$SUB_URL_PREFIX/"

    ask BRAND "Brand name shown in the bot" "VPN"
    ask CARD_NUMBER "Card number customers pay to"
    ask CARD_HOLDER "Card holder name" "" optional
    ask SUPPORT "Support Telegram username, e.g. @mysupport" "" optional
    ask CHANNEL "Channel users must join, e.g. @mychannel (empty = no forced join)" "" optional
    ask TRIAL_GB "Free trial size in GB (0 = no free trial)" "1"
    ask TRIAL_DAYS "Free trial length in days" "1"
    ask REFERRAL_PERCENT "Discount percent earned per referred buyer (0 = off)" "10"

    local trial_enabled=true
    [[ $TRIAL_GB == 0 ]] && trial_enabled=false
    (
        umask 077
        cat >"$ENV_FILE" <<EOF
BOT_TOKEN=$BOT_TOKEN
ADMIN_IDS=$ADMIN_IDS
PANEL_URL=$PANEL_URL
PANEL_TOKEN=$PANEL_TOKEN
PANEL_VERIFY_TLS=false
INBOUND_IDS=$INBOUND_IDS
SUB_URL_PREFIX=$SUB_URL_PREFIX
BRAND="$BRAND"
CARD_NUMBER=$CARD_NUMBER
CARD_HOLDER="$CARD_HOLDER"
SUPPORT=$SUPPORT
CHANNEL=$CHANNEL
CHANNEL_LINK=
TRIAL_ENABLED=$trial_enabled
TRIAL_GB=$TRIAL_GB
TRIAL_DAYS=$TRIAL_DAYS
REFERRAL_PERCENT=$REFERRAL_PERCENT
CLIENT_PREFIX=tg
DB_PATH=$APP_DIR/data/bot.db
REMINDER_HOURS=6
BACKUP_HOURS=24
EOF
    )
    chown "root:$RUN_USER" "$ENV_FILE"
    chmod 640 "$ENV_FILE"
    green "saved $ENV_FILE"
}

write_service() {
    cat >"/etc/systemd/system/$SERVICE.service" <<EOF
[Unit]
Description=Telegram sales bot for 3x-ui
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$RUN_USER
Group=$RUN_USER
WorkingDirectory=$APP_DIR
EnvironmentFile=$ENV_FILE
ExecStart=$APP_DIR/venv/bin/python -m salesbot
Restart=always
RestartSec=5
NoNewPrivileges=true
ProtectSystem=full
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF
    systemctl daemon-reload
    systemctl enable "$SERVICE" >/dev/null 2>&1
}

restart_and_check() {
    systemctl restart "$SERVICE"
    sleep 4
    if systemctl is-active --quiet "$SERVICE"; then
        green "the bot is running."
        echo "open your bot in Telegram and send /start, then /admin for the admin commands."
    else
        red "the bot did not start. Last log lines:"
        journalctl -u "$SERVICE" -n 20 --no-pager || true
        exit 1
    fi
}

main() {
    [[ $EUID -eq 0 ]] || die "run this as root"
    case "${1:-install}" in
    install)
        install_packages
        setup_venv
        ensure_user
        [[ -f $ENV_FILE ]] || configure
        write_service
        restart_and_check
        ;;
    update)
        git -C "$APP_DIR" pull --ff-only
        setup_venv
        restart_and_check
        ;;
    reconfigure)
        ensure_user
        configure
        restart_and_check
        ;;
    *)
        die "usage: bash install.sh [install|update|reconfigure]"
        ;;
    esac
}

main "$@"
