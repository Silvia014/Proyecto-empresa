# Production host rollout

Pending operator access. These instructions assume a dedicated Ubuntu host with OpenSSH, UFW, Docker Engine 28+ and a host HTTPS reverse proxy. Managed hosting needs equivalent provider evidence. Keep a recovery console and the original session open throughout.

1. Save private before and after records of the checks below, including provider firewall and proxy configuration. Record the timestamp, deployment revision and host identifier. Back up SSH and firewall configuration. Confirm the operator source network and SSH port.
2. Create a named key-only operator with sudo and a separate unprivileged deploy account. Install their approved public keys with .ssh mode 0700 and authorized_keys mode 0600, owned by the respective user. Verify a fresh operator login and sudo before proceeding. Keep deploy outside sudo and the Docker group. Use an operator-managed deployment service. Keep code root-owned, deploy group read-only, directories 0750, secrets 0600 owned by the deployment service. Preserve executable bits on launch scripts.
3. Install infra/00-brasaland.conf under /etc/ssh/sshd_config.d as root mode 0644. Check Include order, Match blocks and effective settings for each allowed source. Run sudo sshd -t before sudo systemctl reload ssh. Confirm a second key login works.
4. Configure the provider firewall and UFW for both IP families. On a clean host with standard SSH, set OPS_CIDR to the verified operator network and apply the following from the console. Review and remove superseded broad allows on existing hosts. Maintain outbound access and established sessions.

```sh
sudo ufw allow from "${OPS_CIDR:?set operator network}" to any port 22 proto tcp
sudo ufw allow 443/tcp
sudo ufw default deny incoming
sudo ufw enable
```

5. Serve public UI on loopback 3000, staff UI on 3001 and API on 8000 through authenticated routes as appropriate. Verify the proxy before switching Compose. Use TLS on 443 with WebSocket upgrades and unbuffered SSE, and DNS-based certificate renewal. Keep SQL, Redis and MCP private. Docker forwarding can bypass UFW. Review all published mappings and provider rules independently.
6. Record the following on the server. Require root login disabled, both password methods disabled, no unexpected public listeners or firewall allows, and nonzero container UIDs. Verify normal sign-in, ordering, staff events, manager chat and upload persistence after restart.

```sh
date -u
id deploy
sudo sshd -t
sudo sshd -T -C "user=root,host=${CLIENT_HOST:?},addr=${CLIENT_IP:?}" | grep -E '^(permitrootlogin|passwordauthentication|kbdinteractiveauthentication|pubkeyauthentication) '
sudo ufw status verbose
sudo ss -lntup
sudo stat -c '%U %G %a %n' /home/deploy/.ssh /home/deploy/.ssh/authorized_keys .env.local
docker compose -f docker-compose.prod.yml ps
docker compose -f docker-compose.prod.yml exec api id
docker compose -f docker-compose.prod.yml exec interfaces id
```

If access fails, use the console to restore the previous SSH configuration, validate and reload, and restore the saved firewall policy. Keep public traffic paused until checks pass. Never publish raw host records or credentials in the PR.
