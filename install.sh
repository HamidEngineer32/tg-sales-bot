#!/usr/bin/env bash
# Installer for the Telegram sales bot. Run it as root from inside the cloned folder:
#   bash install.sh               install, or repair an existing install
#   bash install.sh update        pull the latest code and restart
#   bash install.sh reconfigure   answer the setup questions again (rewrites .env)
#   bash install.sh webapp        set up the Mini App (the customer page behind the bot's Open button)
#   bash install.sh usdt          set up USDT (TRC20) payments: your wallet address and an optional TronGrid key
#   bash install.sh relay         health reports from an Iranian relay server: prints the command to run there
#   bash install.sh relay new     the same with a new secret: the old one stops working, set the relay up again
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
    local kept_lines=""  # keep the settings these questions don't cover: reviewers, device limit, Mini App, USDT, checks
    [[ -f $ENV_FILE ]] && kept_lines=$(grep -E '^(REVIEWER_IDS|IP_LIMIT|RENEW_DISCOUNT|RENEW_DISCOUNT_DAYS|WEBAPP_[A-Z]+|USDT_WALLET|TRONGRID_API_KEY|MONITOR_MINUTES|MONITOR_TARGETS|RELAY_SECRET|RELAY_STALE_MINUTES|RELAY_TRAFFIC_COUNT|ORDER_REMINDER_MINUTES|WALLET_ENABLED|WALLET_TOPUPS)=' "$ENV_FILE" || true)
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
        if [[ -n $kept_lines ]]; then printf '%s\n' "$kept_lines" >>"$ENV_FILE"; fi
    )
    chown "root:$RUN_USER" "$ENV_FILE"
    chmod 640 "$ENV_FILE"
    green "saved $ENV_FILE"
}

# env_value KEY: the value of KEY in .env, without quotes
env_value() {
    [[ -f $ENV_FILE ]] || return 0
    local line
    line=$(grep -E "^$1=" "$ENV_FILE" | tail -n1) || return 0
    line=${line#*=}
    line=${line#\"}
    printf '%s' "${line%\"}"
}

# set_env KEY VALUE: replace or add a line in .env, keeping the file's owner and mode
set_env() {
    local tmp
    tmp=$(mktemp)
    grep -vE "^$1=" "$ENV_FILE" >"$tmp" || true
    printf '%s=%s\n' "$1" "$2" >>"$tmp"
    cat "$tmp" >"$ENV_FILE"
    rm -f "$tmp"
}

port_in_use() {
    ss -ltnH "( sport = :$1 )" 2>/dev/null | grep -q .
}

# wait_for_webapp PORT: wait for the bot's Mini App web server to answer on PORT, or stop with its log
wait_for_webapp() {
    local _
    for _ in 1 2 3 4 5; do
        if curl -sk --max-time 5 "https://127.0.0.1:$1/healthz" | grep -q ok; then
            return 0
        fi
        sleep 2
    done
    red "the Mini App web server does not answer on port $1. Last log lines:"
    journalctl -u "$SERVICE" -n 30 --no-pager | grep -iE 'mini app|error|port' || true
    exit 1
}

setup_webapp() {
    [[ -f $ENV_FILE ]] || die "install the bot first: bash install.sh"
    command -v openssl >/dev/null || die "openssl is missing: apt-get install -y openssl"
    echo
    green "Mini App: the customer page behind the bot's Open button."
    echo "It needs a domain or subdomain on Cloudflare with the orange cloud on, e.g. app.example.com,"
    echo "and a Cloudflare origin certificate (PEM) that covers it."
    echo

    local current domain port cert key
    current=$(env_value WEBAPP_URL)
    current=${current#https://}
    ask domain "Mini App domain, e.g. app.example.com" "${current%%/*}"
    domain=${domain#https://}
    domain=${domain%%/*}
    [[ $domain =~ ^[A-Za-z0-9.-]+\.[A-Za-z]{2,}$ ]] || die "not a domain name: $domain"

    current=$(env_value WEBAPP_PORT)
    ask port "Port for the Mini App web server (above 1024, not used by anything else)" "${current:-2087}"
    if ! [[ $port =~ ^[0-9]+$ ]] || ((port <= 1024 || port > 65535)); then
        die "pick a port between 1025 and 65535"
    fi
    if port_in_use "$port" && [[ $port != "$(env_value WEBAPP_PORT)" ]]; then
        die "port $port is already in use. Pick another one."
    fi

    local cert_default="" key_default=""
    if [[ -f /root/cert/cf/origin.pem && -f /root/cert/cf/origin.key ]]; then
        cert_default=/root/cert/cf/origin.pem
        key_default=/root/cert/cf/origin.key
    fi
    ask cert "Origin certificate file (PEM)" "$cert_default"
    ask key "Its private key file" "$key_default"
    [[ -r $cert && -r $key ]] || die "cannot read $cert or $key"
    openssl x509 -in "$cert" -noout -checkhost "$domain" 2>/dev/null | grep -q "does match" ||
        die "the certificate in $cert does not cover $domain"
    [[ $(openssl x509 -in "$cert" -noout -pubkey | sha256sum) == $(openssl pkey -in "$key" -pubout | sha256sum) ]] ||
        die "$key is not the private key of $cert"

    # The bot runs as $RUN_USER and cannot read root's files: give it its own copy.
    ensure_user
    local tls_dir="$APP_DIR/data/tls"
    install -d -m 700 -o "$RUN_USER" -g "$RUN_USER" "$tls_dir"
    install -m 644 -o "$RUN_USER" -g "$RUN_USER" "$cert" "$tls_dir/cert.pem"
    install -m 600 -o "$RUN_USER" -g "$RUN_USER" "$key" "$tls_dir/key.pem"

    set_env WEBAPP_URL "https://$domain/"
    set_env WEBAPP_PORT "$port"
    set_env WEBAPP_HOST "0.0.0.0"
    set_env WEBAPP_CERT "$tls_dir/cert.pem"
    set_env WEBAPP_KEY "$tls_dir/key.pem"
    green "saved the Mini App settings in $ENV_FILE"

    restart_and_check
    wait_for_webapp "$port"
    green "the Mini App web server is running on port $port."
    cat <<EOF

Finish the setup in Cloudflare and Telegram:
  1. Cloudflare > DNS: add an A record for $domain pointing to this server, Proxy status: Proxied.
  2. Cloudflare > Rules > Origin Rules: when Hostname equals $domain, rewrite the destination port to $port.
  3. Firewall: open port $port to Cloudflare's IP ranges only (https://www.cloudflare.com/ips/).
  4. @BotFather > /mybots > your bot > Bot Settings > Configure Mini App > Enable Mini App,
     and send https://$domain/
The bot has already set its menu button (next to the message box) to open the Mini App.
EOF
}

setup_usdt() {
    [[ -f $ENV_FILE ]] || die "install the bot first: bash install.sh"
    [[ -x $APP_DIR/venv/bin/python ]] || die "the bot's Python environment is missing: run bash install.sh"
    echo
    green "USDT payments: customers pay USDT on the TRON network (TRC20) and the bot delivers by itself."
    echo "Use a wallet of your own (Trust Wallet, TronLink...), not an exchange deposit address:"
    echo "exchanges often don't credit small deposits. Only the public address goes here, never the"
    echo "wallet's recovery phrase or private key."
    echo

    local current wallet key
    current=$(env_value USDT_WALLET)
    ask wallet "TRC20 wallet address (starts with T; - turns USDT payments off)" "$current"
    if [[ $wallet == "-" ]]; then
        set_env USDT_WALLET ""
        green "USDT payments are off."
        restart_and_check
        return
    fi
    if ! (cd "$APP_DIR" && venv/bin/python -B -c 'import sys; from salesbot.tron import is_tron_address; sys.exit(not is_tron_address(sys.argv[1]))' "$wallet"); then
        die "$wallet is not a valid TRON address. Copy it again from your wallet: it starts with T and has 34 characters."
    fi

    current=$(env_value TRONGRID_API_KEY)
    if [[ -n $current ]]; then
        ask key "TronGrid API key (Enter keeps the current one, - removes it)" "" optional
        [[ -z $key ]] && key=$current
        [[ $key == "-" ]] && key=""
    else
        ask key "TronGrid API key (optional, free at trongrid.io; Enter to skip)" "" optional
    fi

    set_env USDT_WALLET "$wallet"
    set_env TRONGRID_API_KEY "$key"
    green "saved the USDT settings in $ENV_FILE"
    restart_and_check
    echo
    green "last step: send the bot the price of 1 USDT in Toman, e.g. /usdtrate 105000"
}

# setup_relay [new]: print the command that sets up the relay's health check ("new": with a new secret)
setup_relay() {
    [[ -f $ENV_FILE ]] || die "install the bot first: bash install.sh"
    local url secret port name code tmp
    url=$(env_value WEBAPP_URL)
    [[ -n $url ]] || die "the relay reports to the Mini App web server: set it up first with bash install.sh webapp"
    secret=$(env_value RELAY_SECRET)
    if [[ -z $secret || ${1:-} == new ]]; then
        command -v openssl >/dev/null || die "openssl is missing: apt-get install -y openssl"
        secret=$(openssl rand -hex 24)
        set_env RELAY_SECRET "$secret"
        green "saved a new RELAY_SECRET in $ENV_FILE"
        restart_and_check
    fi

    # Ask for what the relay's setup downloads, here and without Cloudflare in between, so that a
    # problem on this server shows up now and not on the relay.
    port=$(env_value WEBAPP_PORT)
    port=${port:-2087}
    wait_for_webapp "$port"
    tmp=$(mktemp)
    for name in e2e_check.py relay_check.py xray; do
        code=$(curl -sk --max-time 120 -o "$tmp" -w '%{http_code}' -H "X-Relay-Secret: $secret" \
            "https://127.0.0.1:$port/api/relay/files/$name" || true)
        if [[ $code != 200 ]]; then
            red "the bot does not hand out $name (HTTP $code): $(head -c 300 "$tmp")"
            rm -f "$tmp"
            exit 1
        fi
    done
    rm -f "$tmp"
    green "the bot hands out the check and xray."
    echo
    green "run this on the Iranian relay server, as root:"
    echo "curl -fsS -H 'X-Relay-Secret: $secret' ${url%/}/api/relay/setup | bash"
    echo
    echo "It installs a check that runs every 10 minutes. After the first one, /tunnels in the bot shows the result."
    echo "Run it again after a bot update that changes the check: it replaces the script on the relay."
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
    webapp)
        setup_webapp
        ;;
    usdt)
        setup_usdt
        ;;
    relay)
        setup_relay "${2:-}"
        ;;
    *)
        die "usage: bash install.sh [install|update|reconfigure|webapp|usdt|relay [new]]"
        ;;
    esac
}

main "$@"
