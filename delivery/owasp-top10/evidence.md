# Verification record

Compare the [baseline](baseline.md) at 2a3825b with the [audit](OWASP-Top-10.md). Both findings are rated high. Production reachability and host-level privileges remain unverified.

## Port bindings

Before, the production Compose mappings omitted the host IP. After, all three explicitly specify IPv4 loopback. Run `python3 scripts/check_production_config.py` from the repository root. This checks the rendered services and exact TCP ports without using production secrets.

```text
Production Compose ports, user overrides and privilege settings passed
```

This requires a same-host reverse proxy. Verify external HTTPS and staff events before rollout.

## Container privileges

Before, the API and interface images inherited root startup. After, Compose runs the API as UID 10001 and the interface image selects node. Local reduced-image checks produced the following output.

```text
uid=10001(brasaland) gid=10001(brasaland) groups=10001(brasaland)
700 brasaland .local
700 brasaland data/eval
700 brasaland data/raw/rfp-intake
uid=1000(node) gid=1000(node) groups=1000(node)
nginx: configuration file /etc/nginx/nginx.conf test is successful
```

The API account could create files in the three private directories and could read but could not write the application entry point. The [CI workflow](../../.github/workflows/production-hardening.yml) repeats these checks with full images. Check its result on the PR before approval.
