# B-Query

B-Query turns natural-language questions into validated, read-only SQL and presents database results as tables, charts, and downloadable interactive dashboards. A separate MCP service validates queries, enforces row limits, and audits execution.

## Demo

[![B-Query demo preview](b-query-demo-preview.jpg)](b-query-demo.mp4)

[▶ Watch the full B-Query demo video (MP4)](b-query-demo.mp4)

## Database support

This example is based on the **Pagila** sample database, a DVD-rental dataset. The same natural-language-to-SQL, query validation, and reporting concept can be applied to other database sources by adapting the schema integration, permissions, and database connection for the target source. Pagila-specific schema guidance and sample data are examples, not requirements of the general concept.

## Architecture

- **Agent**: FastAPI application, authentication, model-provider integration, and reporting.
- **MCP**: guarded database query tools, read-only analytics access, limits, and audit events.
- **PostgreSQL**: Pagila sample data and application state.
- **Kubernetes**: the only deployment path; manifests are in [`k8s/`](k8s/).

The agent does not receive the analytics read-only database role. Queries go through MCP, where SQL policy and database role permissions independently restrict access to read-only operations.

## Kubernetes deployment

Requirements: a Kubernetes cluster, `kubectl`, a container registry accessible to the cluster, and a StorageClass for the database volume. Create Kubernetes Secrets through a secure secret-management workflow; never commit real credentials or apply example values unchanged. Update the sample email allow-list, registry image references, public URL, and identity-provider settings for your environment.

Build and push the images to your registry, then update the image fields in the Kubernetes manifests:

```bash
docker build -t REGISTRY/b-query-db:TAG db/
docker build -t REGISTRY/b-query-mcp:TAG -f mcp/Dockerfile .
docker build -t REGISTRY/b-query-agent:TAG -f agent/Dockerfile .
docker push REGISTRY/b-query-db:TAG
docker push REGISTRY/b-query-mcp:TAG
docker push REGISTRY/b-query-agent:TAG
```

Create Kubernetes Secret `pagila-db` with `POSTGRES_PASSWORD`, `PAGILA_RO_PASSWORD`, and `PAGILA_APP_PASSWORD`. Create Secret `agent-secrets` with `MCP_BEARER_TOKEN`, `SESSION_SECRET`, `DEEPSEEK_API_KEY`, and `SMTP_PASS`. Supply real values through your cluster's secret-management workflow; do not commit rendered Secret manifests. Apply the Kubernetes resources:

```bash
kubectl apply -f k8s/10-access-configmap.yaml
kubectl apply -f k8s/30-db.yaml
kubectl rollout status statefulset/db
kubectl apply -f k8s/40-mcp.yaml
kubectl rollout status deployment/mcp
kubectl apply -f k8s/50-agent.yaml
kubectl rollout status deployment/agent
```

Expose only the agent using your cluster's ingress and TLS configuration. Keep the database and MCP services internal to the cluster.

## Repository layout

| Path | Purpose |
|---|---|
| [`agent/`](agent/) | Web application, authentication, model loop, and reports |
| [`mcp/`](mcp/) | Query tools, SQL policy, database access, and audit |
| [`db/`](db/) | PostgreSQL image and database initialization scripts |
| [`k8s/`](k8s/) | Kubernetes ConfigMap, StatefulSet, Deployments, Services |
| [`scripts/`](scripts/) | Access, SQL-guard, and application smoke checks |
| [`SKILLS.md`](SKILLS.md) | Analyst behavior prompt used by the application |
| [`b-query-demo.mp4`](b-query-demo.mp4) | Application demonstration video |

## License and credits

B-Query is an original work by Shahril Kamaruzzaman. It is **source-available, not
open source**, under the [B-Query Source-Available License 1.0](LICENSE). See
[NOTICE](NOTICE) and [AUTHORS](AUTHORS).

- You may view, clone, and run B-Query for personal, non-commercial evaluation and learning.
- Commercial use, production use, redistribution, and derivative works require prior
  written permission from the copyright holder.
- Any permitted use must credit "B-Query — original work by Shahril Kamaruzzaman".

To request permission for commercial use, contact the author through the repository.

B-Query is an independent work and is not affiliated with or endorsed by the maintainers
of Pagila, PostgreSQL, pgvector, Plotly, AWS, or DeepSeek.

## Third-party assets

Attribution and license texts for all third-party components are in
[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md), including:

- **Plotly.js** — MIT; the vendored bundle retains its upstream copyright and license
  notices, with its bundled dependency notices beside it (`plotly.min.js.LICENSE.txt`).
- **Pagila** sample database — The PostgreSQL License (Portions Copyright © 2006–2026
  Robert Treat; © 2006 MySQL AB).
- **PostgreSQL** and **pgvector** — The PostgreSQL License.
- **Python dependencies** — mixed MIT / Apache-2.0 / BSD / LGPL-3.0 / MPL-2.0
  (see the dependency list and copyleft note in THIRD-PARTY-NOTICES.md).

## Kubernetes checks

Run checks inside deployed pods:

```bash
kubectl exec deploy/agent -- python /app/scripts/smoke_test.py
kubectl exec deploy/mcp -- python /app/scripts/guard_selftest.py
kubectl exec deploy/agent -- python /app/scripts/access_check.py
kubectl exec deploy/agent -- python -m pytest /app/tests/unit -q
kubectl exec deploy/mcp -- python -m pytest /app/tests/unit -q
```
