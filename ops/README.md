# ops/

Scripts the CTO runs on Crossroads. Nothing here holds a secret or a database name.

## crossroads-migrate

Deploys a core commit and its Django migrations: backup, pull, plan check, confirm, migrate, restart, check, log.

```
crossroads-migrate --expect FILE [--commit SHA] [--dry-run]
```

`FILE` is the agent's expected plan, one `app migration` per line (blank lines and `#` comments ignored; order doesn't matter):

```
commons 0008_leaf_sponsor
bazaar 0004_stock_and_holds
```

If `migrate --plan` lists anything else, or leaves out any line, the script stops, shows the difference, puts the checkout back on its previous commit and leaves the database alone. The backup it took stays.

| Step | What it does | Stops if |
|---|---|---|
| 1 Preflight | user owns the checkout; reads the database name from Django settings; enough disk for a dump; checkout clean | any fails |
| 2 Backup | `pg_dump -Fc` to `/var/backups/crossroads-migrate/` | dump fails or is empty |
| 3 Pull | `git merge --ff-only` to `--commit`, or the upstream branch | cannot fast-forward |
| 4 Plan | `migrate --plan` against `--expect` | they differ |
| 5 Confirm | shows the plan, waits for a typed `yes` | anything else |
| 6 Migrate, restart | `migrate`, then restart `crossroads-api` and every `crossroads-celery-*` unit (beat must be among them) | migrate or restart fails |
| 7 Check | no unapplied migrations for the listed apps, `check --deploy`, units active | any fails |
| 8 Log | one line per run in `/var/log/crossroads/migrate.log` | |
| 9 Retention | newest 5 dumps always kept; older ones deleted after 30 days; nothing is deleted on a failed run | |

`--dry-run` runs steps 1 to 4, then puts the code back. The backup it took stays.

### Way back

The dump path and previous commit are printed at the end of every run and written to the run log.

```
# Where: Crossroads    As: crossroads (sudo for the systemctl and postgres lines)
sudo systemctl stop crossroads-api 'crossroads-celery-*'
sudo -u postgres pg_restore --clean --if-exists -d <database name> <dump path from the run log>
cd /var/www/crossroads/app && git checkout <previous commit from the run log>
sudo systemctl start crossroads-api 'crossroads-celery-*'
```

Restoring discards everything written to the database since the backup. Once the database holds real orders or members, prefer reversing the one migration by hand (`manage.py migrate <app> <previous migration>`).

### Install (once)

```
# Where: Crossroads    As: crossroads (uses sudo)
cd /var/www/crossroads/app && git pull --ff-only
sudo install -m 755 ops/crossroads-migrate /usr/local/sbin/crossroads-migrate
sudo install -d -o crossroads -g crossroads -m 700 /var/backups/crossroads-migrate
crossroads-migrate --help
```

Undo: `sudo rm /usr/local/sbin/crossroads-migrate; sudo rmdir /var/backups/crossroads-migrate` (the second only if empty).

### Settings

Defaults match Crossroads. Each can be overridden by an environment variable (`CM_CHECKOUT`, `CM_DJANGO_DIR`, `CM_PYTHON`, `CM_ENV_FILE`, `CM_SETTINGS_MODULE`, `CM_BACKUP_DIR`, `CM_LOG_FILE`, `CM_KEEP_NEWEST`, `CM_KEEP_DAYS`, `CM_UNIT_API`, `CM_UNIT_GLOB`, `CM_UNIT_BEAT`, `CM_TTY`); the last is for testing.
