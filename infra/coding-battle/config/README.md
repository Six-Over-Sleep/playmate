# Coding Battle Environment Configuration

These files are reference templates only.

Do not overwrite the existing project .env or
/etc/playmate/api.env files.

## Local development

Use the existing local PostgreSQL and Redis test environment.
The local Redis URL must never target production.

## Production

Keep both feature flags disabled.

The backend and frontend contain an additional
production activation interlock.

Changing environment variables alone cannot enable
production live matchmaking in this revision.

## AWS Parameter Store

Proposed parameters:

| Parameter | Type |
|---|---|
| /playmate/prod/PLAYMATE_BATTLE_ENABLED | String |
| /playmate/prod/PLAYMATE_BATTLE_REDIS_URL | SecureString |
| /playmate/frontend/prod/VITE_CODING_BATTLE_LIVE | String |
| /playmate/frontend/prod/VITE_CODING_BATTLE_RUNNER_ORIGIN | String |

Actual parameter creation is deferred until release approval.

The existing parameter synchronization scripts must be
reviewed before adding new parameters.

Never put credentials in VITE_ variables.

## Production release prerequisites

- Apply and verify database migration 080.
- Verify production game and question publication policy.
- Configure Redis ACL and memory monitoring.
- Verify CloudFront and Nginx HTTPS/WSS routing.
- Provision a separate HTTPS Runner origin.
- Apply and verify Runner CSP and MIME types.
- Complete two-user QA and load testing.
- Obtain team production release approval.

The production feature interlock requires a separately
reviewed code change after these prerequisites are met.
