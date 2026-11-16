"""Tailscale: this machine's MagicDNS https URL, `tailscale serve` for our port, and peers."""

from __future__ import annotations

import json

from replyline.setup.runner import Runner


def status(runner: Runner) -> dict | None:
    r = runner.run(["tailscale", "status", "--json"], mutate=False)
    if not r.ok:
        return None
    try:
        return json.loads(r.out)
    except ValueError:
        return None


def dns_name(st: dict | None) -> str | None:
    name = ((st or {}).get("Self") or {}).get("DNSName") or ""
    return name.rstrip(".") or None


def public_url(st: dict | None, port: int) -> str | None:
    name = dns_name(st)
    return f"https://{name}:{port}" if name else None


def target(port: int) -> str:
    return f"http://127.0.0.1:{port}"


def serve_cmd(port: int) -> list[str]:
    return ["tailscale", "serve", "--bg", f"--https={port}", target(port)]


NEEDS_ROOT = "tailscale serve needs root on this machine"


def denied(output: str) -> bool:
    """`tailscale serve` refused because this user is not root or the Tailscale operator (Linux)."""
    return "Access denied" in output or "--operator" in output


def serve_off_cmd(port: int) -> list[str]:
    return ["tailscale", "serve", f"--https={port}", "off"]


def serving(runner: Runner, port: int) -> bool:
    """True when `tailscale serve` maps https:<port> to our local server."""
    r = runner.run(["tailscale", "serve", "status", "--json"], mutate=False)
    try:
        web = (json.loads(r.out) if r.ok else {}).get("Web") or {}
    except ValueError:
        return False
    for hostport, conf in web.items():
        if hostport.endswith(f":{port}"):
            proxies = [h.get("Proxy", "") for h in (conf.get("Handlers") or {}).values()]
            if any(p.rstrip("/") in (target(port), f"http://localhost:{port}") for p in proxies):
                return True
    return False


def peers(st: dict | None) -> list[dict]:
    out = []
    for p in ((st or {}).get("Peer") or {}).values():
        out.append(
            {
                "name": p.get("HostName") or "",
                "dns": (p.get("DNSName") or "").rstrip("."),
                "os": p.get("OS") or "",
                "online": bool(p.get("Online")),
            }
        )
    return sorted(out, key=lambda p: p["name"].lower())
