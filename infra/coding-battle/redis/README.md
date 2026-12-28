# Coding Battle Redis

## Configuration

- Redis 7.0.15
- Dedicated Redis instance
- Loopback only: 127.0.0.1:6379
- Database: 0
- Maximum dataset memory: 64 MiB
- Maximum clients: 64
- Eviction policy: noeviction
- Persistence: disabled

## Security

The default Redis user is disabled.

The battle account may access only:

- Keys: playmate:battle:*
- Pub/Sub channels: playmate:battle:*
- Explicitly permitted application commands

CONFIG, FLUSHDB, FLUSHALL, SHUTDOWN and ACL
administration commands are not granted.

Create the real users.acl outside the repository.

Replace REPLACE_WITH_SHA256 with the SHA-256
hash of a securely generated password.

Store the actual password in AWS Systems Manager
Parameter Store SecureString during approved deployment.

Never commit real credentials or ACL password hashes.

## Backend configuration

PLAYMATE_BATTLE_ENABLED=0
PLAYMATE_BATTLE_REDIS_URL=redis://battle:<PASSWORD>@127.0.0.1:6379/0

The feature remains disabled until deployment approval.

## Recovery

Redis is not the authoritative match database.

PostgreSQL stores matches, submissions and final results.
Redis stores queues, reservations, connection leases
and request limit counters.

After Redis restart, transient state may be lost.
Existing PostgreSQL matches remain authoritative.

Unknown presence must not be interpreted as a loss.

## Deployment restriction

These files are preparation only.

Do not install or restart Redis on the production EC2
until the main branch deployment is approved.
