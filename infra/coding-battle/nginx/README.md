# Coding Battle WebSocket Proxy

## Production integration

Include websocket.conf inside the existing PLAYMATE
Nginx server block.

Do not replace the existing nginx.conf or API locations.

Before installation, prepare:

/etc/nginx/snippets/playmate-origin-guard.conf

The guard must reuse the existing CloudFront Origin
validation mechanism and its securely managed secret.

Never use the local test guard in production.
Do not print or commit the production Origin secret.

## Routing

Viewer:
wss://<PLAYMATE_HOST>/api/ws/coding-battle

Upstream:
http://127.0.0.1:8000/api/ws/coding-battle

The existing FastAPI authentication and Origin checks
remain mandatory.

## CloudFront

Reuse the existing /api/* cache behavior.

- Target: existing backend origin
- Viewer protocol: redirect HTTP to HTTPS
- Cache policy: CachingDisabled
- Origin request policy: AllViewerExceptHostHeader
- Forward authentication cookies and WebSocket headers
- Do not route this path to the frontend S3 origin

Origin-side Host routing must be verified against
the existing distribution before deployment.

Origin HTTPS must be configured and verified
before enabling the production feature.

## Rollback

Remove the added WebSocket location only. Preserve the existing /api/* behavior.

Validate Nginx configuration before any reload.

Keep the existing API and frontend routes unchanged.

## Deployment restriction

These files are preparation only.
Do not install them on production before approval.
