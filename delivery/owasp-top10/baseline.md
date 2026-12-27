# Brasaland pre-change evidence

Revision 2a3825b on main. Scope follows the [course briefing](https://github.com/4GeeksAcademy/ai-engineering-syllabus/blob/main/content/contexts/cybersecurity-analysis/brasaland-BRIEFING.md) and [OWASP 2021](https://owasp.org/Top10/2021/) numbering.

* Production Compose publishes API 8000 and interfaces 3000 and 3001 without a host address. This requests all-interface publication. External reachability is unknown. No database, Redis or MCP port is published in this file.
* services/Dockerfile and uis/Dockerfile.prod inherit root startup from Python slim and Node slim. No production Compose user override. Agent memory uses .local and checkpoints use data/eval. RFP uploads need data/raw/rfp-intake.
* Existing controls include staff authentication and expiry on RFP events, MCP scope and inventory denial tests, and manager input and output checks. Test results are recorded separately.
* No deployment host or operator session was supplied. SSH root policy, actual operator identity, filesystem modes, firewall, TLS termination and running listeners are unknown. The Cloud build machine is outside the deployment boundary.

Reproduce from the repository root with `git show 2a3825b:docker-compose.prod.yml` and the same command for each Dockerfile. Retain private pre-change operator evidence before any host rollout.
