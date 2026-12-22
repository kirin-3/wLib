#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Send the builder's DLsite requests through a WireGuard VPN. Run as root on
# the builder host, with the provider's WireGuard config on stdin:
#   setup-wireguard.sh < provider.conf
# Safe to run again, also with another config. It replaces the SSH tunnel
# (wlib-catalog-tunnel.service) on 127.0.0.1:8888 only after DLsite answers
# through the VPN. Rollback:
#   systemctl disable --now tinyproxy wg-quick@wg-dlsite
#   systemctl enable --now wlib-catalog-tunnel.service
set -euo pipefail
umask 077

IFACE=wg-dlsite
TABLE=51888
CONF="/etc/wireguard/$IFACE.conf"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ "$(id -u)" -ne 0 ]; then
    echo "Run as root." >&2
    exit 1
fi

provider="$(tr -d '\r')"
value() { sed -nE "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*(.*[^[:space:]])[[:space:]]*\$/\1/Ip" <<<"$provider" | head -n 1; }
private_key="$(value PrivateKey)"
public_key="$(value PublicKey)"
preshared_key="$(value PresharedKey)"
endpoint="$(value Endpoint)"
address="$(value Address | tr ',' '\n' | tr -d ' ' | grep -E '^[0-9.]+(/[0-9]+)?$' | head -n 1 || true)"
address="${address%/*}"
if [ -z "$private_key" ] || [ -z "$public_key" ] || [ -z "$endpoint" ] || [ -z "$address" ]; then
    echo "The config needs PrivateKey, an IPv4 Address, PublicKey and Endpoint." >&2
    exit 1
fi

dnf install -y wireguard-tools tinyproxy nftables >/dev/null

# Stop with the old file, so its PreDown removes the rules it added.
systemctl stop "wg-quick@$IFACE"
install -d -m 0700 /etc/wireguard
# Table = off keeps the host's own routes: only traffic sent from the VPN
# address (tinyproxy's Bind) uses the tunnel. The nft table refuses new
# connections from the VPN to this host. DNS stays the host's own.
cat >"$CONF" <<EOF
[Interface]
PrivateKey = $private_key
Address = $address/32
Table = off
MTU = 1380
PostUp = nft 'table inet wg_dlsite { chain input { type filter hook input priority 0; iifname "%i" ct state established,related accept; iifname "%i" drop; }; }'
PostUp = ip route replace default dev %i table $TABLE
PostUp = ip rule add from $address lookup $TABLE priority 1000
PreDown = ip rule del from $address lookup $TABLE priority 1000
PostDown = nft delete table inet wg_dlsite

[Peer]
PublicKey = $public_key
${preshared_key:+PresharedKey = $preshared_key}
AllowedIPs = 0.0.0.0/0
Endpoint = $endpoint
EOF
restorecon -R /etc/wireguard 2>/dev/null || true
systemctl start "wg-quick@$IFACE"

status="$(curl -sS -m 30 --interface "$address" -o /dev/null -w '%{http_code}' https://www.dlsite.com/maniax/ || true)"
if [ "$status" != 200 ]; then
    systemctl stop "wg-quick@$IFACE"
    echo "DLsite answered '$status' through the VPN, not 200. The proxy was not switched." >&2
    exit 1
fi

{ cat "$HERE/tinyproxy.conf"; printf '\n# Send through the WireGuard tunnel.\nBind %s\n' "$address"; } \
    | install -m 0644 /dev/stdin /etc/tinyproxy/tinyproxy.conf
install -m 0644 "$HERE/filter" /etc/tinyproxy/filter
if systemctl cat wlib-catalog-tunnel.service >/dev/null 2>&1; then
    systemctl disable --now wlib-catalog-tunnel.service
fi
systemctl enable "wg-quick@$IFACE" tinyproxy
systemctl restart tinyproxy

status="$(curl -sS -m 30 -x http://127.0.0.1:8888 -o /dev/null -w '%{http_code}' https://www.dlsite.com/maniax/ || true)"
echo "DLsite through the proxy: HTTP $status"
[ "$status" = 200 ]
