# Third-Party Notices

B-Query (Copyright © 2026 Shahril Kamaruzzaman) is source-available under the
B-Query Source-Available License 1.0 — see [LICENSE](LICENSE) and [NOTICE](NOTICE).

The following third-party components are used by, bundled with, or depended upon by this
project. Their licenses apply to those components only; B-Query's own license does not
extend to them.

> **Not affiliated:** B-Query is an independent work. It is not affiliated with, or
> endorsed by, the maintainers of Pagila, PostgreSQL, pgvector, Plotly, AWS, or DeepSeek.

---

## Plotly.js (vendored)

- **Version:** 2.35.2
- **Location:** `agent/app/static/vendor/plotly.min.js`
- **License:** MIT
- **Copyright:** Copyright (c) 2021 Plotly, Inc
- **Notes:** The bundle retains its upstream copyright and license header. The bundle
  header references `plotly.min.js.LICENSE.txt`; that file is included alongside it and
  contains the notices for Plotly's bundled sub-dependencies (e.g. polybooljs,
  object-assign).

```
The MIT License (MIT)

Copyright (c) 2021 Plotly, Inc

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE.
```

---

## Pagila sample database

- **Source:** https://github.com/xzilla/pagila (pinned commit in `db/Dockerfile`)
- **License:** The PostgreSQL License
- **Copyright:** Portions Copyright (c) 2006–2026 Robert Treat; Portions Copyright
  (c) 2006 MySQL AB
- **Notes:** Pagila's schema and data are used as the sample dataset. Versions prior to
  and including 0.10.1 were also made available under the BSD license of Sakila.

Authored SQL that applies Pagila-specific knowledge is an example; the natural-language
to SQL concept is not dependent on Pagila.

---

## PostgreSQL 18

- **Source:** `postgres:18-alpine` base image (`db/Dockerfile`)
- **License:** The PostgreSQL License
- **Copyright:** Portions Copyright (c) 1996–2026, PostgreSQL Global Development Group;
  Portions Copyright (c) 1994, The Regents of the University of California

---

## pgvector 1.0.0

- **Source:** https://github.com/pgvector/pgvector (compiled in `db/Dockerfile`)
- **License:** The PostgreSQL License
- **Copyright:** Portions Copyright (c) 1996–2026, PostgreSQL Global Development Group;
  Portions Copyright (c) 1994, The Regents of the University of California

### The PostgreSQL License (applies to Pagila, PostgreSQL and pgvector above)

```
Portions Copyright (c) 1996-2026, PostgreSQL Global Development Group

Portions Copyright (c) 1994, The Regents of the University of California

Permission to use, copy, modify, and distribute this software and its
documentation for any purpose, without fee, and without a written agreement
is hereby granted, provided that the above copyright notice and this
paragraph and the following two paragraphs appear in all copies.

IN NO EVENT SHALL THE UNIVERSITY OF CALIFORNIA BE LIABLE TO ANY PARTY FOR
DIRECT, INDIRECT, SPECIAL, INCIDENTAL, OR CONSEQUENTIAL DAMAGES, INCLUDING
LOST PROFITS, ARISING OUT OF THE USE OF THIS SOFTWARE AND ITS
DOCUMENTATION, EVEN IF THE UNIVERSITY OF CALIFORNIA HAS BEEN ADVISED OF THE
POSSIBILITY OF SUCH DAMAGE.

THE UNIVERSITY OF CALIFORNIA SPECIFICALLY DISCLAIMS ANY WARRANTIES,
INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY
AND FITNESS FOR A PARTICULAR PURPOSE.  THE SOFTWARE PROVIDED HEREUNDER IS
ON AN "AS IS" BASIS, AND THE UNIVERSITY OF CALIFORNIA HAS NO OBLIGATIONS TO
PROVIDE MAINTENANCE, SUPPORT, UPDATES, ENHANCEMENTS, OR MODIFICATIONS.
```

---

## Python dependencies

Installed from PyPI at image build time (not vendored into this repository). The full
set is defined in `agent/requirements.txt` and `mcp/requirements.txt`. Key packages and
their licenses:

| Package | License |
|---|---|
| fastapi | MIT |
| starlette | BSD-3-Clause |
| uvicorn | BSD-3-Clause |
| httpx / httpcore | BSD-3-Clause |
| pydantic / pydantic-settings | MIT |
| psycopg / psycopg-pool / psycopg-binary | LGPL-3.0-only |
| sqlglot | MIT |
| fastmcp | Apache-2.0 |
| mcp | MIT |
| jinja2 / markupsafe | BSD-3-Clause |
| pyyaml | MIT |
| openai | Apache-2.0 |
| boto3 / botocore / s3transfer | Apache-2.0 |
| prometheus-client | Apache-2.0 AND BSD-2-Clause |
| pytest / pytest-asyncio | MIT / Apache-2.0 |
| uvicorn, websockets, watchfiles, sse-starlette, python-dotenv | BSD-3-Clause |

Other transitive packages (anyio, httpx2, rich, typing-extensions, certifi, cryptography,
markdown-it-py, mdurl, exceptiongroup, etc.) are distributed under MIT, BSD, Apache-2.0,
ISC, MPL-2.0 or PSF licenses. Run `pip list --format=freeze` inside the built images and
consult each package's metadata for the authoritative current list.

### Dependency license notes

- **`sqlglot` is MIT-licensed** and is used by `mcp/app/sql_guard.py` to parse SQL. It is
  installed into the MCP image at build time; its license permits this use provided its
  copyright and permission notice are retained.
- **`psycopg` / `psycopg-pool` / `psycopg-binary` are LGPL-3.0-only** and are imported
  dynamically as Python libraries; the LGPL permits that use provided the library itself
  remains replaceable and its notice is retained.
- `certifi` and `tqdm` are MPL-2.0 (file-level copyleft) — unmodified use is fine.

These third-party licenses apply only to their respective components. B-Query's own
source-available license does not change or restrict rights granted by those licenses.
