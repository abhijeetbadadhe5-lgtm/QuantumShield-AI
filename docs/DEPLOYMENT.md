# Running QuantumShield for a team

## Single computer (default)
`Start QuantumShield.bat` binds to 127.0.0.1, so only that computer can reach it. Nothing else is needed.

## Shared on an internal network
The app has its own accounts, lockout and roles, but **no TLS, no single sign-on and no multi-factor**. Passwords would
cross the network in clear text. Only share it if all of the following hold:
1. Put it behind a reverse proxy (Caddy, nginx, IIS) that terminates **HTTPS**, or reach it only over your VPN.
2. Restrict access at the firewall to the team's network.
3. Run it as a normal Windows service account, not as an administrator.
4. Start it with `--server.address 127.0.0.1` and let the proxy forward to it (the launcher already does this).
5. Keep one instance. SQLite with several app copies on the same file will corrupt data.

Do not expose it to the internet. If you need SSO or MFA, that is a development task (put an authenticating proxy such as
oauth2-proxy in front, and map the signed-in user to an account).

## Data and backups
Everything lives in `data/`: `quantumshield.db`, `evidence/` (uploaded files) and `backups/` (daily zips, last 14).
- Set `QS_DATA_DIR` to put the data on another drive.
- Copy `data/backups/` somewhere else regularly; a backup on the same disk is not a disaster-recovery plan.
- Restore from **Settings and backup**. The file is verified first and a safety copy is made.

## Upgrading
Replace the program files, keep `data/`. The database upgrades itself on start (`PRAGMA user_version`). Make a backup first.

## Capacity
Built for hundreds of systems and thousands of supplier statements. Each check is a few milliseconds. It has not been
load-tested with many simultaneous users.

## If you forget the only administrator password
Stop the program, then from the project folder: `.venv\Scripts\python.exe -c "import sys; sys.path.insert(0,'src'); from qs import db; c=db.connect('data/quantumshield.db'); print('admins:', [r[0] for r in c.execute(\"select name from users where role='admin'\")])"`.
Resetting requires editing the database directly; keep a second administrator account so this never happens.
