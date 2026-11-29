"""tools/e2e_check.py: turning share links into xray client settings."""

import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("e2e_check", Path(__file__).parent.parent / "tools" / "e2e_check.py")
e2e = importlib.util.module_from_spec(spec)
spec.loader.exec_module(e2e)

UUID = "11111111-2222-3333-4444-555555555555"


def test_reality_raw_link():
    link = (f"vless://{UUID}@5.6.7.8:8443?type=tcp&security=reality&pbk=PUBKEY&fp=chrome&sni=dl.google.com"
            "&sid=ab12&spx=%2F&flow=xtls-rprx-vision#S1-reality-tg10_1")
    name, target, outbound = e2e.parse_vless(link)
    assert (name, target) == ("S1-reality-tg10_1", "5.6.7.8:8443")
    server = outbound["settings"]["vnext"][0]
    assert (server["address"], server["port"]) == ("5.6.7.8", 8443)
    assert server["users"] == [{"id": UUID, "encryption": "none", "flow": "xtls-rprx-vision"}]
    stream = outbound["streamSettings"]
    assert (stream["network"], stream["security"]) == ("tcp", "reality")
    assert stream["realitySettings"] == {
        "serverName": "dl.google.com", "fingerprint": "chrome", "publicKey": "PUBKEY", "shortId": "ab12", "spiderX": "/"
    }


def test_xhttp_ws_and_ipv6_links():
    link = f"vless://{UUID}@9.10.11.12:8080?type=xhttp&path=%2Fv4m8tq&host=&mode=auto&security=reality&pbk=K&fp=firefox&sni=a.com&sid=&spx=%2F#S2-xhttp"
    _, _, outbound = e2e.parse_vless(link)
    assert outbound["streamSettings"]["xhttpSettings"] == {"path": "/v4m8tq", "host": "", "mode": "auto"}
    assert outbound["streamSettings"]["realitySettings"]["fingerprint"] == "firefox"
    assert outbound["settings"]["vnext"][0]["users"][0]["flow"] == ""

    link = f"vless://{UUID}@[2a01:4f8::1]:443?type=ws&security=tls&sni=api.example.com&path=%2Fa8f3k2&host=api.example.com&alpn=http%2F1.1"
    name, target, outbound = e2e.parse_vless(link)
    assert (name, target) == ("[2a01:4f8::1]:443", "[2a01:4f8::1]:443")  # no remark: the address is the name
    stream = outbound["streamSettings"]
    assert stream["wsSettings"] == {"path": "/a8f3k2", "host": "api.example.com"}
    assert stream["tlsSettings"] == {"serverName": "api.example.com", "fingerprint": "chrome", "alpn": ["http/1.1"]}
