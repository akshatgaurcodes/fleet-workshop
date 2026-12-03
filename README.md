# Fleet Workshop

[![CI](https://github.com/akshatgaurcodes/fleet-workshop/actions/workflows/ci.yml/badge.svg)](https://github.com/akshatgaurcodes/fleet-workshop/actions/workflows/ci.yml)

Fleet Workshop is a Python application for registering fleet vehicles, opening maintenance work orders, and reserving parts. Its main demo proves that two simultaneous HTTP requests cannot both claim the last brake-pad kit.

**Live demo:** [fleet-workshop-three.vercel.app](https://fleet-workshop-three.vercel.app). On the sign-in page, choose **Reviewer** to browse read-only or **Coordinator** to open orders and reserve parts. Visitors share these accounts, so the data may change until it resets each night.

## Watch the last kit move

| Step | On hand | Reserved | Available |
| --- | ---: | ---: | ---: |
| Before either request | 1 | 0 | 1 |
| One request returns `201`, the other `409 insufficient_stock` | 1 | 1 | 0 |
| Cancel the successful order | 1 | 0 | 1 |
| Retry the waiting order | 1 | 1 | 0 |
| Start and complete that order | 0 | 0 | 0 |

The command below submits both requests over authenticated HTTP, checks each balance, and prints links to both work orders and their audit trails. Every run uses fresh work orders and its own SKU. The seeded overview already includes a reserved kit and a waiting work order for a quick visual walkthrough.

## Run locally

Start Docker Desktop with Linux containers. From the repository root, run this in PowerShell.

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Edit the four placeholder values in `.env` with local credentials and a long random Django secret. If `.env` already exists, use the existing file. Then run the following commands.

```powershell
docker compose up --build -d --wait
docker compose exec web python manage.py seed_demo
docker compose exec web python manage.py demo_last_kit
```

| Surface | Local address |
| --- | --- |
| Workshop overview | [localhost:8090](http://localhost:8090/) |
| Record administration | [localhost:8090/admin/](http://localhost:8090/admin/) |
| Swagger UI | [localhost:8090/api/docs/](http://localhost:8090/api/docs/) |
| OpenAPI schema | [localhost:8090/api/schema/](http://localhost:8090/api/schema/) |

Sign in as `coordinator` with `FLEET_COORDINATOR_PASSWORD`, or as `reviewer` with `FLEET_REVIEWER_PASSWORD`. Both values come from the local `.env`. Set `FLEET_DEMO_SIGN_IN=1` there to add one-click sign-in buttons for both accounts. The reviewer can browse the workshop but cannot change records. The coordinator uses the workshop forms for work-order actions and Admin for vehicle and part catalog records. Change `FLEET_PORT` in `.env` if 8090 is in use. The web port binds to loopback, and PostgreSQL stays on the Compose network.

Use **Inventory → Receive stock** to replenish an existing SKU. Each receipt records its quantity, coordinator, and catalog labels. On a waiting order, **Retry reservation** uses the saved part and quantity. To correct a pending request, remove it and enter the new quantity.

## Share it with a Cloudflare Quick Tunnel

To show the running app to someone else, start the optional `tunnel` service. It runs Cloudflare's `cloudflared` image and gives the app a temporary public HTTPS address on `trycloudflare.com`. No Cloudflare account is needed. `.env.example` already allows that host and its HTTPS origin; copy those two lines into an existing `.env`.

```powershell
docker compose --profile tunnel up -d --wait
docker compose logs tunnel | Select-String "trycloudflare.com"
```

The address changes every time the tunnel restarts and works only while this machine and Docker are running. Cloudflare intends Quick Tunnels for testing and gives them no uptime guarantee. Stop sharing with `docker compose stop tunnel`. [Quick Tunnels](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/trycloudflare/)

## Deploy on Vercel with Neon

Vercel runs the app as one Python function and serves the collected static files from its CDN. Neon provides the PostgreSQL database. The app reads `DATABASE_URL` when it is set, including `sslmode` and other query parameters. [Django on Vercel](https://vercel.com/docs/frameworks/full-stack/django) · [Neon connection strings](https://neon.com/docs/connect/connect-from-any-app)

1. Create a Neon project and copy its direct (non-pooled) connection string.
2. Link a Vercel project with `npx vercel@latest link`. Add `DATABASE_URL` (the Neon connection string) and `DJANGO_SECRET_KEY` (a new random secret) with `npx vercel@latest env add <name> production`.
3. Create the tables and the demo data from this machine. Put the Neon connection string in `$env:NEON_DATABASE_URL` first.

```powershell
docker compose run --rm --no-deps -e DATABASE_URL=$env:NEON_DATABASE_URL web python manage.py migrate
docker compose run --rm --no-deps -e DATABASE_URL=$env:NEON_DATABASE_URL web python manage.py seed_demo
```

4. To show the passwordless demo buttons, add `FLEET_DEMO_SIGN_IN` with the value `1`. Leave it unset anywhere the accounts hold real data.
5. To reset the demo data every night, add `CRON_SECRET`: a random string of at least 16 letters and numbers. Once a day, between 21:00 and 22:00 UTC, Vercel calls `/cron/reset-demo/` with that secret. The app then empties the vehicles, parts and work orders and reseeds them, keeping the accounts. The address answers 404 unless both `FLEET_DEMO_SIGN_IN` and `CRON_SECRET` are set. `python manage.py reset_demo` runs the same reset by hand. [Vercel cron jobs](https://vercel.com/docs/cron-jobs)
6. Deploy with `npx vercel@latest deploy --prod`. The `.vercelignore` file keeps `.env` and `.env.local` out of the upload.

On Vercel the app trusts its own deployment hostnames and sends cookies only over HTTPS. Neon pauses an idle database after five minutes, so the first request after a quiet spell takes a little longer. Run `migrate` again after pulling a change that adds a migration.

## Why PostgreSQL matters

```mermaid
flowchart LR
    Staff["Workshop UI and Admin"] --> App["Django"]
    Client["HTTP demo or API client"] --> API["Django REST Framework"]
    App --> Service["Shared reservation and status operations"]
    API --> Service
    Service --> DB[("PostgreSQL")]
    App --> DB
    API --> VIN["NHTSA vPIC VIN lookup"]
```

A read-then-write stock check can let two transactions see the same available kit. The reservation operation locks the work order, then locks the part row with `SELECT FOR UPDATE` and checks availability while holding the lock. The second transaction sees the updated stock after the first commits. Cancellation and completion lock affected parts in ascending ID order and commit stock changes, reservation state, and audit events together. The database also enforces valid balances and a single active hold per order and part. A shortage records pending demand so the dashboard can show which order needs a retry. [Django row-locking reference](https://docs.djangoproject.com/en/5.2/ref/models/querysets/#select-for-update)

The race test starts two requests from separate PostgreSQL sessions and checks both responses, the single active reservation, and the exact balance. Other tests force an audit-write failure after the first part is processed to verify that a failed multi-part update rolls back. Closing an order clears its unfulfilled requests and adjusts stock only for parts actually reserved.

## Try the API

Use the Swagger UI for endpoint details. For PowerShell requests against the seeded local instance, load the coordinator’s token into a shell variable.

```powershell
$fleetToken = (docker compose exec -T web python manage.py shell --verbosity 0 -c "from rest_framework.authtoken.models import Token; print(Token.objects.get(user__username='coordinator').key)").Trim()
$fleetHeaders = @{ Authorization = "Token $fleetToken"; Accept = "application/json" }
Invoke-RestMethod -Headers $fleetHeaders -Uri "http://localhost:8090/api/parts/"
```

List endpoints return pages of 25 as `{"count", "next", "previous", "results"}`. Use `?page=2` to move through them and `?page_size=` (up to 100) to change the size. `GET /api/work-orders/?status=in_progress` filters work orders by status.

To reserve a part, send `POST /api/work-orders/{order_id}/reservations/` with `{"part_id": 1, "quantity": 1}`. Example responses are:

```text
201 Created
{"id":14,"work_order_id":8,"part_id":1,"quantity":1,"status":"active","created_at":"2026-12-03T10:00:00+05:30"}

409 Conflict
{"code":"insufficient_stock","message":"Only 0 available for BRK-101. The work order is waiting for 1."}
```

The seeded data uses synthetic VINs. To try the live lookup on the **Register vehicle** page, use the public VIN example `1M8GDM9AXKP042788` and model year `1989`. The make, model and year remain editable. You can register a vehicle manually whenever the provider returns incomplete data or is unavailable. [NHTSA vPIC API](https://vpic.nhtsa.dot.gov/api/)

## Development checks

```powershell
docker compose exec web python manage.py migrate --check
docker compose exec web python manage.py makemigrations --check --dry-run
docker compose exec web ruff check .
docker compose exec web ruff format --check .
docker compose exec web python manage.py spectacular --validate --fail-on-warn --file /tmp/fleet-openapi.yaml
docker compose exec web python -m pytest -q
```

Rebuild with `docker compose up --build -d --wait` after code changes. Reservations, stock shortages, receipts, status changes and VIN lookup failures are logged to the container output (`docker compose logs -f web`). Set `DJANGO_LOG_LEVEL=WARNING` to keep only shortages and failures. The GitHub Actions workflow in `.github/workflows/ci.yml` runs the same checks against PostgreSQL on every push and pull request.

## Optional AWS deployment

Build the production image with `docker build -t fleet-workshop .`, push it to ECR, and run it on ECS Fargate behind an HTTPS Application Load Balancer (ALB). Use a private RDS PostgreSQL instance and inject the Django secret and database password through Secrets Manager. Set `DJANGO_ALLOWED_HOSTS` to the site hostname and include `localhost` if the container runs a loopback health check. Set `DJANGO_CSRF_TRUSTED_ORIGINS`, `DJANGO_SECURE_COOKIES=1`, `POSTGRES_HOST`, and the other database settings for that environment. Run migrations as a one-off ECS task. In the web task, collect static assets before starting Gunicorn. Provision normal workshop users for the hosted environment. [ECS networking](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/fargate-task-networking.html) · [ECS secrets](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/secrets-envvar-secrets-manager.html)

Configure an IP target group with an HTTP `GET /health/` check on the traffic port (`8000` with the supplied image) and success code `200`. Set `DJANGO_AWS_ALB_HEALTH_CHECK=1` in the web task when using RFC 1918 private IPv4 targets. This lets requests with the `ELB-HealthChecker/2.0` user agent and a private IP Host reach the same database health check. The task security group should allow inbound traffic on the application port from the ALB security group. [ALB health check headers](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/load-balancer-troubleshooting.html) · [ALB security groups](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/load-balancer-update-security-groups.html)
