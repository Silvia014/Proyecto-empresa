"""Check rendered production settings without reading local credentials."""
import json
import subprocess
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as work:
    config = Path(work, "compose.yaml")
    config.write_bytes((root / "docker-compose.prod.yml").read_bytes())
    Path(work, ".env.local").touch()
    services = json.loads(subprocess.check_output(
        ["docker", "compose", "-f", str(config), "config", "--format", "json"],
        cwd=work,
    ))["services"]

expected = {"api": {8000}, "interfaces": {3000, 3001}}
if services.keys() != expected.keys():
    raise SystemExit("Review the production service inventory")
for name, service in services.items():
    ports = service.get("ports", [])
    if len(ports) != len(expected[name]) or any(
        p.get("host_ip") != "127.0.0.1" or int(p["published"]) != p["target"]
        or p.get("protocol") != "tcp" for p in ports
    ) or {p["target"] for p in ports} != expected[name]:
        raise SystemExit(f"Unexpected {name} port publication")
    if service.get("privileged") or service.get("network_mode") == "host":
        raise SystemExit(f"Unexpected privileges for {name}")
    if "no-new-privileges:true" not in service.get("security_opt", []):
        raise SystemExit(f"Missing privilege restriction for {name}")
if services["api"].get("user") != "10001:10001" or "user" in services["interfaces"]:
    raise SystemExit("Unexpected production user override")
print("Production Compose ports, user overrides and privilege settings passed")
